"""Phase 6: settings, pipeline board, open estimates, callback list, emergency list and the error monitor."""
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, select

from app.config import settings
from app.db import SessionLocal, utcnow
from app.models import AppSetting, Email, Lead, Rep
from app.services import booking, emailing, monitor


@pytest.fixture
def clean_settings():
    """Settings are stored in the (shared) test database: put them back after each test."""
    with SessionLocal() as db:
        default = db.scalar(select(Rep.id).where(Rep.is_on_call.is_(True)))
    yield
    with SessionLocal() as db:
        db.execute(delete(AppSetting))
        for rep in db.scalars(select(Rep)).all():
            rep.is_on_call = rep.id == default
        db.commit()


@pytest.fixture
def user_headers(client):
    """A second account. Only the first account is an admin."""
    r = client.post("/api/auth/signup", json={"email": "staff.member@example.com", "full_name": "Staff Member", "password": "staff-password-1"})
    if r.status_code == 409:
        r = client.post("/api/auth/login", json={"email": "staff.member@example.com", "password": "staff-password-1"})
    assert r.status_code in (200, 201), r.text
    assert r.json()["user"]["role"] == "user"
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def lead_row(lead_id):
    with SessionLocal() as db:
        return db.get(Lead, lead_id)


# ------------------------------------------------------------------ settings

def test_settings_defaults_and_permissions(client, auth_headers, user_headers, clean_settings):
    s = client.get("/api/settings", headers=auth_headers).json()
    assert s["can_edit"] is True
    assert s["business_hours"] == {"open_hour": settings.business_open_hour, "close_hour": settings.business_close_hour, "days": settings.business_days}
    assert s["reply_template"] == s["reply_defaults"]
    assert s["on_call"]["current_rep_id"] == s["on_call"]["default_rep_id"]

    assert client.get("/api/settings", headers=user_headers).json()["can_edit"] is False
    r = client.put("/api/settings/business-hours", json={"open_hour": 9, "close_hour": 12, "days": [0]}, headers=user_headers)
    assert r.status_code == 403
    assert client.put("/api/settings/business-hours", json={"open_hour": 9, "close_hour": 12, "days": [0]}).status_code == 401


