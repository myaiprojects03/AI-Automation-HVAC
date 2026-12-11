"""Public booking page API. No login: access is by the lead's unguessable booking token."""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app import jobs
from app.config import settings
from app.db import get_db
from app.models import Lead
from app.schemas import BookIn, BookingAppointment, BookingInfo, SlotDay, SlotsOut, UnsubscribeInfo
from app.services import booking, ratelimit, unsubscribe

router = APIRouter(prefix="/api/public/booking/{token}", tags=["public booking"])


def _lead(db: Session, token: str) -> Lead:
    lead = db.scalar(
        select(Lead)
        .where(Lead.booking_token == token)
        .options(joinedload(Lead.contact), selectinload(Lead.appointments))
    )
    if lead is None:
        raise HTTPException(404, "This booking link is not valid")
    return lead


def _info(lead: Lead) -> BookingInfo:
    appt = booking.current_appointment(lead)
    return BookingInfo(
        first_name=lead.contact.first_name,
        company_name=settings.company_name,
        timezone=settings.timezone,
        slot_minutes=settings.booking_slot_minutes,
        appointment=BookingAppointment.model_validate(appt) if appt else None,
    )


@router.get("", response_model=BookingInfo)
def booking_info(token: str, db: Session = Depends(get_db)):
    return _info(_lead(db, token))


@router.get("/slots", response_model=SlotsOut)
def open_slots(token: str, db: Session = Depends(get_db)):
    lead = _lead(db, token)
    appt = booking.current_appointment(lead)
    slots = booking.available_slots(db, exclude_appointment_id=appt.id if appt else None)
    days = [SlotDay(date=d["date"], slots=d["slots"]) for d in booking.slots_by_day(slots)]
    return SlotsOut(timezone=settings.timezone, days=days)


@router.post("/book", response_model=BookingInfo, dependencies=ratelimit.PUBLIC)
def book_slot(token: str, body: BookIn, background: BackgroundTasks, db: Session = Depends(get_db)):
    """Books the slot, or moves the existing appointment if the lead already has one."""
    lead = _lead(db, token)
    try:
        appt, rescheduled = booking.book(db, lead, body.starts_at)
    except booking.SlotUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    background.add_task(jobs.enqueue, "send_booking_email", appt.id, "booking_rescheduled" if rescheduled else "booking_confirmation")
    background.add_task(jobs.enqueue, "sync_lead", lead.id)
    return _info(_lead(db, token))


@router.post("/cancel", response_model=BookingInfo, dependencies=ratelimit.PUBLIC)
def cancel_booking(token: str, background: BackgroundTasks, db: Session = Depends(get_db)):
    lead = _lead(db, token)
    appt = booking.cancel(db, lead)
    if appt is None:
        raise HTTPException(409, "There is no appointment to cancel")
    background.add_task(jobs.enqueue, "send_booking_email", appt.id, "booking_cancelled")
    background.add_task(jobs.enqueue, "sync_lead", lead.id)
    return _info(_lead(db, token))


# ---- unsubscribe (no login: the token in the email link identifies the contact)
unsub = APIRouter(prefix="/api/public/unsubscribe/{token}", tags=["public unsubscribe"])


def _contact(db: Session, token: str):
    contact = unsubscribe.contact_from_token(db, token)
    if contact is None:
        raise HTTPException(404, "This unsubscribe link is not valid")
    return contact


def _unsub_info(contact) -> UnsubscribeInfo:
    return UnsubscribeInfo(first_name=contact.first_name, company_name=settings.company_name, unsubscribed=contact.unsubscribed_at is not None)


@unsub.get("", response_model=UnsubscribeInfo)
def unsubscribe_info(token: str, db: Session = Depends(get_db)):
    return _unsub_info(_contact(db, token))


@unsub.post("", response_model=UnsubscribeInfo, dependencies=ratelimit.PUBLIC)
def unsubscribe_now(token: str, db: Session = Depends(get_db)):
    """Also the target of the List-Unsubscribe one-click header, so a mail app can opt the customer out directly."""
    contact = _contact(db, token)
    unsubscribe.unsubscribe(db, contact)
    return _unsub_info(contact)


@unsub.post("/resubscribe", response_model=UnsubscribeInfo, dependencies=ratelimit.PUBLIC)
def resubscribe_now(token: str, db: Session = Depends(get_db)):
    contact = _contact(db, token)
    unsubscribe.resubscribe(db, contact)
    return _unsub_info(contact)
