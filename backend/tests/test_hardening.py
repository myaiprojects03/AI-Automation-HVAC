"""Phase 7: what happens when a step fails, plus the contact-matching edge cases."""
import asyncio

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import OperationalError

from app import emailtemplates, jobs, worker
from app.db import SessionLocal, get_db
from app.main import app
from app.models import Contact, Email, Lead
from app.security import create_access_token, verify_password
from app.services import app_settings, contacts, pipeline
from app.services.contacts import LeadInput, create_lead
from app.services.emailing import SmtpProvider

_n = {"i": 0}


def person(**overrides) -> dict:
    _n["i"] += 1
    i = _n["i"]
    body = {
        "first_name": "Hard", "last_name": f"Tester{i}", "email": f"hard.tester{i}@example.com",
        "phone": f"719555{i:04d}", "city": "Denver", "state": "CO",
        "message": "Our furnace is making a rattling noise.", "source": "website",
    }
    body.update(overrides)
    return body


def stuck_ids(client, auth_headers) -> set[int]:
    return {s["lead_id"] for s in client.get("/api/errors", headers=auth_headers).json()["stuck"]}


@pytest.fixture(autouse=True)
def clear_pipeline_errors():
    """Don't leave crashed leads behind for other tests' error counts."""
    yield
    with SessionLocal() as db:
        db.execute(update(Lead).values(pipeline_error=None))
        db.commit()


def boom(*_args, **_kwargs):
    raise RuntimeError("something broke")


# ---------------------------------------------------------------- a failing step must not hide or lose work

def test_one_failing_timed_job_does_not_stop_the_others(monkeypatch):
    ran = []
    monkeypatch.setattr(jobs, "check_escalations", boom)
    for name in ("send_reminders", "run_followups", "sync_pending"):
        monkeypatch.setattr(jobs, name, lambda name=name: ran.append(name))
    jobs.periodic()
    assert ran == ["send_reminders", "run_followups", "sync_pending"]


def test_intake_keeps_the_lead_when_the_pipeline_crashes(client, auth_headers, monkeypatch):
    monkeypatch.setattr(pipeline, "process_new_lead", boom)
    r = client.post("/api/leads", json=person(), headers=auth_headers)
    assert r.status_code == 201, r.text  # an error here would make the sender submit it again
    assert r.json()["lead"]["id"] in stuck_ids(client, auth_headers)


def test_intake_keeps_the_lead_when_the_queue_is_down(client, auth_headers, monkeypatch):
    monkeypatch.setattr(jobs, "enqueue", boom)
    r = client.post("/api/leads", json=person(), headers=auth_headers)
    assert r.status_code == 201, r.text
    assert r.json()["lead"]["id"] in stuck_ids(client, auth_headers)


