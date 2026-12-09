from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import Appointment, Email, Lead
from app.services import booking
from app.services.calendar import CalendarEvent, GoogleCalendar, NoCalendar, get_calendar

UTC = timezone.utc


class FakeCalendar:
    name = "fake"

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def create_event(self, summary, description, start, end, location):
        if self.fail:
            raise ConnectionError("calendar down")
        self.calls.append(("create", summary))
        return CalendarEvent(id=f"evt{len(self.calls)}", url="https://calendar.example/evt")

    def update_event(self, event_id, summary, description, start, end, location):
        self.calls.append(("update", event_id))
        return CalendarEvent(id=event_id, url="https://calendar.example/evt")

    def delete_event(self, event_id):
        self.calls.append(("delete", event_id))


@pytest.fixture
def cal(monkeypatch):
    fake = FakeCalendar()
    monkeypatch.setattr(booking, "get_calendar", lambda: fake)
    return fake


def public(client, lead):
    return f"/api/public/booking/{lead['booking_url'].rsplit('/', 1)[1]}"


def slots(client, lead):
    return client.get(public(client, lead) + "/slots").json()["days"]


def kinds(lead_detail):
    return [e["kind"] for e in lead_detail["emails"]]


# ------------------------------------------------------------------ slot generation

def test_candidate_slots_respect_hours_days_and_notice():
    now = datetime(2027, 6, 7, 15, 0, tzinfo=UTC)  # a Monday, 09:00 in Denver
    found = booking.candidate_slots(now)
    tz = ZoneInfo(settings.timezone)
    assert found and all(s.start >= now + timedelta(hours=settings.booking_min_notice_hours) for s in found)
    assert all(settings.business_open_hour <= s.start.astimezone(tz).hour < settings.business_close_hour for s in found)
    assert all(s.start.astimezone(tz).weekday() in settings.business_days for s in found)  # no Sundays
    assert not any(s.start.astimezone(tz).weekday() == 6 for s in found)
    # First slot is 11:00 local: 09:00 now + 2h notice.
    assert found[0].start.astimezone(tz).hour == 11


def test_public_slots_endpoint(client, make_lead):
    lead = make_lead()
    days = slots(client, lead)
    assert days and all(d["slots"] for d in days)


# ------------------------------------------------------------------ book / reschedule / cancel

def test_book_creates_appointment_calendar_event_and_confirmation(client, auth_headers, make_lead, cal):
    lead = make_lead()
    start = slots(client, lead)[0]["slots"][0]
    r = client.post(public(client, lead) + "/book", json={"starts_at": start})
    assert r.status_code == 200 and r.json()["appointment"]["starts_at"].startswith(start[:16])

    detail = client.get(f"/api/leads/{lead['id']}", headers=auth_headers).json()
    assert detail["status"] == "booked" and detail["appointment_at"]
    assert [a["status"] for a in detail["appointments"]] == ["scheduled"]
    assert detail["appointments"][0]["calendar_provider"] == "fake"
    assert cal.calls[0][0] == "create"
    confirmation = next(e for e in detail["emails"] if e["kind"] == "booking_confirmation")
    assert confirmation["status"] == "sent" and "When:" in confirmation["body_text"]
    assert any(tz in confirmation["body_text"] for tz in ("MST", "MDT"))


def test_slots_have_capacity_and_a_full_slot_is_refused(client, make_lead, cal):
    leads = [make_lead() for _ in range(settings.booking_capacity + 1)]
    start = slots(client, leads[0])[-1]["slots"][-1]  # the last slot of the window: unlikely to be used elsewhere
    for lead in leads[: settings.booking_capacity]:
        assert client.post(public(client, lead) + "/book", json={"starts_at": start}).status_code == 200

    refused = client.post(public(client, leads[-1]) + "/book", json={"starts_at": start})
    assert refused.status_code == 409
    assert start not in [s for d in slots(client, leads[-1]) for s in d["slots"]]


def test_reschedule_moves_the_same_appointment(client, auth_headers, make_lead, cal):
    lead = make_lead()
    days = slots(client, lead)
    first, second = days[0]["slots"][0], days[-1]["slots"][0]
    client.post(public(client, lead) + "/book", json={"starts_at": first})
    client.post(public(client, lead) + "/book", json={"starts_at": second})

    detail = client.get(f"/api/leads/{lead['id']}", headers=auth_headers).json()
    assert len(detail["appointments"]) == 1  # moved, not duplicated
    assert detail["appointments"][0]["starts_at"].startswith(second[:16])
    assert [c[0] for c in cal.calls] == ["create", "update"]
    assert "booking_rescheduled" in kinds(detail)


