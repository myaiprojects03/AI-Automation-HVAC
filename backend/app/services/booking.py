"""Slots, booking, rescheduling, cancelling and reminders."""
import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import emailtemplates
from app.config import settings
from app.db import utcnow
from app.models import Activity, Appointment, Lead
from app.services import app_settings
from app.services.calendar import CalendarProvider, get_calendar
from app.services.emailing import prior_send, send_lead_email

log = logging.getLogger(__name__)

# Statuses a booking may move forward from. Later stages (estimate sent, won...) are never moved back.
BOOKABLE_STATUSES = ("new", "contacted", "qualified", "booked")


class SlotUnavailable(Exception):
    """The requested time is not an open slot (taken, in the past, or outside business hours)."""


def local_tz() -> ZoneInfo:
    return ZoneInfo(settings.timezone)


def _log(db: Session, lead: Lead, body: str) -> None:
    db.add(Activity(lead_id=lead.id, type="appointment", body=body))


# ------------------------------------------------------------------ slots

@dataclass(frozen=True)
class Slot:
    start: datetime  # UTC
    end: datetime  # UTC


def candidate_slots(now: datetime | None = None, hours: app_settings.BusinessHours | None = None) -> list[Slot]:
    """Every slot inside business hours for the booking window, ignoring what's already booked."""
    now = now or utcnow()
    hours = hours or app_settings.business_hours()
    tz = local_tz()
    earliest = now + timedelta(hours=settings.booking_min_notice_hours)
    today = now.astimezone(tz).date()
    length = timedelta(minutes=settings.booking_slot_minutes)

    slots: list[Slot] = []
    for offset in range(settings.booking_days_ahead + 1):
        day = today + timedelta(days=offset)
        if day.weekday() not in hours.days:
            continue
        cursor = datetime.combine(day, time(hours.open_hour), tzinfo=tz)
        close = datetime.combine(day, time(hours.close_hour), tzinfo=tz)
        while cursor + length <= close:
            start = cursor.astimezone(ZoneInfo("UTC"))
            if start >= earliest:
                slots.append(Slot(start, start + length))
            cursor += length
    return slots


def available_slots(db: Session, now: datetime | None = None, exclude_appointment_id: int | None = None) -> list[Slot]:
    slots = candidate_slots(now, app_settings.business_hours(db))
    if not slots:
        return []
    booked = db.scalars(
        select(Appointment).where(
            Appointment.status == "scheduled",
            Appointment.starts_at < slots[-1].end,
            Appointment.ends_at > slots[0].start,
        )
    ).all()
    booked = [a for a in booked if a.id != exclude_appointment_id]
    return [
        s for s in slots
        if sum(1 for a in booked if a.starts_at < s.end and a.ends_at > s.start) < settings.booking_capacity
    ]


def slots_by_day(slots: list[Slot]) -> list[dict]:
    tz = local_tz()
    days: dict[str, list[str]] = {}
    for s in slots:
        days.setdefault(s.start.astimezone(tz).date().isoformat(), []).append(s.start.isoformat())
    return [{"date": d, "slots": starts} for d, starts in days.items()]


# ------------------------------------------------------------------ booking

def current_appointment(lead: Lead) -> Appointment | None:
    return next((a for a in lead.appointments if a.status == "scheduled"), None)


def _event_fields(lead: Lead) -> tuple[str, str, str | None]:
    c = lead.contact
    service = (lead.service_type or "HVAC").replace("_", " ").title()
    summary = f"{service}: {c.full_name}"
    description = "\n".join(
        [
            f"Customer: {c.full_name}",
            f"Phone: {c.phone or 'none'}",
            f"Email: {c.email or 'none'}",
            f"Inquiry: {lead.message}",
            f"Lead: {emailtemplates.lead_url(lead)}",
        ]
    )
    location = ", ".join(p for p in [c.address, c.city, c.state, c.zip_code] if p) or None
    return summary, description, location


def _lock_bookings(db: Session) -> None:
    """Serialise bookings so two people can't both take the last slot (Postgres; SQLite is single-writer)."""
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(7001)"))


