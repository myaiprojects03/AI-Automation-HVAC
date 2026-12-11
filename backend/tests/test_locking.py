"""No database write may stay open across a network call (email, CRM, calendar).

SQLite has one write lock for the whole file, so a write held open through a slow SMTP send made every other
writer fail with "database is locked". The probes below run *inside* the fake network call and try to write
from a second connection, as another request or the periodic thread would."""
import sqlite3

import pytest
from sqlalchemy import select

from app.db import SessionLocal, engine
from app.models import Activity, Email, Lead
from app.services import booking, campaigns, crm_sync, emailing
from app.services.calendar import NoCalendar
from app.services.crm import MockCrm


def write_lock_is_free() -> bool:
    """SQLite only (Postgres has no database-wide write lock): can another connection start writing right now?"""
    if engine.dialect.name != "sqlite":
        return True
    conn = sqlite3.connect(engine.url.database, timeout=0, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()


class ProbeProvider:
    """Records, during each send, whether the write lock was free and what other sessions could see."""

    name = "probe"

    def __init__(self):
        self.lock_free: list[bool] = []
        self.visible: list[str | None] = []  # status of the newest matching emails row, as another session sees it

    def send(self, msg):
        self.lock_free.append(write_lock_is_free())
        with SessionLocal() as other:
            self.visible.append(
                other.scalar(select(Email.status).where(Email.subject == msg.subject, Email.to_email == msg.to).order_by(Email.id.desc()))
            )


@pytest.fixture
def probe(monkeypatch):
    p = ProbeProvider()
    monkeypatch.setattr(emailing, "get_provider", lambda: p)
    return p


def test_another_writer_is_not_blocked_while_an_email_is_sending(make_lead, monkeypatch):
    """The crash as it happened: a second session writes during a slow send."""
    lead_id = make_lead()["id"]
    errors: list[Exception] = []

    class SlowSend:
        name = "slow"

        def send(self, msg):
            try:
                with SessionLocal() as other:  # the periodic thread, or another request
                    other.add(Activity(lead_id=lead_id, type="note", body="written during a send"))
                    other.commit()
            except Exception as exc:  # noqa: BLE001 - send_lead_email would swallow it
                errors.append(exc)

    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        emailing.send_lead_email(db, lead, "test", emailing.Outgoing("a@example.com", "s", "t", "<p>t</p>"), SlowSend())
    assert errors == []


def test_pipeline_emails_are_sent_with_nothing_held(probe, make_lead):
    make_lead(message="There is a gas smell near the furnace. Emergency!")  # instant reply + on-call alert
    assert len(probe.lock_free) == 2
    assert probe.lock_free == [True, True]
    assert probe.visible == ["queued", "queued"]  # already committed, so a crash leaves a record


def test_campaign_email_is_sent_with_nothing_held(probe, make_lead):
    """Campaigns create a new lead just before sending, which is a write of its own."""
    with SessionLocal() as db:
        source = db.get(Lead, make_lead()["id"])
        source.status = "completed"
        db.commit()
        camp = campaigns.start(db, "spring", 2031, "test")
        probe.lock_free.clear()
        assert campaigns._send_to(db, source, camp, camp.created_at) is True
        camp.status = "done"  # leave nothing running for later tests
        db.commit()
    assert probe.lock_free == [True]


def test_crm_calls_are_made_with_nothing_held(make_lead):
    held: list[bool] = []

    class ProbeCrm(MockCrm):
        def upsert_contact(self, *a, **k):
            held.append(write_lock_is_free())
            return super().upsert_contact(*a, **k)

        def upsert_deal(self, *a, **k):
            held.append(write_lock_is_free())
            return super().upsert_deal(*a, **k)

        def add_note(self, *a, **k):
            held.append(write_lock_is_free())
            return super().add_note(*a, **k)

    lead_id = make_lead()["id"]
    with SessionLocal() as db:
        assert crm_sync.sync_lead(db, lead_id, ProbeCrm()) is True
    assert len(held) > 2 and all(held)


def test_calendar_calls_are_made_with_nothing_held(make_lead):
    held: list[bool] = []

    class ProbeCalendar(NoCalendar):
        def create_event(self, *a):
            held.append(write_lock_is_free())
            return super().create_event(*a)

        def update_event(self, *a):
            held.append(write_lock_is_free())
            return super().update_event(*a)

        def delete_event(self, *a):
            held.append(write_lock_is_free())

    lead_id = make_lead()["id"]
    cal = ProbeCalendar()
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        first, second = booking.available_slots(db)[:2]
        booking.book(db, lead, first.start, cal)
        db.refresh(lead, ["appointments"])
        booking.book(db, lead, second.start, cal)
        booking.cancel(db, lead, cal)
    assert held == [True, True, True]