def test_cancel_frees_the_slot_and_reverts_the_lead(client, auth_headers, make_lead, cal):
    lead = make_lead()
    client.post(public(client, lead) + "/book", json={"starts_at": slots(client, lead)[0]["slots"][0]})
    r = client.post(public(client, lead) + "/cancel")
    assert r.status_code == 200 and r.json()["appointment"] is None

    detail = client.get(f"/api/leads/{lead['id']}", headers=auth_headers).json()
    assert detail["status"] == "qualified" and detail["appointment_at"] is None
    assert detail["appointments"][0]["status"] == "cancelled"
    assert ("delete", "evt1") in cal.calls and "booking_cancelled" in kinds(detail)
    assert client.post(public(client, lead) + "/cancel").status_code == 409  # nothing left to cancel


def test_later_stages_are_not_moved_back_to_booked(client, make_lead, cal):
    lead = make_lead()
    with SessionLocal() as db:
        db.get(Lead, lead["id"]).status = "estimate_sent"
        db.commit()
    client.post(public(client, lead) + "/book", json={"starts_at": slots(client, lead)[0]["slots"][0]})
    with SessionLocal() as db:
        assert db.get(Lead, lead["id"]).status == "estimate_sent"


def test_invalid_times_and_tokens_are_rejected(client, make_lead, cal):
    lead = make_lead()
    base = public(client, lead)
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    three_am = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0) + timedelta(days=2)  # 03:00 Denver
    for bad in (past, three_am.isoformat()):
        assert client.post(base + "/book", json={"starts_at": bad}).status_code == 409
    for path in ("", "/slots"):
        assert client.get("/api/public/booking/not-a-real-token" + path).status_code == 404
    assert client.post("/api/public/booking/not-a-real-token/book", json={"starts_at": past}).status_code == 404


def test_calendar_outage_does_not_block_a_booking(client, auth_headers, make_lead, monkeypatch):
    monkeypatch.setattr(booking, "get_calendar", lambda: FakeCalendar(fail=True))
    lead = make_lead()
    r = client.post(public(client, lead) + "/book", json={"starts_at": slots(client, lead)[0]["slots"][0]})
    assert r.status_code == 200
    detail = client.get(f"/api/leads/{lead['id']}", headers=auth_headers).json()
    assert detail["appointments"][0]["calendar_provider"] is None
    assert any("Calendar sync failed" in a["body"] for a in detail["activities"])
    assert "booking_confirmation" in kinds(detail)


# ------------------------------------------------------------------ reminders

FAR_NOW = datetime(2027, 6, 7, 15, 0, tzinfo=UTC)  # far from any other test's appointments


def booked_appointment(make_lead, cal, booked_at, slot_index=0):
    lead = make_lead()
    with SessionLocal() as db:
        obj = db.get(Lead, lead["id"])
        start = booking.available_slots(db, booked_at)[slot_index].start
        appt, _ = booking.book(db, obj, start, calendar=cal, now=booked_at)
        return lead["id"], appt.id, appt.starts_at


def test_reminders_are_sent_once_each_at_the_right_time(client, make_lead, cal):
    lead_id, appt_id, start = booked_appointment(make_lead, cal, FAR_NOW - timedelta(days=3), slot_index=40)
    with SessionLocal() as db:
        assert booking.send_due_reminders(db, now=start - timedelta(hours=30)) == 0  # too early
        assert booking.send_due_reminders(db, now=start - timedelta(hours=23)) == 1
        assert booking.send_due_reminders(db, now=start - timedelta(hours=22)) == 0  # already sent
        assert booking.send_due_reminders(db, now=start - timedelta(hours=1)) == 1
        assert booking.send_due_reminders(db, now=start - timedelta(minutes=30)) == 0
        got = [e.kind for e in db.scalars(select(Email).where(Email.lead_id == lead_id))]
    assert got.count("reminder_24h") == 1 and got.count("reminder_2h") == 1


