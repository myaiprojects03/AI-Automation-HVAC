from datetime import timedelta

import pytest
from sqlalchemy import select

from app.db import SessionLocal, utcnow
from app.models import Email, Lead
from app.services import pipeline
from app.services.emailing import Outgoing, send_lead_email

_counter = {"n": 0}


def new_lead(client, auth_headers, **overrides):
    """POST a unique fictional lead through the intake endpoint (runs the whole pipeline)."""
    _counter["n"] += 1
    n = _counter["n"]
    body = {
        "first_name": "Test",
        "last_name": f"Person{n}",
        "email": f"test.person{n}@example.com",
        "phone": f"303555{n:04d}",
        "city": "Denver",
        "state": "CO",
        "message": "My air conditioner is blowing warm air. We're free weekday evenings after 5pm.",
        "source": "website",
    }
    body.update(overrides)
    r = client.post("/api/leads", json=body, headers=auth_headers)
    assert r.status_code == 201, r.text
    return r.json()


def parse(ts):
    from datetime import datetime

    return datetime.fromisoformat(ts)


def test_normal_lead_gets_reply_tags_and_owner(client, auth_headers):
    lead = new_lead(client, auth_headers)["lead"]

    assert lead["status"] == "qualified"
    assert lead["service_type"] == "ac_repair"
    assert lead["urgency"] in ("normal", "high")
    assert lead["is_emergency"] is False
    assert lead["availability_note"] == "Evenings after 5pm"
    assert lead["in_service_area"] is True
    assert lead["qualification_source"] == "rules"
    assert lead["assigned_rep"]["role"] == "sales"

    replies = [e for e in lead["emails"] if e["kind"] == "instant_reply"]
    assert len(replies) == 1
    assert replies[0]["status"] == "sent"
    assert replies[0]["to_email"] == lead["contact"]["email"]
    assert lead["booking_url"] in replies[0]["body_text"]
    assert "/book/" in lead["booking_url"]

    # Speed to lead: the reply goes out well inside the 60 second target.
    assert (parse(lead["first_response_at"]) - parse(lead["created_at"])).total_seconds() < 60


def test_pipeline_is_idempotent(client, auth_headers):
    lead = new_lead(client, auth_headers, message="I smell gas near my furnace, please hurry.")["lead"]
    with SessionLocal() as db:
        pipeline.process_new_lead(db, lead["id"])
        pipeline.process_new_lead(db, lead["id"])
        kinds = [e.kind for e in db.scalars(select(Email).where(Email.lead_id == lead["id"]))]
    assert kinds.count("instant_reply") == 1
    assert kinds.count("emergency_alert") == 1


def test_emergency_alerts_on_call_and_adds_safety_note(client, auth_headers):
    lead = new_lead(client, auth_headers, message="I smell gas near the furnace. We opened the windows.")["lead"]

    assert lead["is_emergency"] is True
    assert lead["urgency"] == "emergency"
    assert lead["assigned_rep"]["is_on_call"] is True
    assert lead["emergency_alerted_at"] is not None

    alerts = [e for e in lead["emails"] if e["kind"] == "emergency_alert"]
    assert len(alerts) == 1 and alerts[0]["subject"].startswith("EMERGENCY")
    reply = next(e for e in lead["emails"] if e["kind"] == "instant_reply")
    assert "leave the home" in reply["body_text"]


def test_unacknowledged_emergency_escalates_to_manager_after_five_minutes(client, auth_headers):
    lead = new_lead(client, auth_headers, message="Burning smell and some smoke from the furnace vents.")["lead"]
    now = utcnow()
    with SessionLocal() as db:
        assert lead["id"] not in pipeline.check_escalations(db, now=now + timedelta(minutes=4))
        assert lead["id"] in pipeline.check_escalations(db, now=now + timedelta(minutes=6))
        # Only once.
        assert lead["id"] not in pipeline.check_escalations(db, now=now + timedelta(minutes=12))
        row = db.scalars(select(Email).where(Email.lead_id == lead["id"], Email.kind == "escalation")).one()
        assert row.to_email.startswith("olivia.brennan")  # the manager


def test_acknowledged_emergency_does_not_escalate(client, auth_headers):
    lead = new_lead(client, auth_headers, message="Water is pouring out of the air handler into the ceiling.")["lead"]
    r = client.post(f"/api/leads/{lead['id']}/acknowledge", headers=auth_headers)
    assert r.status_code == 200 and r.json()["acknowledged_by"] == "Demo Admin"
    with SessionLocal() as db:
        assert lead["id"] not in pipeline.check_escalations(db, now=utcnow() + timedelta(minutes=30))


