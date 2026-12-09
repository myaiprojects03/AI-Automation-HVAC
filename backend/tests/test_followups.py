from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select, update

from app.config import settings
from app.db import SessionLocal, utcnow
from app.models import Activity, Campaign, Contact, Email, Lead
from app.services import campaigns, crm, emailing, followups, marketing
from app.services.crm import MockCrm  # noqa: F401  (used through the mock_crm fixture)


@pytest.fixture(scope="module", autouse=True)
def quiet_seed(client):
    """Seeded demo leads are aged on purpose and would be picked up by the follow-up job. Mark them as
    answered so these tests only see the leads they create."""
    with SessionLocal() as db:
        db.execute(update(Lead).values(customer_replied_at=utcnow()))
        db.commit()


@pytest.fixture(autouse=True)
def followups_on(monkeypatch):
    monkeypatch.setattr(settings, "followups_enabled", True)
    monkeypatch.setattr(settings, "marketing_max_per_hour", 1000)
    monkeypatch.setattr(settings, "marketing_max_per_day", 1000)
    monkeypatch.setattr(settings, "marketing_min_gap_hours", 0)


@pytest.fixture
def mock_crm(monkeypatch):
    monkeypatch.setattr(settings, "crm_provider", "mock")
    monkeypatch.setattr(crm, "_cached", None)
    return crm.get_crm()


def run():
    with SessionLocal() as db:
        return followups.run_followups(db)


def run_campaigns():
    """Just the campaign step (the full run would first spend the budget on other leads' follow-ups)."""
    with SessionLocal() as db:
        return campaigns.run_campaigns(db)


def age(lead_id, hours=0, **fields):
    """Move a lead's clock back so a follow-up becomes due (the job always uses the real now)."""
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        if hours:
            lead.created_at = utcnow() - timedelta(hours=hours)
        for k, v in fields.items():
            setattr(lead, k, v)
        db.commit()


def kinds(lead_id, status="sent"):
    with SessionLocal() as db:
        return sorted(db.scalars(select(Email.kind).where(Email.lead_id == lead_id, Email.status == status)))


def marketing_sent(hours=1):
    """Marketing emails sent in the last `hours`, the same window the caps count over."""
    with SessionLocal() as db:
        return db.scalar(
            select(func.count()).select_from(Email).where(*marketing._marketing_sent(), Email.sent_at >= utcnow() - timedelta(hours=hours))
        )


def token(lead):
    return lead["booking_url"].rsplit("/", 1)[1]


# ---------- nurture ----------

def test_silent_lead_gets_three_nudges_on_schedule(make_lead):
    lead = make_lead()
    assert run()["nurture"] == 0 and "nurture_1" not in kinds(lead["id"])  # not due yet
    age(lead["id"], 25)
    run()
    assert [k for k in kinds(lead["id"]) if k.startswith("nurture")] == ["nurture_1"]
    run()  # nothing twice
    assert [k for k in kinds(lead["id"]) if k.startswith("nurture")] == ["nurture_1"]
    age(lead["id"], 73)
    run()
    age(lead["id"], 169)
    run()
    assert [k for k in kinds(lead["id"]) if k.startswith("nurture")] == ["nurture_1", "nurture_2", "nurture_3"]
    age(lead["id"], 400)
    run()
    assert len([k for k in kinds(lead["id"]) if k.startswith("nurture")]) == 3  # sequence is over
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Activity).where(Activity.lead_id == lead["id"], Activity.body.like("Follow-up % emailed%"))) == 3


def test_nurture_wording_changes_and_links_to_booking_and_unsubscribe(make_lead):
    lead = make_lead()
    age(lead["id"], 25)
    run()
    with SessionLocal() as db:
        mail = db.scalar(select(Email).where(Email.lead_id == lead["id"], Email.kind == "nurture_1"))
        assert lead["booking_url"] in mail.body_text and "/unsubscribe/" in mail.body_text
        assert "/unsubscribe/" in mail.body_html and mail.to_email == lead["contact"]["email"]


def test_a_missed_step_ends_the_sequence_instead_of_sending_stale_emails(make_lead):
    lead = make_lead()
    age(lead["id"], 200)  # downtime, or old data: the first nudge is days late
    run()
    assert not [k for k in kinds(lead["id"]) if k.startswith("nurture")]


