from datetime import timedelta

import pytest
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal, utcnow
from app.models import Activity, Contact, Lead
from app.services import crm, crm_sync
from app.services.crm import ContactData, CrmError, DealData, HubSpotCrm, MockCrm


@pytest.fixture
def mock_crm(monkeypatch):
    monkeypatch.setattr(settings, "crm_provider", "mock")
    monkeypatch.setattr(crm, "_cached", None)
    return crm.get_crm()


def _lead(lead_id):
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        db.refresh(lead)
        return {
            "status": lead.crm_sync_status, "attempts": lead.crm_sync_attempts, "error": lead.crm_sync_error,
            "deal": lead.crm_deal_id, "contact_crm_id": db.get(Contact, lead.contact_id).crm_id,
            "unsynced": db.scalar(select(Activity.id).where(Activity.lead_id == lead_id, Activity.crm_synced_at.is_(None))),
        }


def _sync(lead_id, provider=None):
    with SessionLocal() as db:
        return crm_sync.sync_lead(db, lead_id, provider)


# ---------- sync service (mock CRM) ----------

def test_new_lead_reaches_the_crm_with_contact_deal_and_notes(mock_crm, make_lead):
    lead = make_lead()
    row = _lead(lead["id"])
    assert row["status"] == "ok" and row["attempts"] == 0 and row["error"] is None
    assert row["unsynced"] is None
    assert row["contact_crm_id"] in mock_crm.contacts
    assert mock_crm.contacts[row["contact_crm_id"]]["email"] == lead["contact"]["email"]
    deal = mock_crm.deals[row["deal"]]
    assert deal["status"] in ("qualified", "contacted") and deal["contact_id"] == row["contact_crm_id"]
    assert deal["name"].endswith(f"(#{lead['id']})")
    assert len(mock_crm.notes) >= 3  # instant reply, qualification, assignment


def test_syncing_twice_sends_nothing_twice(mock_crm, make_lead):
    lead = make_lead()
    contacts, deals, notes = len(mock_crm.contacts), len(mock_crm.deals), len(mock_crm.notes)
    assert _sync(lead["id"]) is True
    assert (len(mock_crm.contacts), len(mock_crm.deals), len(mock_crm.notes)) == (contacts, deals, notes)


def test_returning_customer_reuses_the_crm_contact(mock_crm, make_lead):
    first = make_lead()
    second = make_lead(email=first["contact"]["email"], phone=None)
    assert second["contact"]["id"] == first["contact"]["id"]
    a, b = _lead(first["id"]), _lead(second["id"])
    assert a["contact_crm_id"] == b["contact_crm_id"]
    assert a["deal"] != b["deal"]  # a new inquiry is a new deal on the same contact
    same = [c for c in mock_crm.contacts.values() if c.get("email") == first["contact"]["email"]]
    assert len(same) == 1


def test_stage_follows_lead_status_and_estimate_amount(mock_crm, make_lead):
    lead = make_lead()
    with SessionLocal() as db:
        row = db.get(Lead, lead["id"])
        row.status, row.estimate_amount = "estimate_sent", 4200
        db.add(Activity(lead_id=row.id, type="estimate", body="Estimate sent."))
        db.commit()
    assert _lead(lead["id"])["unsynced"] is not None
    assert _sync(lead["id"]) is True
    deal = mock_crm.deals[_lead(lead["id"])["deal"]]
    assert deal["status"] == "estimate_sent" and deal["amount"] == 4200.0
    assert any("Estimate sent." in n["body"] for n in mock_crm.notes)


def test_failure_is_recorded_and_retried_after_the_wait(mock_crm, make_lead):
    lead = make_lead()
    with SessionLocal() as db:
        db.get(Lead, lead["id"]).status = "booked"
        db.add(Activity(lead_id=lead["id"], type="note", body="Booked."))
        db.commit()
    mock_crm.fail_next = [CrmError("HubSpot is down")]
    assert _sync(lead["id"]) is False
    row = _lead(lead["id"])
    assert row["status"] == "failed" and row["attempts"] == 1 and "HubSpot is down" in row["error"]

    with SessionLocal() as db:
        assert lead["id"] not in crm_sync.pending_lead_ids(db, limit=1000)  # still inside the wait
        db.get(Lead, lead["id"]).crm_last_attempt_at = utcnow() - timedelta(minutes=5)
        db.commit()
        assert lead["id"] in crm_sync.pending_lead_ids(db, limit=1000)
        assert crm_sync.sync_pending(db, limit=1000) >= 1
    row = _lead(lead["id"])
    assert row["status"] == "ok" and row["attempts"] == 0 and row["error"] is None
    assert mock_crm.deals[row["deal"]]["status"] == "booked"


