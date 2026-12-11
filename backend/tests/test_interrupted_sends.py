"""A process can stop between committing an email row and finishing the send. The row stays "queued",
nothing sends that email again on its own, and the error monitor hands it to a person."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import jobs
from app.config import settings
from app.db import SessionLocal, utcnow
from app.models import Email, Lead
from app.services import booking, campaigns, emailing, followups, monitor, pipeline

EMERGENCY = "There is a gas smell near the furnace. Emergency!"


class Killed(BaseException):
    """Stands in for the process dying: not an Exception, so nothing in the app can handle it."""


class Mailbox:
    name = "fake"

    def __init__(self):
        self.sent: list[emailing.Outgoing] = []
        self.kill = self.fail = None  # text that marks which message to die or fail on
        self.during = None  # called in the middle of a send

    def send(self, msg):
        blob = f"{msg.to}\n{msg.subject}\n{msg.text}"
        if self.kill and self.kill in blob:
            raise Killed
        if self.fail and self.fail in blob:
            raise OSError("mail server down")
        if self.during:
            self.during()
        self.sent.append(msg)

    def count(self, marker: str) -> int:
        return sum(marker in f"{m.to}\n{m.subject}\n{m.text}" for m in self.sent)


@pytest.fixture
def mailbox(monkeypatch):
    box = Mailbox()
    monkeypatch.setattr(emailing, "get_provider", lambda: box)
    return box


@pytest.fixture
def unprocessed(make_lead, monkeypatch):
    """A new lead whose pipeline has not run yet."""

    def factory(name, **kw):
        with monkeypatch.context() as m:
            m.setattr(jobs, "enqueue", lambda *a: None)
            return make_lead(first_name=name, **kw)["id"]

    return factory


def run_pipeline(lead_id):
    with SessionLocal() as db:
        pipeline.process_new_lead(db, lead_id)


def rows(lead_id, kind) -> list[tuple[str, str | None]]:
    with SessionLocal() as db:
        stmt = select(Email.status, Email.error).where(Email.lead_id == lead_id, Email.kind == kind).order_by(Email.id)
        return [tuple(r) for r in db.execute(stmt)]


def get(lead_id) -> Lead:
    with SessionLocal() as db:
        return db.get(Lead, lead_id)


def edit(lead_id, **fields):
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        for k, v in fields.items():
            setattr(lead, k, v)
        db.commit()


def test_failed_send_is_recorded_and_can_be_retried(mailbox, unprocessed):
    lead_id = unprocessed("Qfailed")
    mailbox.fail = "Qfailed"
    run_pipeline(lead_id)
    assert rows(lead_id, "instant_reply") == [("failed", "mail server down")]
    mailbox.fail = None
    run_pipeline(lead_id)
    assert [s for s, _ in rows(lead_id, "instant_reply")] == ["failed", "sent"]
    assert get(lead_id).first_response_at is not None


def test_interrupted_instant_reply_is_not_sent_again(mailbox, unprocessed):
    lead_id = unprocessed("Qinstant")
    mailbox.kill = "Qinstant"
    with pytest.raises(Killed):
        run_pipeline(lead_id)
    assert rows(lead_id, "instant_reply") == [("queued", None)]

    mailbox.kill = None
    run_pipeline(lead_id)  # the job is retried
    assert mailbox.count("Qinstant") == 0
    assert rows(lead_id, "instant_reply") == [("queued", None)]
    lead = get(lead_id)
    assert lead.qualified_at is not None and lead.first_response_at is None  # the rest of the pipeline still runs


def test_crash_after_a_send_repairs_the_lead_without_resending(mailbox, unprocessed):
    lead_id = unprocessed("Qafter")
    run_pipeline(lead_id)
    edit(lead_id, first_response_at=None, status="new")  # as if it stopped before updating the lead
    run_pipeline(lead_id)
    assert mailbox.count("Qafter") == 1
    assert get(lead_id).first_response_at is not None


def test_changes_made_during_a_send_are_not_overwritten(mailbox, unprocessed):
    lead_id = unprocessed("Qbusy")
    mailbox.during = lambda: edit(lead_id, status="booked")
    with SessionLocal() as db:
        pipeline.send_instant_reply(db, pipeline._load(db, lead_id))
    assert get(lead_id).status == "booked"


def test_interrupted_emergency_alert_is_not_repeated_but_still_escalates(mailbox, unprocessed):
    lead_id = unprocessed("Qalert", message=EMERGENCY)
    with SessionLocal() as db:
        pipeline.send_instant_reply(db, pipeline._load(db, lead_id))
        pipeline.run_qualification(db, pipeline._load(db, lead_id))
    mailbox.kill = "Qalert"
    with pytest.raises(Killed):
        run_pipeline(lead_id)
    mailbox.kill = None
    mailbox.sent.clear()
    run_pipeline(lead_id)
    assert mailbox.count("Qalert") == 0 and rows(lead_id, "emergency_alert") == [("queued", None)]
    alerted = get(lead_id).emergency_alerted_at
    assert alerted is not None

    later = alerted + timedelta(minutes=settings.escalation_minutes + 1)
    mailbox.kill = "Qalert"  # ...and the escalation is interrupted too
    with pytest.raises(Killed), SessionLocal() as db:
        pipeline.check_escalations(db, later)
    mailbox.kill = None
    with SessionLocal() as db:
        assert lead_id not in pipeline.check_escalations(db, later)
    assert mailbox.count("Qalert") == 0 and rows(lead_id, "escalation") == [("queued", None)]
    with SessionLocal() as db:
        pipeline.acknowledge(db, db.get(Lead, lead_id), "test")


def test_interrupted_reminder_and_booking_email_are_not_repeated(mailbox, make_lead):
    lead_id = make_lead(first_name="Qvisit")["id"]
    with SessionLocal() as db:
        first, second = [s for s in booking.available_slots(db) if s.start > utcnow() + timedelta(hours=30)][:2]
        appt, _ = booking.book(db, db.get(Lead, lead_id), first.start)
    appt_id, start = appt.id, appt.starts_at

    mailbox.kill = "Qvisit"
    with pytest.raises(Killed):
        jobs.send_booking_email(appt_id, "booking_confirmation")
    with pytest.raises(Killed), SessionLocal() as db:
        booking.send_due_reminders(db, now=start - timedelta(hours=23))
    mailbox.kill = None
    mailbox.sent.clear()
    jobs.send_booking_email(appt_id, "booking_confirmation")
    with SessionLocal() as db:
        booking.send_due_reminders(db, now=start - timedelta(hours=23))
    assert mailbox.count("Qvisit") == 0
    assert rows(lead_id, "booking_confirmation") == [("queued", None)]
    assert rows(lead_id, "reminder_24h") == [("queued", None)]

    # A new time is a new booking: it gets its own emails.
    with SessionLocal() as db:
        booking.book(db, db.get(Lead, lead_id), second.start)
    jobs.send_booking_email(appt_id, "booking_rescheduled")
    jobs.send_booking_email(appt_id, "booking_rescheduled")  # a retried job
    with SessionLocal() as db:
        booking.send_due_reminders(db, now=second.start - timedelta(hours=23))
        booking.cancel(db, db.get(Lead, lead_id))
    assert [s for s, _ in rows(lead_id, "booking_rescheduled")] == ["sent"]
    assert [s for s, _ in rows(lead_id, "reminder_24h")] == ["queued", "sent"]


def test_interrupted_follow_up_is_not_repeated(mailbox, make_lead, monkeypatch):
    monkeypatch.setattr(settings, "followups_enabled", True)
    for name in ("marketing_max_per_hour", "marketing_max_per_day"):
        monkeypatch.setattr(settings, name, 1000)
    monkeypatch.setattr(settings, "marketing_min_gap_hours", 0)
    lead_id = make_lead(first_name="Qnurture")["id"]
    edit(lead_id, created_at=utcnow() - timedelta(hours=25))

    def step():
        with SessionLocal() as db:
            return followups._send_step(db, db.get(Lead, lead_id), utcnow())

    mailbox.kill = "Qnurture"
    with pytest.raises(Killed):
        step()
    mailbox.kill = None
    mailbox.sent.clear()
    assert step() is None
    assert mailbox.count("Qnurture") == 0 and rows(lead_id, "nurture_1") == [("queued", None)]
    edit(lead_id, customer_replied_at=utcnow())


def test_interrupted_campaign_email_is_not_repeated(mailbox, make_lead):
    lead_id = make_lead(first_name="Qseason")["id"]
    edit(lead_id, status="completed")
    mailbox.kill = "Qseason"
    with SessionLocal() as db:
        camp = campaigns.start(db, "fall", 2032, "test")
        with pytest.raises(Killed):
            campaigns._send_to(db, db.get(Lead, lead_id), camp, utcnow())
    with SessionLocal() as db:
        assert get(lead_id).contact_id not in {lead.contact_id for lead in campaigns.eligible_leads(db, camp.key)}
        db.merge(camp).status = "done"
        db.commit()


def test_error_monitor_lists_an_interrupted_send_for_a_person_to_retry(client, auth_headers, mailbox, unprocessed):
    lead_id = unprocessed("Qmonitor")
    mailbox.kill = "Qmonitor"
    with pytest.raises(Killed):
        run_pipeline(lead_id)
    mailbox.kill = None

    def listed():
        report = client.get("/api/errors", headers=auth_headers).json()
        return [e for e in report["emails"] if e["lead_id"] == lead_id]

    assert listed() == []  # it may simply still be sending
    with SessionLocal() as db:
        email = db.scalar(select(Email).where(Email.lead_id == lead_id))
        email.created_at -= monitor.STUCK_AFTER + timedelta(minutes=1)
        db.commit()
    [item] = listed()
    assert item["error"] == monitor.INTERRUPTED and item["auto_retry"] is False

    r = client.post(f"/api/errors/emails/{item['id']}/retry", headers=auth_headers)
    assert r.status_code == 200 and r.json()["resolved"] is True
    assert mailbox.count("Qmonitor") == 1 and listed() == []
    assert rows(lead_id, "instant_reply") == [("failed", monitor.INTERRUPTED), ("sent", None)]
