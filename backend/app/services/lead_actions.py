"""Staff actions on a lead's job status. There is no field-service system behind this demo, so the
dashboard buttons stand in for it: each action updates the lead, writes a timeline entry, and the CRM
sync (Phase 4) carries the new stage and estimate amount to HubSpot."""
from decimal import Decimal

from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Activity, Lead


class ActionError(Exception):
    """The action doesn't make sense for the lead's current status. Message is shown to the user."""


def mark_estimate_sent(db: Session, lead: Lead, amount: Decimal, by: str) -> Lead:
    if amount <= 0:
        raise ActionError("The estimate amount must be more than zero")
    if lead.status in ("new", "won", "completed", "lost"):
        label = "has not been processed yet" if lead.status == "new" else f"is already {lead.status}"
        raise ActionError(f"An estimate can't be sent: this lead {label}")
    lead.estimate_amount = amount
    lead.estimate_sent_at = utcnow()
    lead.status = "estimate_sent"
    db.add(Activity(lead_id=lead.id, type="estimate", body=f"Estimate for ${amount:,.0f} sent (marked by {by})."))
    db.commit()
    return lead


def mark_completed(db: Session, lead: Lead, by: str) -> Lead:
    if lead.status not in ("booked", "estimate_sent", "won"):
        raise ActionError("Only a booked lead, or one with an estimate, can be marked as completed")
    now = utcnow()
    lead.completed_at = now
    lead.status = "completed"
    for appt in lead.appointments:
        if appt.status == "scheduled":
            appt.status = "completed"
    db.add(Activity(lead_id=lead.id, type="job", body=f"Job completed (marked by {by})."))
    db.commit()
    return lead


def mark_replied(db: Session, lead: Lead, by: str) -> Lead:
    """There is no inbound mailbox in this project, so staff log when a customer has answered.
    That stops the automatic nurture and estimate follow-up emails."""
    if lead.customer_replied_at is None:
        lead.customer_replied_at = utcnow()
        db.add(Activity(lead_id=lead.id, type="note", body=f"Customer replied (logged by {by}). Automatic follow-ups stopped."))
        db.commit()
    return lead


def mark_called(db: Session, lead: Lead, by: str) -> Lead:
    """Staff phoned the customer. For a lead with no email this is the first response, so it leaves the callback list."""
    if lead.status in ("won", "completed", "lost"):
        raise ActionError(f"This lead is already {lead.status}")
    if lead.first_response_at is None:
        lead.first_response_at = utcnow()
    if lead.status == "new":
        lead.status = "contacted"
    db.add(Activity(lead_id=lead.id, type="call", body=f"Called the customer (logged by {by})."))
    db.commit()
    return lead
