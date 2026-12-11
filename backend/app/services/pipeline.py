"""The speed-to-lead pipeline for one new lead:

1. instant reply email with a booking link (first, so it lands within seconds)
2. qualification (service, urgency, availability, service area)
3. rep assignment
4. emergency alert to the on-call person (escalation is handled by `check_escalations`)

Every step is idempotent, so re-running the pipeline on a lead never double-sends.
"""
import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app import emailtemplates
from app.config import settings
from app.db import utcnow
from app.models import Activity, Lead
from app.service_area import in_service_area
from app.services import app_settings, assignment
from app.services.emailing import prior_send, send_lead_email
from app.services.qualification import detect_emergency, qualify

log = logging.getLogger(__name__)


def _log(db: Session, lead: Lead, type_: str, body: str) -> None:
    db.add(Activity(lead_id=lead.id, type=type_, body=body))


def _load(db: Session, lead_id: int) -> Lead | None:
    return db.scalar(select(Lead).where(Lead.id == lead_id).options(joinedload(Lead.contact), joinedload(Lead.assigned_rep)))


def send_instant_reply(db: Session, lead: Lead) -> bool:
    if lead.first_response_at is not None:
        return False
    if not lead.contact.email:
        _log(db, lead, "note", "No email on file: added to the callback list.")
        db.commit()
        return False
    row = prior_send(db, lead.id, "instant_reply")
    if row is None:
        # Cheap keyword check so an urgent message gets the right wording before the LLM runs.
        urgent = detect_emergency(lead.message)
        row = send_lead_email(db, lead, "instant_reply", emailtemplates.instant_reply(lead, urgent, app_settings.reply_template(db)))
    if row.status == "queued":  # an earlier run's send is unconfirmed: don't risk a second copy
        return False
    if row.status != "sent":
        _log(db, lead, "note", f"Instant reply failed to send: {row.error}")
        db.commit()
        return False
    db.refresh(lead, ["status", "first_response_at"])  # others can write while an email is sending
    if lead.first_response_at is not None:
        return False
    lead.first_response_at = row.sent_at
    if lead.status == "new":
        lead.status = "contacted"
    _log(db, lead, "email_sent", "Instant reply sent with booking link.")
    db.commit()
    return True


def run_qualification(db: Session, lead: Lead) -> None:
    if lead.qualified_at is not None:
        return
    q = qualify(lead.message)
    lead.service_type = q.service_type
    lead.urgency = q.urgency
    lead.is_emergency = q.is_emergency
    lead.availability_note = q.availability
    lead.qualification_source = q.source
    lead.in_service_area = in_service_area(lead.contact.city or q.city)
    lead.qualified_at = utcnow()
    if lead.status in ("new", "contacted"):
        lead.status = "qualified"
    area = {True: "in service area", False: "OUTSIDE service area", None: "service area unknown"}[lead.in_service_area]
    _log(db, lead, "note", f"Qualified by {q.source}: {q.service_type.replace('_', ' ')}, {q.urgency} urgency, {area}.")
    db.commit()


def run_assignment(db: Session, lead: Lead) -> None:
    if lead.assigned_rep_id is not None:
        return
    rep = assignment.pick_rep(db, lead)
    if rep is None:
        _log(db, lead, "note", "No rep available to assign.")
    else:
        lead.assigned_rep = rep
        _log(db, lead, "assignment", f"Assigned to {rep.name}.")
    db.commit()


def alert_on_call(db: Session, lead: Lead) -> None:
    if not lead.is_emergency or lead.emergency_alerted_at is not None:
        return
    prior = prior_send(db, lead.id, "emergency_alert")
    if prior is not None:
        # Don't send it twice, but do start the acknowledgement clock so an unanswered one still escalates.
        lead.emergency_alerted_at = prior.sent_at or prior.created_at
        outcome = "was sent" if prior.status == "sent" else "is not confirmed as delivered"
        _log(db, lead, "note", f"Emergency alert to {prior.to_email} {outcome}.")
        db.commit()
        return
    target = assignment.on_call_rep(db) or assignment.manager(db)
    if target is None:
        _log(db, lead, "note", "Emergency but nobody is on call and no manager is set.")
        db.commit()
        return
    row = send_lead_email(db, lead, "emergency_alert", emailtemplates.emergency_alert(lead, target.email))
    if row.status == "sent":
        lead.emergency_alerted_at = row.sent_at
        _log(db, lead, "note", f"Emergency alert emailed to {target.name}.")
    else:
        _log(db, lead, "note", f"Emergency alert to {target.name} FAILED: {row.error}")
    db.commit()


def process_new_lead(db: Session, lead_id: int) -> Lead | None:
    lead = _load(db, lead_id)
    if lead is None:
        return None
    send_instant_reply(db, lead)
    run_qualification(db, lead)
    run_assignment(db, lead)
    alert_on_call(db, lead)
    return lead


def check_escalations(db: Session, now: datetime | None = None) -> list[int]:
    """Alert the manager for emergencies nobody acknowledged within the window."""
    now = now or utcnow()
    cutoff = now - timedelta(minutes=settings.escalation_minutes)
    overdue = db.scalars(
        select(Lead)
        .where(
            Lead.is_emergency.is_(True),
            Lead.emergency_alerted_at.is_not(None),
            Lead.emergency_alerted_at <= cutoff,
            Lead.acknowledged_at.is_(None),
            Lead.escalated_at.is_(None),
        )
        .options(joinedload(Lead.contact))
    ).all()

    escalated: list[int] = []
    boss = assignment.manager(db)
    on_call = assignment.on_call_rep(db)
    for lead in overdue:
        if boss is None:
            continue
        row = prior_send(db, lead.id, "escalation") or send_lead_email(
            db, lead, "escalation", emailtemplates.escalation(lead, boss.email, on_call.name if on_call else None)
        )
        if row.status == "sent":
            lead.escalated_at = now
            _log(db, lead, "note", f"Not acknowledged in {settings.escalation_minutes} min: escalated to {boss.name}.")
            escalated.append(lead.id)
        db.commit()
    return escalated


def acknowledge(db: Session, lead: Lead, by: str) -> bool:
    if lead.acknowledged_at is not None:
        return False
    lead.acknowledged_at = utcnow()
    lead.acknowledged_by = by
    _log(db, lead, "note", f"Emergency acknowledged by {by}.")
    db.commit()
    return True