def test_nurture_stops_when_the_customer_replies(client, auth_headers, make_lead):
    lead = make_lead()
    age(lead["id"], 25)
    r = client.post(f"/api/leads/{lead['id']}/replied", headers=auth_headers)
    assert r.status_code == 200 and r.json()["customer_replied_at"] and r.json()["next_followup"] is None
    run()
    assert not [k for k in kinds(lead["id"]) if k.startswith("nurture")]


def test_nurture_stops_when_the_customer_books(client, make_lead):
    lead = make_lead()
    age(lead["id"], 25)
    when = client.get(f"/api/public/booking/{token(lead)}/slots").json()["days"][0]["slots"][0]
    assert client.post(f"/api/public/booking/{token(lead)}/book", json={"starts_at": when}).status_code == 200
    run()
    assert not [k for k in kinds(lead["id"]) if k.startswith("nurture")]
    assert client.post(f"/api/public/booking/{token(lead)}/cancel").status_code == 200  # back to "qualified"
    age(lead["id"], 25)
    run()
    assert not [k for k in kinds(lead["id"]) if k.startswith("nurture")]  # booked once: engaged, not silent


def test_nurture_skips_emergencies_campaign_leads_and_no_email(make_lead):
    emergency = make_lead(message="There is a gas smell and the furnace is making a banging noise. Emergency!")
    age(emergency["id"], 25)
    no_email = make_lead(email=None)
    age(no_email["id"], 25)
    run()
    for lead in (emergency, no_email):
        assert not [k for k in kinds(lead["id"]) if k.startswith("nurture")]


# ---------- unsubscribe ----------

def test_unsubscribe_flow_and_links(client, make_lead):
    lead = make_lead()
    age(lead["id"], 25)
    with SessionLocal() as db:
        from app.services import unsubscribe

        tok = unsubscribe.token_for(db.get(Contact, lead["contact"]["id"]))
    info = client.get(f"/api/public/unsubscribe/{tok}").json()
    assert info["unsubscribed"] is False and info["first_name"] == lead["contact"]["first_name"]
    assert client.post(f"/api/public/unsubscribe/{tok}").json()["unsubscribed"] is True
    client.post(f"/api/public/unsubscribe/{tok}")  # a second click changes nothing and doesn't spam the timeline
    run()
    assert not [k for k in kinds(lead["id"]) if k.startswith("nurture")]
    with SessionLocal() as db:
        notes = db.scalars(select(Activity.body).where(Activity.body.like("Customer unsubscribed%"), Activity.lead_id == lead["id"])).all()
        assert len(notes) == 1
    assert client.post(f"/api/public/unsubscribe/{tok}/resubscribe").json()["unsubscribed"] is False
    run()
    assert "nurture_1" in kinds(lead["id"])


def test_unsubscribe_rejects_bad_and_forged_tokens(client, make_lead):
    lead = make_lead()
    cid = lead["contact"]["id"]
    for bad in ("nonsense", f"{cid}.deadbeef", f"{cid}.", "x.y", "999999.abc"):
        assert client.get(f"/api/public/unsubscribe/{bad}").status_code == 404
        assert client.post(f"/api/public/unsubscribe/{bad}").status_code == 404


def test_unsubscribed_customer_still_gets_service_emails(client, make_lead):
    lead = make_lead()
    with SessionLocal() as db:
        db.get(Contact, lead["contact"]["id"]).unsubscribed_at = utcnow()
        db.commit()
    when = client.get(f"/api/public/booking/{token(lead)}/slots").json()["days"][0]["slots"][0]
    assert client.post(f"/api/public/booking/{token(lead)}/book", json={"starts_at": when}).status_code == 200
    assert "booking_confirmation" in kinds(lead["id"])


def test_marketing_emails_carry_list_unsubscribe_headers(monkeypatch, make_lead):
    lead = make_lead()
    age(lead["id"], 25)
    sent = []
    monkeypatch.setattr(emailing.SmtpProvider, "_send_once", lambda self, mime: sent.append(mime))
    monkeypatch.setattr(settings, "email_provider", "smtp")
    run()
    mine = [m for m in sent if m["To"] == lead["contact"]["email"]]
    assert mine and "/api/public/unsubscribe/" in mine[0]["List-Unsubscribe"]
    assert mine[0]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