def book(
    db: Session, lead: Lead, starts_at: datetime, calendar: CalendarProvider | None = None, now: datetime | None = None
) -> tuple[Appointment, bool]:
    """Book, or move the lead's existing appointment. Returns (appointment, was_reschedule)."""
    calendar = calendar or get_calendar()
    now = now or utcnow()
    _lock_bookings(db)

    existing = current_appointment(lead)
    open_slots = {s.start for s in available_slots(db, now, exclude_appointment_id=existing.id if existing else None)}
    start = starts_at.astimezone(ZoneInfo("UTC"))
    if start not in open_slots:
        db.rollback()
        raise SlotUnavailable("That time is no longer available. Please pick another.")
    end = start + timedelta(minutes=settings.booking_slot_minutes)
    summary, description, location = _event_fields(lead)

    if existing:
        appt, rescheduled = existing, True
        appt.starts_at, appt.ends_at = start, end
        appt.reminder_24h_sent_at = appt.reminder_2h_sent_at = None
        appt.created_at = now  # reminders are judged against when the *current* time was booked
    else:
        appt, rescheduled = Appointment(lead=lead, starts_at=start, ends_at=end, status="scheduled", created_at=now), False
        db.add(appt)

    try:
        if appt.calendar_event_id and appt.calendar_provider == calendar.name:
            event = calendar.update_event(appt.calendar_event_id, summary, description, start, end, location)
        else:
            event = calendar.create_event(summary, description, start, end, location)
        appt.calendar_provider, appt.calendar_event_id, appt.calendar_event_url = calendar.name, event.id, event.url
    except Exception as exc:  # noqa: BLE001 - the booking must survive a calendar outage
        log.exception("Calendar sync failed for lead %s", lead.id)
        _log(db, lead, f"Calendar sync failed (appointment still saved): {str(exc)[:200]}")

    lead.appointment_at = start
    if lead.status in BOOKABLE_STATUSES:
        lead.status = "booked"
    local = start.astimezone(local_tz())
    _log(db, lead, f"Appointment {'rescheduled to' if rescheduled else 'booked for'} {local:%a %b %d, %I:%M %p}.")
    db.commit()
    return appt, rescheduled


def cancel(db: Session, lead: Lead, calendar: CalendarProvider | None = None, now: datetime | None = None) -> Appointment | None:
    appt = current_appointment(lead)
    if appt is None:
        return None
    calendar = calendar or get_calendar()
    appt.status = "cancelled"
    appt.cancelled_at = now or utcnow()
    if appt.calendar_event_id and appt.calendar_provider == calendar.name:
        try:
            calendar.delete_event(appt.calendar_event_id)
        except Exception as exc:  # noqa: BLE001
            log.exception("Calendar delete failed for lead %s", lead.id)
            _log(db, lead, f"Calendar event could not be removed: {str(exc)[:200]}")
    lead.appointment_at = None
    if lead.status == "booked":
        lead.status = "qualified"
    _log(db, lead, "Appointment cancelled by the customer.")
    db.commit()
    return appt


# ------------------------------------------------------------------ emails

def send_booking_email(db: Session, appointment_id: int, kind: str) -> None:
    """kind: booking_confirmation | booking_rescheduled | booking_cancelled"""
    appt = db.get(Appointment, appointment_id)
    if appt is None or not appt.lead.contact.email:
        return
    build = {
        "booking_confirmation": lambda: emailtemplates.booking_confirmation(appt.lead, appt, rescheduled=False),
        "booking_rescheduled": lambda: emailtemplates.booking_confirmation(appt.lead, appt, rescheduled=True),
        "booking_cancelled": lambda: emailtemplates.booking_cancelled(appt.lead, appt),
    }[kind]
    # A retried job must not repeat it. A later reschedule or cancellation moves this mark, so it gets its own email.
    since = appt.cancelled_at if kind == "booking_cancelled" else appt.created_at
    if prior_send(db, appt.lead_id, kind, since=since) is None:
        send_lead_email(db, appt.lead, kind, build())


def send_due_reminders(db: Session, now: datetime | None = None) -> int:
    """Send the 24h and 2h reminders that are due. Each is sent once, and a reminder is skipped
    if the appointment was booked after its time had already passed."""
    now = now or utcnow()
    upcoming = db.scalars(
        select(Appointment).where(
            Appointment.status == "scheduled",
            Appointment.starts_at > now,
            Appointment.starts_at <= now + timedelta(hours=24),
        )
    ).all()
    sent = 0
    for appt in upcoming:
        until = appt.starts_at - now
        kind = None
        if until <= timedelta(hours=2):
            if appt.reminder_2h_sent_at is None and appt.created_at <= appt.starts_at - timedelta(hours=2):
                kind, hours = "reminder_2h", 2
        elif appt.reminder_24h_sent_at is None and appt.created_at <= appt.starts_at - timedelta(hours=24):
            kind, hours = "reminder_24h", 24
        if kind is None or not appt.lead.contact.email:
            continue
        booked_at = appt.created_at
        prior = prior_send(db, appt.lead_id, kind, since=booked_at)
        row = prior or send_lead_email(db, appt.lead, kind, emailtemplates.reminder(appt.lead, appt, hours))
        if row.status == "sent":
            db.refresh(appt)  # the customer may have rescheduled while it was sending
            if appt.created_at != booked_at:
                continue
            setattr(appt, f"{kind}_sent_at", row.sent_at)
            _log(db, appt.lead, f"{hours}-hour reminder emailed.")
            db.commit()
            sent += prior is None
    return sent