def test_permanent_failure_stops_automatic_retries(mock_crm, make_lead):
    lead = make_lead()
    with SessionLocal() as db:
        db.add(Activity(lead_id=lead["id"], type="note", body="Something new."))
        db.commit()
    mock_crm.fail_next = [CrmError("bad token", retryable=False)]
    assert _sync(lead["id"]) is False
    assert _lead(lead["id"])["attempts"] >= settings.crm_max_attempts
    with SessionLocal() as db:
        db.get(Lead, lead["id"]).crm_last_attempt_at = utcnow() - timedelta(days=1)
        db.commit()
        assert lead["id"] not in crm_sync.pending_lead_ids(db, limit=1000)
        assert lead["id"] in crm_sync.pending_lead_ids(db, limit=1000, ignore_wait=True)  # manual "sync all"
    assert _sync(lead["id"]) is True  # and a manual retry works once the cause is fixed


def test_a_failure_halfway_resumes_without_duplicates(mock_crm, make_lead):
    lead = make_lead()
    base = {"c": len(mock_crm.contacts), "d": len(mock_crm.deals), "n": len(mock_crm.notes)}
    with SessionLocal() as db:
        for i in range(3):
            db.add(Activity(lead_id=lead["id"], type="note", body=f"Extra {i}"))
        db.commit()
    mock_crm.fail_next = [None, None, None, CrmError("blip")]  # contact ok, deal ok, first note ok, second note fails
    assert _sync(lead["id"]) is False
    assert len(mock_crm.notes) == base["n"] + 1
    assert _sync(lead["id"]) is True
    assert len(mock_crm.notes) == base["n"] + 3
    assert (len(mock_crm.contacts), len(mock_crm.deals)) == (base["c"], base["d"])


def test_no_crm_means_no_sync(make_lead):  # default test config: CRM_PROVIDER=none
    lead = make_lead()
    assert _lead(lead["id"])["status"] is None
    assert _sync(lead["id"]) is False


# ---------- API ----------

def test_crm_status_endpoint(client, auth_headers):
    off = client.get("/api/crm/status", headers=auth_headers).json()
    assert off["provider"] == "none" and off["connected"] is False
    assert client.post("/api/crm/sync", headers=auth_headers).status_code == 409


def test_manual_sync_and_backfill(client, auth_headers, mock_crm, make_lead):
    lead = make_lead()
    with SessionLocal() as db:
        row = db.get(Lead, lead["id"])
        row.crm_sync_status = None
        db.query(Activity).filter(Activity.lead_id == row.id).update({"crm_synced_at": None})
        db.commit()
    r = client.post(f"/api/leads/{lead['id']}/crm-sync", headers=auth_headers)
    assert r.status_code == 200 and r.json()["crm_sync_status"] == "ok" and r.json()["crm_deal_id"]

    s = client.get("/api/crm/status", headers=auth_headers).json()
    assert s["provider"] == "mock" and s["connected"] is True
    queued = client.post("/api/crm/sync", headers=auth_headers).json()["queued"]
    assert queued > 0  # the seeded demo leads have never been synced
    after = client.get("/api/crm/status", headers=auth_headers).json()
    assert after["pending"] == 0 and after["failed"] == 0 and after["synced"] >= queued


def test_booking_and_ack_trigger_a_sync(client, auth_headers, mock_crm, make_lead):
    lead = make_lead()
    slots = client.get(f"/api/public/booking/{lead['booking_url'].rsplit('/', 1)[1]}/slots").json()
    when = slots["days"][0]["slots"][0]
    token = lead["booking_url"].rsplit("/", 1)[1]
    assert client.post(f"/api/public/booking/{token}/book", json={"starts_at": when}).status_code == 200
    assert mock_crm.deals[_lead(lead["id"])["deal"]]["status"] == "booked"
    assert client.post(f"/api/public/booking/{token}/cancel").status_code == 200
    assert mock_crm.deals[_lead(lead["id"])["deal"]]["status"] == "qualified"