# ---------- estimates and jobs ----------

def test_estimate_and_completion_buttons_update_the_lead_and_the_crm(client, auth_headers, mock_crm, make_lead):
    lead = make_lead()
    r = client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": 4200}, headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "estimate_sent" and float(body["estimate_amount"]) == 4200 and body["estimate_sent_at"]
    assert any(a["type"] == "estimate" and "$4,200" in a["body"] for a in body["activities"])
    deal = mock_crm.deals[body["crm_deal_id"]]
    assert deal["status"] == "estimate_sent" and deal["amount"] == 4200.0

    r = client.post(f"/api/leads/{lead['id']}/complete", headers=auth_headers)
    assert r.status_code == 200 and r.json()["status"] == "completed" and r.json()["completed_at"]
    assert mock_crm.deals[body["crm_deal_id"]]["status"] == "completed"
    assert any("Estimate for $4,200" in n["body"] for n in mock_crm.notes)


def test_completing_a_booked_lead_closes_its_appointment(client, auth_headers, make_lead):
    lead = make_lead()
    when = client.get(f"/api/public/booking/{token(lead)}/slots").json()["days"][0]["slots"][0]
    client.post(f"/api/public/booking/{token(lead)}/book", json={"starts_at": when})
    r = client.post(f"/api/leads/{lead['id']}/complete", headers=auth_headers)
    assert r.status_code == 200 and r.json()["appointments"][0]["status"] == "completed"


def test_job_actions_reject_the_wrong_state_and_bad_amounts(client, auth_headers, make_lead):
    lead = make_lead()  # qualified, nothing booked yet
    assert client.post(f"/api/leads/{lead['id']}/complete", headers=auth_headers).status_code == 409
    for bad in (0, -5):
        assert client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": bad}, headers=auth_headers).status_code == 422
    with SessionLocal() as db:
        db.get(Lead, lead["id"]).status = "lost"
        db.commit()
    assert client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": 100}, headers=auth_headers).status_code == 409
    assert client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": 100}).status_code == 401  # login required


def test_open_estimate_followups(client, auth_headers, make_lead):
    lead = make_lead()
    client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": 3000}, headers=auth_headers)

    def sent_days(days):
        with SessionLocal() as db:
            db.get(Lead, lead["id"]).estimate_sent_at = utcnow() - timedelta(days=days)
            db.commit()

    run()
    assert not [k for k in kinds(lead["id"]) if k.startswith("estimate")]
    sent_days(4)
    run()
    sent_days(8)
    run()
    sent_days(15)
    run()
    assert [k for k in kinds(lead["id"]) if k.startswith("estimate")] == ["estimate_followup_1", "estimate_followup_2", "estimate_followup_3"]
    with SessionLocal() as db:
        mail = db.scalar(select(Email).where(Email.lead_id == lead["id"], Email.kind == "estimate_followup_1"))
        assert "$3,000" in mail.body_text


def test_estimate_followups_stop_on_reply_completion_and_loss(client, auth_headers, make_lead):
    leads = []
    for _ in range(3):
        lead = make_lead()
        client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": 2500}, headers=auth_headers)
        with SessionLocal() as db:
            db.get(Lead, lead["id"]).estimate_sent_at = utcnow() - timedelta(days=4)
            db.commit()
        leads.append(lead)
    client.post(f"/api/leads/{leads[0]['id']}/replied", headers=auth_headers)
    client.post(f"/api/leads/{leads[1]['id']}/complete", headers=auth_headers)
    with SessionLocal() as db:
        db.get(Lead, leads[2]["id"]).status = "lost"
        db.commit()
    run()
    for lead in leads:
        assert not [k for k in kinds(lead["id"]) if k.startswith("estimate")]