def test_business_hours_change_the_booking_slots(client, auth_headers, make_lead, clean_settings):
    r = client.put("/api/settings/business-hours", json={"open_hour": 9, "close_hour": 12, "days": [1, 3]}, headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["business_hours"] == {"open_hour": 9, "close_hour": 12, "days": [1, 3]}

    lead = make_lead()
    token = lead["booking_url"].rsplit("/", 1)[1]
    days = client.get(f"/api/public/booking/{token}/slots").json()["days"]
    assert days
    tz = ZoneInfo(settings.timezone)
    with SessionLocal() as db:
        found = booking.available_slots(db)
    assert found and all(s.start.astimezone(tz).weekday() in (1, 3) for s in found)
    assert all(9 <= s.start.astimezone(tz).hour < 12 for s in found)


@pytest.mark.parametrize(
    "body",
    [
        {"open_hour": 12, "close_hour": 9, "days": [0]},
        {"open_hour": 9, "close_hour": 9, "days": [0]},
        {"open_hour": -1, "close_hour": 9, "days": [0]},
        {"open_hour": 8, "close_hour": 24, "days": [0]},
        {"open_hour": 8, "close_hour": 17, "days": []},
        {"open_hour": 8, "close_hour": 17, "days": [7]},
    ],
)
def test_business_hours_validation(client, auth_headers, clean_settings, body):
    assert client.put("/api/settings/business-hours", json=body, headers=auth_headers).status_code == 422


def test_reply_template_changes_the_instant_reply(client, auth_headers, make_lead, clean_settings):
    new = {
        "greeting": "Hello {first_name}! {company} here, got your message.",
        "normal": "Grab a time that suits you:",
        "urgent": "We are on it right now.",
    }
    assert client.put("/api/settings/reply-template", json=new, headers=auth_headers).status_code == 200

    lead = make_lead()
    body = next(e for e in lead["emails"] if e["kind"] == "instant_reply")["body_text"]
    assert f"Hello Book! {settings.company_name} here, got your message." in body
    assert "Grab a time that suits you:" in body
    assert lead["booking_url"] in body

    urgent = make_lead(message="There is a gas smell and the furnace is banging")
    body = next(e for e in urgent["emails"] if e["kind"] == "instant_reply")["body_text"]
    assert "We are on it right now." in body
    assert "leave the home now and call 911" in body  # the safety note can't be edited away


def test_reply_template_validation_and_escaping(client, auth_headers, make_lead, clean_settings):
    ok = {"greeting": "Hi {first_name}", "normal": "Book:", "urgent": "Urgent."}
    assert client.put("/api/settings/reply-template", json={**ok, "normal": "   "}, headers=auth_headers).status_code == 422
    assert client.put("/api/settings/reply-template", json={**ok, "urgent": "x" * 401}, headers=auth_headers).status_code == 422

    # Markup is escaped in the HTML version and stray braces don't break anything.
    tricky = {**ok, "greeting": "Hi {first_name} <script>alert(1)</script> {oops}"}
    assert client.put("/api/settings/reply-template", json=tricky, headers=auth_headers).status_code == 200
    lead = make_lead()
    with SessionLocal() as db:
        html = db.scalar(select(Email.body_html).where(Email.lead_id == lead["id"], Email.kind == "instant_reply"))
    assert "<script>" not in html and "&lt;script&gt;" in html and "{oops}" in html


def test_on_call_schedule_picks_todays_rep(client, auth_headers, make_lead, clean_settings):
    s = client.get("/api/settings", headers=auth_headers).json()
    default = s["on_call"]["default_rep_id"]
    other = next(r for r in s["reps"] if r["id"] != default and r["role"] in ("technician", "manager"))
    today = utcnow().astimezone(ZoneInfo(settings.timezone)).weekday()

    r = client.put("/api/settings/on-call", json={"default_rep_id": default, "schedule": {str(today): other["id"]}}, headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["on_call"]["current_rep_id"] == other["id"]
    assert r.json()["on_call"]["schedule"][str(today)] == other["id"]

    lead = make_lead(message="I smell gas near the furnace, please hurry.")
    alert = next(e for e in lead["emails"] if e["kind"] == "emergency_alert")
    with SessionLocal() as db:
        assert alert["to_email"] == db.get(Rep, other["id"]).email

    # Without a schedule entry for today the default on-call person is used again.
    r = client.put("/api/settings/on-call", json={"default_rep_id": default, "schedule": {}}, headers=auth_headers)
    assert r.json()["on_call"]["current_rep_id"] == default


def test_on_call_validation(client, auth_headers, clean_settings):
    assert client.put("/api/settings/on-call", json={"default_rep_id": 99999, "schedule": {}}, headers=auth_headers).status_code == 422
    assert client.put("/api/settings/on-call", json={"default_rep_id": None, "schedule": {"1": 99999}}, headers=auth_headers).status_code == 422
    assert client.put("/api/settings/on-call", json={"default_rep_id": None, "schedule": {"9": None}}, headers=auth_headers).status_code == 422


def test_changing_default_on_call_moves_the_flag(client, auth_headers, clean_settings):
    s = client.get("/api/settings", headers=auth_headers).json()
    other = next(r for r in s["reps"] if r["id"] != s["on_call"]["default_rep_id"])
    r = client.put("/api/settings/on-call", json={"default_rep_id": other["id"], "schedule": {}}, headers=auth_headers).json()
    assert r["on_call"]["default_rep_id"] == other["id"]
    assert [x["id"] for x in r["reps"] if x["is_on_call"]] == [other["id"]]


# ------------------------------------------------------------------ pipeline board

def test_pipeline_board_matches_the_inbox(client, auth_headers):
    board = client.get("/api/pipeline", headers=auth_headers).json()
    by_stage = {c["stage"]: c for c in board["columns"]}
    assert [c["stage"] for c in board["columns"]][:5] == ["new", "contacted", "qualified", "booked", "estimate_sent"]

    def inbox_total(status):
        return client.get("/api/leads", params={"status": status, "limit": 1}, headers=auth_headers).json()["total"]

    for status in ("new", "contacted", "qualified", "booked", "estimate_sent"):
        assert by_stage[status]["total"] == inbox_total(status)
    assert by_stage["done"]["total"] == inbox_total("won") + inbox_total("completed")
    assert all(len(c["cards"]) <= board["card_limit"] for c in board["columns"])
    assert by_stage["estimate_sent"]["value"] is not None


def test_pipeline_card_moves_with_status(client, auth_headers, make_lead):
    lead = make_lead()
    stage_of = lambda: next(  # noqa: E731
        c["stage"] for c in client.get("/api/pipeline", headers=auth_headers).json()["columns"] if any(x["id"] == lead["id"] for x in c["cards"])
    )
    assert stage_of() == "qualified"
    client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": "1800"}, headers=auth_headers)
    assert stage_of() == "estimate_sent"
    client.post(f"/api/leads/{lead['id']}/complete", headers=auth_headers)
    assert stage_of() == "done"


# ------------------------------------------------------------------ open estimates

def estimate_row(client, auth_headers, lead_id):
    rows = client.get("/api/estimates", headers=auth_headers).json()["items"]
    return next((r for r in rows if r["lead_id"] == lead_id), None)


def test_open_estimates_list_and_follow_up_status(client, auth_headers, make_lead):
    lead = make_lead()
    assert estimate_row(client, auth_headers, lead["id"]) is None  # no estimate yet

    client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": "2400"}, headers=auth_headers)
    row = estimate_row(client, auth_headers, lead["id"])
    assert row["amount"] == "2400.00" and row["days_open"] == 0 and row["follow_ups_sent"] == 0
    assert row["customer_replied"] is False

    # Follow-ups are off in tests, so the row says so instead of promising an email.
    assert row["follow_up_tone"] == "stopped" and "switched off" in row["follow_up"]

    client.post(f"/api/leads/{lead['id']}/replied", headers=auth_headers)
    row = estimate_row(client, auth_headers, lead["id"])
    assert row["customer_replied"] is True and "replied" in row["follow_up"]

    totals = client.get("/api/estimates", headers=auth_headers).json()
    assert float(totals["total_value"]) >= 2400
    sent_dates = [r["sent_at"] for r in totals["items"]]
    assert sent_dates == sorted(sent_dates)  # oldest first

    client.post(f"/api/leads/{lead['id']}/complete", headers=auth_headers)
    assert estimate_row(client, auth_headers, lead["id"]) is None  # decided: off the list


def test_open_estimates_show_the_next_follow_up(client, auth_headers, make_lead, monkeypatch):
    monkeypatch.setattr(settings, "followups_enabled", True)
    lead = make_lead()
    client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": "900"}, headers=auth_headers)
    row = estimate_row(client, auth_headers, lead["id"])
    assert row["follow_up_tone"] == "ok" and "Estimate follow-up 1 of 3" in row["follow_up"]
    assert row["next_due_at"] is not None

    with SessionLocal() as db:
        db.get(Lead, lead["id"]).contact.unsubscribed_at = utcnow()
        db.commit()
    row = estimate_row(client, auth_headers, lead["id"])
    assert row["follow_up_tone"] == "stopped" and "Opted out" in row["follow_up"]


# ------------------------------------------------------------------ callback list

def test_callback_list_and_called_button(client, auth_headers, make_lead):
    phone_lead = make_lead(email=None, message="Please call me about a new furnace")
    assert not any(e["kind"] == "instant_reply" for e in phone_lead["emails"])

    rows = client.get("/api/callbacks", headers=auth_headers).json()
    mine = next(r for r in rows if r["lead_id"] == phone_lead["id"])
    assert mine["phone"] and mine["message"].startswith("Please call me")

    r = client.post(f"/api/leads/{phone_lead['id']}/called", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["first_response_at"] is not None and r.json()["status"] in ("contacted", "qualified")
    assert any(a["type"] == "call" for a in r.json()["activities"])
    assert not any(x["lead_id"] == phone_lead["id"] for x in client.get("/api/callbacks", headers=auth_headers).json())


def test_callback_list_puts_emergencies_first(client, auth_headers, make_lead):
    quiet = make_lead(email=None, message="Please call me about a tune-up")
    urgent = make_lead(email=None, message="Gas smell in the basement and the furnace is banging, emergency")
    ids = [r["lead_id"] for r in client.get("/api/callbacks", headers=auth_headers).json()]
    assert ids.index(urgent["id"]) < ids.index(quiet["id"])


def test_callback_list_skips_leads_with_email(client, auth_headers, make_lead):
    lead = make_lead()
    assert not any(r["lead_id"] == lead["id"] for r in client.get("/api/callbacks", headers=auth_headers).json())


# ------------------------------------------------------------------ emergencies

def test_emergency_list_until_acknowledged(client, auth_headers, make_lead):
    lead = make_lead(message="Furnace is banging loudly and there is a gas smell. Emergency!")
    assert lead["is_emergency"]
    open_now = [e["lead_id"] for e in client.get("/api/emergencies", headers=auth_headers).json()]
    assert lead["id"] in open_now
    client.post(f"/api/leads/{lead['id']}/acknowledge", headers=auth_headers)
    assert lead["id"] not in [e["lead_id"] for e in client.get("/api/emergencies", headers=auth_headers).json()]


# ------------------------------------------------------------------ error monitor

class FailingProvider:
    name = "failing"

    def send(self, msg):
        raise OSError("mail server is down")


@pytest.fixture
def mail_down(monkeypatch):
    monkeypatch.setattr(emailing, "get_provider", lambda: FailingProvider())


def errors(client, auth_headers):
    return client.get("/api/errors", headers=auth_headers).json()


def test_failed_instant_reply_shows_up_and_retry_fixes_it(client, auth_headers, make_lead, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(emailing, "get_provider", lambda: FailingProvider())
        lead = make_lead()
    assert lead["first_response_at"] is None

    item = next(e for e in errors(client, auth_headers)["emails"] if e["lead_id"] == lead["id"])
    assert item["kind"] == "instant_reply" and "mail server is down" in item["error"]
    assert item["auto_retry"] is False

    r = client.post(f"/api/errors/emails/{item['id']}/retry", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"resolved": True, "message": "Sent."}
    fixed = client.get(f"/api/leads/{lead['id']}", headers=auth_headers).json()
    assert fixed["first_response_at"] is not None  # the real pipeline step ran, not just a resend
    assert any(a["body"].startswith("Failed 'instant reply' email retried") for a in fixed["activities"])
    assert not any(e["lead_id"] == lead["id"] for e in errors(client, auth_headers)["emails"])

    # Retrying something that is already fixed is refused, not sent twice.
    assert client.post(f"/api/errors/emails/{item['id']}/retry", headers=auth_headers).status_code == 409
    assert sum(1 for e in fixed["emails"] if e["kind"] == "instant_reply" and e["status"] == "sent") == 1


def test_retry_that_fails_again_stays_listed(client, auth_headers, make_lead, mail_down):
    lead = make_lead()
    item = next(e for e in errors(client, auth_headers)["emails"] if e["lead_id"] == lead["id"])
    r = client.post(f"/api/errors/emails/{item['id']}/retry", headers=auth_headers)
    assert r.status_code == 200 and r.json()["resolved"] is False
    still = [e for e in errors(client, auth_headers)["emails"] if e["lead_id"] == lead["id"]]
    assert len(still) == 1  # one entry per lead and kind, not one per attempt


def test_failed_emergency_alert_is_retried_through_the_pipeline(client, auth_headers, make_lead, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(emailing, "get_provider", lambda: FailingProvider())
        lead = make_lead(message="Furnace is banging and I smell gas, emergency")
    assert lead["emergency_alerted_at"] is None
    item = next(e for e in errors(client, auth_headers)["emails"] if e["lead_id"] == lead["id"] and e["kind"] == "emergency_alert")
    assert client.post(f"/api/errors/emails/{item['id']}/retry", headers=auth_headers).json()["resolved"] is True
    assert client.get(f"/api/leads/{lead['id']}", headers=auth_headers).json()["emergency_alerted_at"] is not None


def test_failed_booking_email_is_resent_as_stored(client, auth_headers, make_lead, monkeypatch):
    lead = make_lead()
    token = lead["booking_url"].rsplit("/", 1)[1]
    with SessionLocal() as db:
        start = booking.available_slots(db)[0].start
    with monkeypatch.context() as m:
        m.setattr(emailing, "get_provider", lambda: FailingProvider())
        assert client.post(f"/api/public/booking/{token}/book", json={"starts_at": start.isoformat()}).status_code == 200
    item = next(e for e in errors(client, auth_headers)["emails"] if e["lead_id"] == lead["id"] and e["kind"] == "booking_confirmation")
    assert client.post(f"/api/errors/emails/{item['id']}/retry", headers=auth_headers).json()["resolved"] is True
    sent = [e for e in client.get(f"/api/leads/{lead['id']}", headers=auth_headers).json()["emails"] if e["kind"] == "booking_confirmation" and e["status"] == "sent"]
    assert len(sent) == 1


def test_unsubscribed_customer_is_not_retried_for_marketing(client, auth_headers, make_lead, mail_down):
    lead = make_lead()
    with SessionLocal() as db:
        row = db.get(Lead, lead["id"])
        msg = emailing.Outgoing(to=row.contact.email, subject="Tune-up", text="t", html="<p>t</p>")
        emailing.send_lead_email(db, row, "seasonal_spring_2099", msg)
        assert any(e.lead_id == lead["id"] and e.kind == "seasonal_spring_2099" for e in monitor.open_failed_emails(db))
        row.contact.unsubscribed_at = utcnow()
        db.commit()
        # Opting out resolves it: it must not come back as something to retry.
        assert not any(e.lead_id == lead["id"] and e.kind == "seasonal_spring_2099" for e in monitor.open_failed_emails(db))


def test_failed_crm_sync_listed_with_retry_path(client, auth_headers, make_lead):
    lead = make_lead()
    with SessionLocal() as db:
        row = db.get(Lead, lead["id"])
        row.crm_sync_status, row.crm_sync_attempts, row.crm_sync_error = "failed", settings.crm_max_attempts, "HubSpot said 403"
        row.crm_last_attempt_at = utcnow()
        db.commit()
    item = next(c for c in errors(client, auth_headers)["crm"] if c["lead_id"] == lead["id"])
    assert item["gave_up"] is True and item["error"] == "HubSpot said 403"
    # The retry button reuses POST /api/leads/{id}/crm-sync, which says plainly when no CRM is connected.
    assert client.post(f"/api/leads/{lead['id']}/crm-sync", headers=auth_headers).status_code == 409


def test_crashed_pipeline_is_listed_and_can_be_rerun(client, auth_headers, make_lead, monkeypatch):
    from app import jobs
    from app.services import pipeline

    lead = make_lead()
    with SessionLocal() as db:  # put it back to "never processed"
        row = db.get(Lead, lead["id"])
        row.status, row.qualified_at, row.first_response_at, row.assigned_rep_id = "new", None, None, None
        db.commit()

    real = pipeline.process_new_lead

    def boom(db, lead_id):
        raise RuntimeError("qualifier exploded")

    monkeypatch.setattr(pipeline, "process_new_lead", boom)
    with pytest.raises(RuntimeError):
        jobs.process_lead(lead["id"])
    monkeypatch.setattr(pipeline, "process_new_lead", real)

    item = next(s for s in errors(client, auth_headers)["stuck"] if s["lead_id"] == lead["id"])
    assert "qualifier exploded" in item["error"]

    r = client.post(f"/api/errors/leads/{lead['id']}/process", headers=auth_headers)
    assert r.status_code == 200
    assert client.get(f"/api/leads/{lead['id']}", headers=auth_headers).json()["status"] != "new"
    assert not any(s["lead_id"] == lead["id"] for s in errors(client, auth_headers)["stuck"])
    assert client.post(f"/api/errors/leads/{lead['id']}/process", headers=auth_headers).status_code == 409


def test_leads_waiting_for_the_process_button_are_not_errors(client, auth_headers):
    """The demo data leaves some leads "new" on purpose; nothing failed, so they are not listed."""
    waiting = client.get("/api/leads", params={"status": "new", "limit": 100}, headers=auth_headers).json()["items"]
    listed = {s["lead_id"] for s in errors(client, auth_headers)["stuck"]}
    assert not listed & {lead["id"] for lead in waiting}


def test_error_total_counts_every_kind(client, auth_headers):
    r = errors(client, auth_headers)
    assert r["total"] == len(r["emails"]) + len(r["crm"]) + len(r["stuck"])


def test_endpoints_need_login(client):
    for path in ("/api/pipeline", "/api/estimates", "/api/callbacks", "/api/emergencies", "/api/errors", "/api/settings"):
        assert client.get(path).status_code == 401