# ---------- HubSpot adapter (scripted HTTP) ----------

class Resp:
    def __init__(self, code=200, body=None, headers=None):
        self.status_code, self._body, self.headers = code, body, headers or {}
        self.text = str(body) if body is not None else ""
        self.content = b"x" if body is not None else b""

    def json(self):
        return self._body


class Script:
    """Fake requests.Session: replies come from a queue; every request is recorded."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def request(self, method, url, json=None, timeout=None):
        self.calls.append((method, url.replace(crm.API, ""), json))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def hubspot(*replies):
    script = Script(*replies)
    return HubSpotCrm(session=script, token="t", pause=lambda s: None), script


PERSON = ContactData(first_name="Jane", last_name="Doe", email="jane@example.com", phone="+13035550100", city="Denver")
PIPELINES = Resp(200, {"results": [{"id": "default", "label": "Sales Pipeline", "stages": [
    {"id": "appointmentscheduled", "label": "Appointment Scheduled", "displayOrder": 0},
    {"id": "qualifiedtobuy", "label": "Qualified To Buy", "displayOrder": 1},
    {"id": "presentationscheduled", "label": "Presentation Scheduled", "displayOrder": 2},
    {"id": "contractsent", "label": "Contract Sent", "displayOrder": 4},
    {"id": "closedwon", "label": "Closed Won", "displayOrder": 5},
    {"id": "closedlost", "label": "Closed Lost", "displayOrder": 6}]}]})


def test_hubspot_creates_a_contact_only_when_email_and_phone_both_miss():
    h, s = hubspot(Resp(200, {"results": []}), Resp(200, {"results": []}), Resp(201, {"id": "501"}))
    assert h.upsert_contact(PERSON) == "501"
    methods = [(m, p) for m, p, _ in s.calls]
    assert methods == [("POST", "/crm/v3/objects/contacts/search")] * 2 + [("POST", "/crm/v3/objects/contacts")]
    assert s.calls[0][2]["filterGroups"][0]["filters"][0]["propertyName"] == "email"
    assert s.calls[1][2]["filterGroups"][0]["filters"][0]["propertyName"] == "phone"
    assert s.calls[2][2]["properties"]["lifecyclestage"] == "lead"


def test_hubspot_matches_on_email_then_updates_instead_of_creating():
    h, s = hubspot(Resp(200, {"results": [{"id": "77"}]}), Resp(200, {"id": "77"}))
    assert h.upsert_contact(PERSON) == "77"
    assert [m for m, _, _ in s.calls] == ["POST", "PATCH"] and s.calls[1][1] == "/crm/v3/objects/contacts/77"


def test_hubspot_matches_on_phone_when_email_is_unknown():
    h, s = hubspot(Resp(200, {"results": []}), Resp(200, {"results": [{"id": "88"}]}), Resp(200, {"id": "88"}))
    assert h.upsert_contact(PERSON) == "88"


def test_hubspot_uses_the_stored_id_without_searching():
    h, s = hubspot(Resp(200, {"id": "9"}))
    assert h.upsert_contact(PERSON, known_id="9") == "9"
    assert [(m, p) for m, p, _ in s.calls] == [("PATCH", "/crm/v3/objects/contacts/9")]


def test_hubspot_recovers_when_the_stored_contact_was_deleted():
    h, s = hubspot(Resp(404, {"message": "gone"}), Resp(200, {"results": [{"id": "12"}]}), Resp(200, {"id": "12"}))
    assert h.upsert_contact(PERSON, known_id="9") == "12"


def test_hubspot_conflict_on_create_uses_the_existing_contact():
    """The search index lags behind writes; the 409 reply names the contact that already exists."""
    h, _ = hubspot(Resp(200, {"results": []}), Resp(200, {"results": []}),
                   Resp(409, {"message": "Contact already exists. Existing ID: 4242"}))
    assert h.upsert_contact(PERSON) == "4242"


def test_hubspot_retries_rate_limits_then_gives_up_as_retryable():
    h, s = hubspot(Resp(429, {}), Resp(200, {"results": [{"id": "1"}]}), Resp(200, {"id": "1"}))
    assert h.upsert_contact(PERSON) == "1" and len(s.calls) == 3

    h, s = hubspot(Resp(429, {}), Resp(500, {}), Resp(503, {}))
    with pytest.raises(CrmError) as err:
        h.upsert_contact(PERSON)
    assert err.value.retryable and len(s.calls) == 3

    h, _ = hubspot(ConnectionError("dns"), ConnectionError("dns"), ConnectionError("dns"))
    with pytest.raises(CrmError) as err:
        h.upsert_contact(PERSON)
    assert err.value.retryable


def test_hubspot_bad_token_is_not_retryable():
    h, s = hubspot(Resp(401, {"message": "invalid token"}))
    with pytest.raises(CrmError) as err:
        h.upsert_contact(PERSON)
    assert not err.value.retryable and len(s.calls) == 1


def test_hubspot_deal_stage_mapping_and_associations():
    h, s = hubspot(PIPELINES, Resp(201, {"id": "d1"}), Resp(200, {"id": "d1"}))
    deal = DealData(name="AC Repair: Jane Doe (#1)", status="booked", amount=1500, description="notes")
    assert h.upsert_deal("c1", deal) == "d1"
    method, path, body = s.calls[1]
    assert (method, path) == ("POST", "/crm/v3/objects/deals")
    assert body["properties"]["dealstage"] == "presentationscheduled" and body["properties"]["pipeline"] == "default"
    assert body["properties"]["amount"] == "1500.00"
    assert body["associations"][0]["to"]["id"] == "c1" and body["associations"][0]["types"][0]["associationTypeId"] == 3

    deal.status = "completed"
    assert h.upsert_deal("c1", deal, known_id="d1") == "d1"  # pipeline is cached, so just the PATCH
    assert s.calls[2][:2] == ("PATCH", "/crm/v3/objects/deals/d1") and s.calls[2][2]["properties"]["dealstage"] == "closedwon"


def test_hubspot_stage_falls_back_to_labels_for_a_custom_pipeline():
    custom = Resp(200, {"results": [{"id": "p9", "label": "HVAC Leads", "stages": [
        {"id": "s1", "label": "Inbox", "displayOrder": 0}, {"id": "s2", "label": "Estimate out", "displayOrder": 1},
        {"id": "s3", "label": "Won", "displayOrder": 2}, {"id": "s4", "label": "Lost", "displayOrder": 3}]}]})
    h, _ = hubspot(custom)
    assert h.stage_for("new") == ("p9", "s1")
    assert h.stage_for("estimate_sent") == ("p9", "s2")
    assert h.stage_for("completed") == ("p9", "s3")
    assert h.stage_for("lost") == ("p9", "s4")
    assert h.stage_for("booked") == ("p9", "s1")  # nothing matches: first stage


def test_hubspot_note_is_attached_to_contact_and_deal():
    h, s = hubspot(Resp(201, {"id": "n1"}))
    assert h.add_note("c1", "d1", "hello", utcnow()) == "n1"
    props = s.calls[0][2]
    assert props["properties"]["hs_note_body"] == "hello"
    assert {a["to"]["id"]: a["types"][0]["associationTypeId"] for a in props["associations"]} == {"c1": 202, "d1": 214}


def test_factory_picks_provider_from_settings(monkeypatch):
    monkeypatch.setattr(crm, "_cached", None)
    monkeypatch.setattr(settings, "crm_provider", "auto")
    monkeypatch.setattr(settings, "hubspot_private_app_token", "")
    assert crm.get_crm().name == "none"
    monkeypatch.setattr(settings, "hubspot_private_app_token", "pat-test")
    assert crm.get_crm().name == "hubspot"
    monkeypatch.setattr(settings, "crm_provider", "hubspot")
    monkeypatch.setattr(settings, "hubspot_private_app_token", "")
    monkeypatch.setattr(crm, "_cached", None)
    with pytest.raises(RuntimeError):
        crm.get_crm()
