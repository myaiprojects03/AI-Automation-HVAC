"""Sending rules shared by every marketing email (nurture, estimate follow-ups, seasonal campaign,
review requests): opt-outs and send-rate limits. Service emails (confirmations, reminders,
emergency alerts) do not go through here and are never limited."""
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import utcnow
from app.models import Email, Lead
from app.services.emailing import Outgoing, send_lead_email

MARKETING_PREFIXES = ("nurture_", "estimate_followup_", "seasonal_", "review_request")


def is_marketing(kind: str) -> bool:
    return kind.startswith(MARKETING_PREFIXES)


def _marketing_sent():
    return (Email.status == "sent", or_(*[Email.kind.startswith(p) for p in MARKETING_PREFIXES]))


def limit_reason(db: Session, contact_id: int, now: datetime | None = None) -> str | None:
    """None when a marketing email may go out now. "cap" = the hourly or daily limit is used up
    (stop for this run); "gap" = this customer already got one recently (skip them for now)."""
    now = now or utcnow()
    for hours, cap in ((1, settings.marketing_max_per_hour), (24, settings.marketing_max_per_day)):
        n = db.scalar(select(func.count()).select_from(Email).where(*_marketing_sent(), Email.sent_at >= now - timedelta(hours=hours)))
        if (n or 0) >= cap:
            return "cap"
    recent = db.scalar(
        select(func.count())
        .select_from(Email)
        .join(Lead, Lead.id == Email.lead_id)
        .where(*_marketing_sent(), Lead.contact_id == contact_id, Email.sent_at >= now - timedelta(hours=settings.marketing_min_gap_hours))
    )
    return "gap" if recent else None


def send(db: Session, lead: Lead, kind: str, msg: Outgoing, now: datetime | None = None) -> str:
    """Returns "sent", "failed", "no_email", "unsubscribed", "cap" or "gap"."""
    contact = lead.contact
    if not contact.email:
        return "no_email"
    if contact.unsubscribed_at is not None:
        return "unsubscribed"
    reason = limit_reason(db, contact.id, now)
    if reason:
        return reason
    return "sent" if send_lead_email(db, lead, kind, msg).status == "sent" else "failed"