def test_acknowledge_rejects_non_emergency(client, auth_headers):
    lead = new_lead(client, auth_headers)["lead"]
    assert client.post(f"/api/leads/{lead['id']}/acknowledge", headers=auth_headers).status_code == 400


def test_repeat_inquiry_reuses_the_contact(client, auth_headers):
    first = new_lead(client, auth_headers, email="repeat.customer@example.com", phone="303-555-0142")
    assert first["contact_was_existing"] is False

    # Same email, no phone.
    second = new_lead(client, auth_headers, email="Repeat.Customer@example.com", phone=None)
    # Same phone written differently, no email.
    third = new_lead(client, auth_headers, email=None, phone="(303) 555-0142")

    assert second["contact_was_existing"] and third["contact_was_existing"]
    ids = {first["lead"]["contact"]["id"], second["lead"]["contact"]["id"], third["lead"]["contact"]["id"]}
    assert len(ids) == 1
    assert len({first["lead"]["id"], second["lead"]["id"], third["lead"]["id"]}) == 3  # three leads, one contact


def test_lead_without_email_goes_on_callback_list(client, auth_headers):
    before = client.get("/api/dashboard/summary", headers=auth_headers).json()["callback_list"]
    lead = new_lead(client, auth_headers, email=None, source="phone")["lead"]
    assert lead["emails"] == []
    assert lead["first_response_at"] is None
    assert lead["status"] == "qualified"  # still qualified and assigned, just not emailed
    assert any("callback list" in a["body"] for a in lead["activities"])
    assert client.get("/api/dashboard/summary", headers=auth_headers).json()["callback_list"] == before + 1


def test_out_of_area_lead_goes_to_manager(client, auth_headers):
    lead = new_lead(client, auth_headers, city="Boulder")["lead"]
    assert lead["in_service_area"] is False
    assert lead["assigned_rep"]["role"] == "manager"


def test_intake_requires_a_way_to_reach_the_customer(client, auth_headers):
    r = client.post(
        "/api/leads",
        json={"first_name": "No", "last_name": "Contact", "message": "Hello"},
        headers=auth_headers,
    )
    assert r.status_code == 422


def test_intake_requires_login(client):
    assert client.post("/api/leads", json={}).status_code == 401


def test_failed_send_is_recorded_not_raised(client, auth_headers):
    class Broken:
        name = "broken"

        def send(self, msg):
            raise ConnectionError("smtp down")

    lead = new_lead(client, auth_headers)["lead"]
    with SessionLocal() as db:
        row = send_lead_email(
            db, db.get(Lead, lead["id"]), "instant_reply", Outgoing("a@example.com", "s", "t", "<p>t</p>"), provider=Broken()
        )
        assert row.status == "failed" and "smtp down" in row.error and row.sent_at is None


def test_process_new_runs_pipeline_on_seeded_new_leads(client, auth_headers):
    before = client.get("/api/leads?status=new&limit=100", headers=auth_headers).json()
    assert before["total"] >= 1  # seeded, untouched leads
    assert all(item["urgency"] is None for item in before["items"])

    done = client.post("/api/leads/process-new", headers=auth_headers).json()
    assert done["processed"] == before["total"]

    after = client.get("/api/leads?status=new&limit=100", headers=auth_headers).json()
    assert after["total"] == 0
    detail = client.get(f"/api/leads/{before['items'][0]['id']}", headers=auth_headers).json()
    assert detail["service_type"] and detail["assigned_rep"]


def test_demo_generator(client, auth_headers):
    r = client.post("/api/leads/demo", json={"emergency": True}, headers=auth_headers)
    assert r.status_code == 201
    assert r.json()["lead"]["is_emergency"] is True

    r = client.post("/api/leads/demo", json={"returning_customer": True}, headers=auth_headers)
    assert r.json()["contact_was_existing"] is True

    r = client.post("/api/leads/demo", json={"no_email": True}, headers=auth_headers)
    assert r.json()["lead"]["contact"]["email"] is None


def test_summary_counts_unacknowledged_emergencies(client, auth_headers):
    lead = new_lead(client, auth_headers, message="Smoke is coming out of the furnace.")["lead"]
    s = client.get("/api/dashboard/summary", headers=auth_headers).json()
    assert s["unacknowledged_emergencies"] >= 1
    client.post(f"/api/leads/{lead['id']}/acknowledge", headers=auth_headers)
    s2 = client.get("/api/dashboard/summary", headers=auth_headers).json()
    assert s2["unacknowledged_emergencies"] == s["unacknowledged_emergencies"] - 1


@pytest.mark.parametrize("path", ["/api/leads/process-new", "/api/leads/demo"])
def test_pipeline_endpoints_require_login(client, path):
    assert client.post(path, json={}).status_code == 401