def test_process_new_carries_on_past_a_crashing_lead(client, auth_headers, monkeypatch):
    client.post("/api/leads/process-new", headers=auth_headers)  # empty the waiting list
    with SessionLocal() as db:
        first = create_lead(db, LeadInput(**person()))[0].id
        second = create_lead(db, LeadInput(**person()))[0].id
    real = pipeline.process_new_lead
    monkeypatch.setattr(pipeline, "process_new_lead", lambda db, i: boom() if i == first else real(db, i))
    r = client.post("/api/leads/process-new", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["processed"] == 1
    with SessionLocal() as db:
        assert db.get(Lead, second).qualified_at is not None


def test_crash_after_qualification_is_listed_and_rerun_sends_the_alert(client, auth_headers, monkeypatch):
    real = pipeline.alert_on_call
    monkeypatch.setattr(pipeline, "alert_on_call", boom)
    body = person(message="I smell gas near the furnace, please hurry.")
    lead_id = client.post("/api/leads", json=body, headers=auth_headers).json()["lead"]["id"]
    monkeypatch.setattr(pipeline, "alert_on_call", real)

    assert lead_id in stuck_ids(client, auth_headers)  # an emergency with no alert must be visible
    assert client.post(f"/api/errors/leads/{lead_id}/process", headers=auth_headers).status_code == 200
    with SessionLocal() as db:
        kinds = [e.kind for e in db.scalars(select(Email).where(Email.lead_id == lead_id))]
    assert kinds.count("emergency_alert") == 1
    assert kinds.count("instant_reply") == 1
    assert lead_id not in stuck_ids(client, auth_headers)


# ---------------------------------------------------------------- contact matching

def test_two_arrivals_at_once_still_make_one_contact(client, monkeypatch):
    body = person()
    with SessionLocal() as db:
        first, _ = create_lead(db, LeadInput(**body))
        contact_id = first.contact_id
    real, calls = contacts.find_contact, []

    def late(db, email, phone):  # the first lookup ran before the other request had saved
        calls.append(1)
        return None if len(calls) == 1 else real(db, email, phone)

    monkeypatch.setattr(contacts, "find_contact", late)
    with SessionLocal() as db:
        lead, existing = create_lead(db, LeadInput(**body))
        assert existing is True
        assert lead.contact_id == contact_id


def test_email_of_one_customer_with_phone_of_another(client):
    """For example a couple sharing a phone: match on email and leave the other record alone."""
    with SessionLocal() as db:
        by_email = create_lead(db, LeadInput(**person(phone=None)))[0].contact
        by_phone = create_lead(db, LeadInput(**person(email=None)))[0].contact
        email, phone, email_id, phone_id = by_email.email, by_phone.phone, by_email.id, by_phone.id
    with SessionLocal() as db:
        lead, existing = create_lead(db, LeadInput(**person(email=email, phone=phone)))
        assert existing is True
        assert lead.contact_id == email_id
    with SessionLocal() as db:
        assert db.get(Contact, email_id).phone is None
        assert db.get(Contact, phone_id).phone == phone


# ---------------------------------------------------------------- health, sign-in and worker wiring

def test_health_reports_an_unreachable_database(client):
    class Down:
        def execute(self, *_):
            raise OperationalError(str(text("SELECT 1")), {}, Exception("no connection"))

    app.dependency_overrides[get_db] = lambda: Down()
    try:
        r = client.get("/health")
    finally:
        app.dependency_overrides.pop(get_db)
    assert r.status_code == 503
    assert r.json()["status"] == "error"
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("token", ["not-a-token", create_access_token(999_999)])
def test_bad_tokens_are_rejected(client, token):
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_damaged_password_hash_is_just_a_failed_login():
    assert verify_password("anything", "not-a-bcrypt-hash") is False


def test_worker_runs_every_job_the_app_queues():
    registered = {f.__name__ for f in worker.WorkerSettings.functions}
    assert set(jobs.JOBS) <= registered
    scheduled = {c.coroutine.__name__ for c in worker.WorkerSettings.cron_jobs}
    assert scheduled == {"check_escalations", "send_reminders", "run_followups", "sync_pending"}
    assert asyncio.run(worker.ping({})) == "pong"


# ---------------------------------------------------------------- emergency emails are marked urgent

def test_only_emergency_emails_are_sent_as_high_priority(client, auth_headers, monkeypatch):
    sent = []
    monkeypatch.setattr(SmtpProvider, "_send_once", lambda self, mime: sent.append(mime))
    body = person(message="I smell gas near the furnace, please hurry.")
    lead_id = client.post("/api/leads", json=body, headers=auth_headers).json()["lead"]["id"]
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        for msg in (
            emailtemplates.emergency_alert(lead, "tech@example.com"),
            emailtemplates.escalation(lead, "boss@example.com", "Sam"),
            emailtemplates.instant_reply(lead, True, app_settings.reply_template(db)),
        ):
            SmtpProvider().send(msg)
    alert, escalation, reply = sent
    for mime in (alert, escalation):
        assert (mime["X-Priority"], mime["Importance"], mime["Priority"]) == ("1", "high", "urgent")
    assert reply["Importance"] is None  # the customer's copy is not marked