def test_a_new_estimate_restarts_the_follow_up_clock(client, auth_headers, make_lead):
    lead = make_lead()
    client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": 3000}, headers=auth_headers)
    with SessionLocal() as db:
        db.get(Lead, lead["id"]).estimate_sent_at = utcnow() - timedelta(days=4)
        db.commit()
    run()
    assert "estimate_followup_1" in kinds(lead["id"])
    with SessionLocal() as db:  # the old follow-up happened long ago, then a revised estimate went out 4 days ago
        for e in db.scalars(select(Email).where(Email.lead_id == lead["id"], Email.kind == "estimate_followup_1")):
            e.sent_at = e.created_at = utcnow() - timedelta(days=20)
        db.get(Lead, lead["id"]).estimate_sent_at = utcnow() - timedelta(days=4)
        db.commit()
    run()
    assert kinds(lead["id"]).count("estimate_followup_1") == 2


# ---------- review request ----------

def test_review_request_goes_out_once_a_day_after_completion(client, auth_headers, make_lead):
    lead = make_lead()
    client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": 1800}, headers=auth_headers)
    client.post(f"/api/leads/{lead['id']}/complete", headers=auth_headers)
    run()
    assert "review_request" not in kinds(lead["id"])  # too soon
    age(lead["id"], completed_at=utcnow() - timedelta(hours=25))
    run()
    run()
    assert kinds(lead["id"]).count("review_request") == 1
    with SessionLocal() as db:
        mail = db.scalar(select(Email).where(Email.lead_id == lead["id"], Email.kind == "review_request"))
        assert settings.google_review_url in mail.body_text and "/unsubscribe/" in mail.body_text


def test_no_review_request_for_an_unsubscribed_customer(client, auth_headers, make_lead):
    lead = make_lead()
    client.post(f"/api/leads/{lead['id']}/estimate", json={"amount": 1800}, headers=auth_headers)
    client.post(f"/api/leads/{lead['id']}/complete", headers=auth_headers)
    with SessionLocal() as db:
        db.get(Contact, lead["contact"]["id"]).unsubscribed_at = utcnow()
        db.get(Lead, lead["id"]).completed_at = utcnow() - timedelta(hours=25)
        db.commit()
    run()
    assert "review_request" not in kinds(lead["id"])


# ---------- send-rate limits and failures ----------

def test_hourly_cap_stops_the_run_and_the_rest_wait(monkeypatch, make_lead):
    a, b = make_lead(), make_lead()
    for lead in (a, b):
        age(lead["id"], 25)
    before = marketing_sent()
    monkeypatch.setattr(settings, "marketing_max_per_hour", before + 1)
    run()
    assert marketing_sent() == before + 1
    run()
    assert marketing_sent() == before + 1  # still capped
    monkeypatch.setattr(settings, "marketing_max_per_hour", 1000)
    run()
    assert "nurture_1" in kinds(a["id"]) and "nurture_1" in kinds(b["id"])  # nobody lost, just delayed


def test_daily_cap(monkeypatch, make_lead):
    lead = make_lead()
    age(lead["id"], 25)
    monkeypatch.setattr(settings, "marketing_max_per_day", marketing_sent(24))
    run()
    assert "nurture_1" not in kinds(lead["id"])


def test_one_marketing_email_per_customer_per_window(monkeypatch, make_lead):
    first = make_lead()
    second = make_lead(email=first["contact"]["email"], phone=None)  # same customer, second inquiry
    for lead in (first, second):
        age(lead["id"], 25)
    monkeypatch.setattr(settings, "marketing_min_gap_hours", 20)
    run()
    got = [bool(kinds(x["id"])) and "nurture_1" in kinds(x["id"]) for x in (first, second)]
    assert sum(got) == 1


def test_failed_sends_are_retried_later_and_eventually_given_up(monkeypatch, make_lead):
    lead = make_lead()
    age(lead["id"], 25)

    class Down:
        name = "down"

        def send(self, msg):
            raise ConnectionError("mail server down")

    monkeypatch.setattr(emailing, "get_provider", lambda: Down())
    run()
    run()  # not retried straight away
    assert kinds(lead["id"], "failed") == ["nurture_1"]
    for attempt in range(4):
        with SessionLocal() as db:
            for e in db.scalars(select(Email).where(Email.lead_id == lead["id"], Email.status == "failed")):
                e.created_at = utcnow() - timedelta(hours=2)
            db.commit()
        run()
    assert kinds(lead["id"], "failed").count("nurture_1") == 3  # gave up after three failures
    monkeypatch.undo()


