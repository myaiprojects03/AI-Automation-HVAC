"""Error monitor: what failed and still needs attention, and how to retry it.

Three kinds of problem:
- an email that could not be sent, or whose send was interrupted (and has not been sent since)
- a lead that did not reach the CRM
- a new lead the pipeline never processed (the job failed or was lost)
"""
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.db import utcnow
from app.models import Activity, Email, Lead
from app.services import booking, marketing, pipeline, unsubscribe
from app.services.emailing import Outgoing, send_lead_email

LOOKBACK = timedelta(days=30)
AUTO_RETRIED = ("escalation", "reminder_24h", "reminder_2h")  # the timer retries these every run
STUCK_AFTER = timedelta(minutes=10)  # far longer than a send with all its retries can take
INTERRUPTED = "The send was interrupted, so it may or may not have arrived. Retrying could send it twice."


class MonitorError(Exception):
    """The retry does not apply. Message is shown to the user."""


def _upcoming(lead: Lead, now: datetime):
    return next((a for a in lead.appointments if a.status == "scheduled" and a.starts_at > now), None)


def is_resolved(lead: Lead, email: Email, now: datetime) -> bool:
    """True when the failure no longer needs anyone: the same email went out later, or what it was
    for has been taken care of another way."""
    if any(e.kind == email.kind and e.status == "sent" for e in lead.emails):
        return True
    kind = email.kind
    if kind == "instant_reply":
        return lead.first_response_at is not None
    if kind == "emergency_alert":
        return lead.emergency_alerted_at is not None
    if kind == "escalation":
        return lead.escalated_at is not None or lead.acknowledged_at is not None
    if kind in ("reminder_24h", "reminder_2h"):
        appt = _upcoming(lead, now)
        return appt is None or getattr(appt, f"{kind}_sent_at") is not None
    if marketing.is_marketing(kind) and lead.contact.unsubscribed_at is not None:
        return True  # they opted out: sending it would now be wrong
    return False


def is_interrupted(email: Email, now: datetime) -> bool:
    return email.status == "queued" and email.created_at < now - STUCK_AFTER


def _failed_with_leads(db: Session, now: datetime) -> list[Email]:
    return db.scalars(
        select(Email)
        .where(
            or_(Email.status == "failed", and_(Email.status == "queued", Email.created_at < now - STUCK_AFTER)),
            Email.created_at >= now - LOOKBACK,
        )
        .options(joinedload(Email.lead).joinedload(Lead.contact), joinedload(Email.lead).selectinload(Lead.emails), joinedload(Email.lead).selectinload(Lead.appointments))
        .order_by(Email.created_at.desc())
        .limit(300)
    ).unique().all()


def open_failed_emails(db: Session, now: datetime | None = None) -> list[Email]:
    """Newest failed or interrupted row per (lead, kind) that is not resolved."""
    now = now or utcnow()
    seen: set[tuple[int, str]] = set()
    out: list[Email] = []
    for email in _failed_with_leads(db, now):
        key = (email.lead_id, email.kind)
        if key in seen:
            continue
        seen.add(key)
        if not is_resolved(email.lead, email, now):
            out.append(email)
    return out


def auto_retried(email: Email) -> bool:
    if email.status == "queued":
        return False  # only a person may resend one that might have arrived
    if email.kind in AUTO_RETRIED:
        return True
    if marketing.is_marketing(email.kind):
        return sum(1 for e in email.lead.emails if e.kind == email.kind and e.status == "failed") < 3
    return False


def stuck_leads(db: Session) -> list[Lead]:
    """Leads whose pipeline job crashed and that nobody has run through since."""
    return db.scalars(
        select(Lead)
        .where(Lead.pipeline_error.is_not(None))  # cleared by the next successful run
        .options(joinedload(Lead.contact))
        .order_by(Lead.created_at)
    ).all()


def failed_syncs(db: Session) -> list[Lead]:
    return db.scalars(
        select(Lead).where(Lead.crm_sync_status == "failed").options(joinedload(Lead.contact)).order_by(Lead.crm_last_attempt_at.desc())
    ).all()


# ------------------------------------------------------------------ retry

def _resend_stored(db: Session, lead: Lead, email: Email) -> None:
    headers = {}
    if marketing.is_marketing(email.kind):
        headers = {
            "List-Unsubscribe": f"<{unsubscribe.one_click_url(lead.contact)}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
    msg = Outgoing(to=email.to_email, subject=email.subject, text=email.body_text, html=email.body_html, headers=headers)
    send_lead_email(db, lead, email.kind, msg)


def retry_email(db: Session, email_id: int, by: str, now: datetime | None = None) -> str:
    """Try the failed email again. Returns a message for the user; raises MonitorError if it can't be retried."""
    now = now or utcnow()
    email = db.scalar(
        select(Email)
        .where(Email.id == email_id)
        .options(joinedload(Email.lead).joinedload(Lead.contact), joinedload(Email.lead).selectinload(Lead.emails), joinedload(Email.lead).selectinload(Lead.appointments))
    )
    if email is None or not (email.status == "failed" or is_interrupted(email, now)):
        raise MonitorError("That email is not in the failed list")
    lead = email.lead
    if is_resolved(lead, email, now):
        raise MonitorError("This one has already been taken care of")
    if not lead.contact.email:
        raise MonitorError("The customer has no email address on file")

    if email.status == "queued":  # a person chose to resend: record it as failed so the send is allowed
        email.status, email.error = "failed", INTERRUPTED
        db.commit()

    kind = email.kind
    if kind == "instant_reply":
        pipeline.send_instant_reply(db, lead)
    elif kind == "emergency_alert":
        pipeline.alert_on_call(db, lead)
    elif kind == "escalation":
        pipeline.check_escalations(db, now)
    elif kind in ("reminder_24h", "reminder_2h"):
        booking.send_due_reminders(db, now)
    else:
        _resend_stored(db, lead, email)

    db.expire_all()
    lead = db.get(Lead, lead.id)
    sent_now = db.scalar(select(Email.id).where(Email.lead_id == lead.id, Email.kind == kind, Email.status == "sent", Email.created_at >= now - timedelta(minutes=1)))
    outcome = "sent" if sent_now else "failed again"
    db.add(Activity(lead_id=lead.id, type="note", body=f"Failed '{kind.replace('_', ' ')}' email retried by {by}: {outcome}."))
    db.commit()
    return "Sent." if sent_now else "It failed again. Check the error and the mail settings."