def test_no_stale_24h_reminder_for_a_last_minute_booking(client, make_lead, cal):
    now = FAR_NOW
    with SessionLocal() as db:
        first_slot = booking.available_slots(db, now)[0].start  # about 2 hours away
    lead_id, _, start = booked_appointment(make_lead, cal, now, slot_index=1)
    with SessionLocal() as db:
        # Booked ~3h before the visit: the 24h reminder never applies, the 2h one still does.
        assert booking.send_due_reminders(db, now=start - timedelta(hours=2, minutes=30)) == 0
        assert booking.send_due_reminders(db, now=start - timedelta(hours=1, minutes=30)) == 1
        kinds_sent = [e.kind for e in db.scalars(select(Email).where(Email.lead_id == lead_id))]
    assert "reminder_24h" not in kinds_sent and first_slot < start


def test_cancelled_appointments_get_no_reminders(client, make_lead, cal):
    lead_id, _, start = booked_appointment(make_lead, cal, FAR_NOW - timedelta(days=3), slot_index=41)
    with SessionLocal() as db:
        booking.cancel(db, db.get(Lead, lead_id), calendar=cal)
        assert booking.send_due_reminders(db, now=start - timedelta(hours=23)) == 0


# ------------------------------------------------------------------ calendar providers

class FakeResponse:
    def __init__(self, status=200, data=None):
        self.status_code, self._data = status, data or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, delete_status=204):
        self.requests, self.delete_status = [], delete_status

    def post(self, url, json=None, timeout=None):
        self.requests.append(("POST", url, json))
        return FakeResponse(200, {"id": "g123", "htmlLink": "https://calendar.google.com/event?eid=g123"})

    def patch(self, url, json=None, timeout=None):
        self.requests.append(("PATCH", url, json))
        return FakeResponse(200, {"id": "g123", "htmlLink": "https://calendar.google.com/event?eid=g123"})

    def delete(self, url, timeout=None):
        self.requests.append(("DELETE", url, None))
        return FakeResponse(self.delete_status)


def test_google_calendar_adapter_builds_correct_requests():
    session = FakeSession()
    gcal = GoogleCalendar(session=session, calendar_id="abc@group.calendar.google.com")
    start = datetime(2027, 6, 8, 15, 0, tzinfo=UTC)
    event = gcal.create_event("AC repair: Jane Doe", "details", start, start + timedelta(hours=1), "1 Main St")
    assert (event.id, event.url) == ("g123", "https://calendar.google.com/event?eid=g123")

    method, url, body = session.requests[0]
    assert method == "POST" and url.endswith("/calendars/abc%40group.calendar.google.com/events")
    assert body["start"] == {"dateTime": start.isoformat(), "timeZone": settings.timezone}
    assert body["location"] == "1 Main St"

    gcal.update_event("g123", "s", "d", start, start + timedelta(hours=1), None)
    gcal.delete_event("g123")
    assert [r[0] for r in session.requests] == ["POST", "PATCH", "DELETE"]
    assert "location" not in session.requests[1][2]


def test_google_delete_tolerates_missing_events_but_not_server_errors():
    GoogleCalendar(session=FakeSession(delete_status=404), calendar_id="x").delete_event("gone")
    with pytest.raises(RuntimeError):
        GoogleCalendar(session=FakeSession(delete_status=500), calendar_id="x").delete_event("boom")


def test_calendar_provider_selection(monkeypatch):
    monkeypatch.setattr(settings, "calendar_provider", "auto")
    monkeypatch.setattr(settings, "google_service_account_file", "secrets/does-not-exist.json")
    monkeypatch.setattr(settings, "google_calendar_id", "x")
    assert isinstance(get_calendar(), NoCalendar)  # unconfigured: quietly no-op
    monkeypatch.setattr(settings, "calendar_provider", "google")
    with pytest.raises(RuntimeError):
        get_calendar()  # explicitly asked for Google but it isn't configured: fail loudly


# ------------------------------------------------------------------ seed data

def test_seeded_appointments_are_consistent(client):
    with SessionLocal() as db:
        now = datetime.now(UTC)
        rows = db.scalars(select(Appointment)).all()
        booked_leads = db.scalars(select(Lead).where(Lead.status == "booked")).all()
        assert rows and booked_leads
        for lead in booked_leads:
            appt = next(a for a in lead.appointments if a.status == "scheduled")
            assert appt.starts_at > now and lead.appointment_at == appt.starts_at
        assert all(a.status == "completed" for a in rows if a.starts_at <= now and a.calendar_provider is None and a.lead.status != "booked")
