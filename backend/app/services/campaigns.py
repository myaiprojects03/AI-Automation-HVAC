"""Seasonal maintenance campaigns to past customers.

Starting a campaign only records it; the periodic job then sends gradually, inside the marketing send-rate
limits, until everyone eligible has had the email. Eligible = a customer with a won or completed job, an
email address, and no opt-out, who hasn't been emailed this campaign yet (one attempt per customer).

Each email carries a booking link, so each recipient gets a fresh lead (source "campaign") that can book
and syncs to the CRM like any other.
"""
import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app import emailtemplates
from app.db import utcnow
from app.models import Activity, Campaign, Contact, Email, Lead
from app.services import marketing

log = logging.getLogger(__name__)


class CampaignError(Exception):
    pass


def campaign_key(season: str, year: int) -> str:
    return f"seasonal_{season}_{year}"


def eligible_leads(db: Session, key: str) -> list[Lead]:
    """One lead per eligible customer: their most recent finished job."""
    handled = set(db.scalars(select(Lead.contact_id).join(Email, Email.lead_id == Lead.id).where(Email.kind == key)))
    leads = db.scalars(
        select(Lead)
        .join(Lead.contact)
        .where(Lead.status.in_(("won", "completed")), Contact.email.is_not(None), Contact.unsubscribed_at.is_(None))
        .options(joinedload(Lead.contact))
        .order_by(Lead.created_at.desc())
    ).unique().all()
    seen: set[int] = set()
    out = []
    for lead in leads:
        if lead.contact_id in handled or lead.contact_id in seen:
            continue
        seen.add(lead.contact_id)
        out.append(lead)
    return out


def start(db: Session, season: str, year: int, by: str) -> Campaign:
    if season not in emailtemplates.SEASONS:
        raise CampaignError("Season must be spring or fall")
    key = campaign_key(season, year)
    if db.scalar(select(Campaign).where(Campaign.key == key)):
        raise CampaignError(f"The {season} {year} campaign has already been started")
    camp = Campaign(key=key, season=season, name=f"{emailtemplates.SEASONS[season][0]} {year}", created_by=by)
    db.add(camp)
    db.commit()
    return camp


def remaining(db: Session, camp: Campaign) -> int:
    return len(eligible_leads(db, camp.key)) if camp.status == "running" else 0


def _send_to(db: Session, source: Lead, camp: Campaign, now: datetime) -> bool:
    contact = source.contact
    lead = Lead(
        contact=contact,
        source="campaign",
        message=f"{camp.name} campaign email.",
        service_type="maintenance",
        urgency="low",
        is_emergency=False,
        in_service_area=True,
        qualified_at=now,
        qualification_source="campaign",
        status="contacted",
    )
    db.add(lead)
    db.flush()
    row = marketing.send(db, lead, camp.key, emailtemplates.seasonal(lead, camp.season), now)
    if row == "sent":
        db.add(Activity(lead_id=lead.id, type="email_sent", body=f"{camp.name} campaign email sent."))
        db.commit()
        return True
    # The send failed: keep the lead as a record (status lost) so this customer isn't retried every minute.
    lead.status = "lost"
    db.add(Activity(lead_id=lead.id, type="note", body=f"{camp.name} campaign email could not be sent ({row})."))
    db.commit()
    return False


def run_campaigns(db: Session, now: datetime | None = None) -> int:
    """Send the next emails of every running campaign. Returns how many went out."""
    now = now or utcnow()
    sent = 0
    for camp in db.scalars(select(Campaign).where(Campaign.status == "running").order_by(Campaign.created_at)).all():
        for source in eligible_leads(db, camp.key):
            reason = marketing.limit_reason(db, source.contact_id, now)
            if reason == "cap":
                return sent  # out of budget: continue on the next run
            if reason == "gap":
                continue
            if _send_to(db, source, camp, now):
                camp.sent_count += 1
                sent += 1
                db.commit()
        if not eligible_leads(db, camp.key):
            camp.status = "done"
            camp.completed_at = now
            db.commit()
    return sent