def test_followups_can_be_switched_off(monkeypatch, make_lead):
    lead = make_lead()
    age(lead["id"], 25)
    monkeypatch.setattr(settings, "followups_enabled", False)
    run()
    assert "nurture_1" not in kinds(lead["id"])


def test_lead_page_shows_the_next_automatic_email(client, auth_headers, make_lead):
    lead = make_lead()
    nxt = client.get(f"/api/leads/{lead['id']}", headers=auth_headers).json()["next_followup"]
    assert nxt["label"].startswith("Follow-up 1 of 3") and nxt["due_at"]


# ---------- seasonal campaign ----------

@pytest.fixture
def clean_campaigns():
    yield
    with SessionLocal() as db:
        ids = db.scalars(select(Lead.id).where(Lead.source == "campaign")).all()
        db.execute(delete(Email).where(Email.lead_id.in_(ids)))
        db.execute(delete(Activity).where(Activity.lead_id.in_(ids)))
        db.execute(delete(Lead).where(Lead.id.in_(ids)))
        db.execute(delete(Campaign))
        db.commit()


def test_seasonal_campaign_reaches_past_customers_gradually(client, auth_headers, monkeypatch, clean_campaigns):
    pre = client.get("/api/campaigns/preview?season=fall", headers=auth_headers).json()
    assert pre["eligible"] > 0 and pre["already_started"] is False
    with SessionLocal() as db:
        optouts = db.scalars(select(Contact.id).where(Contact.unsubscribed_at.is_not(None))).all()
    assert optouts  # the seed has opted-out customers
    assert client.post("/api/campaigns", json={"season": "winter"}, headers=auth_headers).status_code == 422

    camp = client.post("/api/campaigns", json={"season": "fall"}, headers=auth_headers)
    assert camp.status_code == 201 and camp.json()["remaining"] == pre["eligible"]
    assert client.post("/api/campaigns", json={"season": "fall"}, headers=auth_headers).status_code == 409
    key = camp.json()["key"]

    # budget for two emails: two go out, the rest wait for the next run
    monkeypatch.setattr(settings, "marketing_max_per_hour", marketing_sent() + 2)
    assert run_campaigns() == 2
    assert run_campaigns() == 0
    mid = client.get("/api/campaigns", headers=auth_headers).json()[0]
    assert mid["sent_count"] == 2 and mid["status"] == "running" and mid["remaining"] == pre["eligible"] - 2

    monkeypatch.setattr(settings, "marketing_max_per_hour", 1000)
    run_campaigns()
    done = client.get("/api/campaigns", headers=auth_headers).json()[0]
    assert done["sent_count"] == pre["eligible"] and done["status"] == "done" and done["remaining"] == 0

    with SessionLocal() as db:
        mails = db.scalars(select(Email).where(Email.kind == key)).all()
        assert len(mails) == pre["eligible"]
        assert len({m.to_email for m in mails}) == len(mails)  # once per customer
        recipients = {db.get(Lead, m.lead_id).contact_id for m in mails}
        assert not recipients & set(optouts)  # opted-out customers were skipped
        new_leads = [db.get(Lead, m.lead_id) for m in mails]
        assert all(lead.source == "campaign" and lead.status == "contacted" for lead in new_leads)
        assert all(lead.booking_url in m.body_text and "/unsubscribe/" in m.body_text for lead, m in zip(new_leads, mails))
    # nothing more happens on later runs
    assert run_campaigns() == 0


def test_campaign_leads_are_not_nurtured(client, auth_headers, clean_campaigns):
    client.post("/api/campaigns", json={"season": "spring"}, headers=auth_headers)
    run()
    with SessionLocal() as db:
        ids = db.scalars(select(Lead.id).where(Lead.source == "campaign")).all()
        for lead_id in ids:
            db.get(Lead, lead_id).created_at = utcnow() - timedelta(hours=25)
        db.commit()
    run()
    with SessionLocal() as db:
        assert not db.scalars(select(Email).where(Email.kind.like("nurture_%"), Email.lead_id.in_(ids))).all()


def test_manual_run_endpoint(client, auth_headers):
    r = client.post("/api/followups/run", headers=auth_headers)
    assert r.status_code == 200 and set(r.json()) == {"nurture", "estimate_followup", "review_request", "campaign"}
    assert client.post("/api/followups/run").status_code == 401
