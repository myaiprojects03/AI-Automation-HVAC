"""Views for the office: pipeline board, open estimates, callback list, emergencies and the error monitor."""
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app import jobs
from app.config import settings
from app.db import get_db, utcnow
from app.deps import get_current_user
from app.models import Contact, Lead, User
from app.schemas import (
    Board, BoardCard, BoardColumn, CallbackRow, EmergencyRow, ErrorReport, EstimateList, EstimateRow,
    FailedEmail, FailedSync, RetryResult, StuckLead,
)
from app.services import followups, monitor

router = APIRouter(prefix="/api", tags=["board"], dependencies=[Depends(get_current_user)])

CARD_LIMIT = 25
# "done" groups won and completed jobs. Lost leads only get a column when there are some.
STAGES: list[tuple[str, tuple[str, ...]]] = [
    ("new", ("new",)),
    ("contacted", ("contacted",)),
    ("qualified", ("qualified",)),
    ("booked", ("booked",)),
    ("estimate_sent", ("estimate_sent",)),
    ("done", ("won", "completed")),
    ("lost", ("lost",)),
]


def _card(lead: Lead) -> BoardCard:
    return BoardCard(
        id=lead.id,
        customer=lead.contact.full_name,
        city=lead.contact.city,
        service_type=lead.service_type,
        urgency=lead.urgency,
        is_emergency=lead.is_emergency,
        source=lead.source,
        created_at=lead.created_at,
        appointment_at=lead.appointment_at,
        estimate_amount=lead.estimate_amount,
        rep_name=lead.assigned_rep.name if lead.assigned_rep else None,
    )


@router.get("/pipeline", response_model=Board)
def pipeline_board(db: Session = Depends(get_db)):
    """Every stage with its leads, newest first (emergencies on top). Each column shows the latest
    CARD_LIMIT; `total` is the real count."""
    columns = []
    for stage, statuses in STAGES:
        where = Lead.status.in_(statuses)
        total = db.scalar(select(func.count()).select_from(Lead).where(where)) or 0
        if stage == "lost" and total == 0:
            continue
        value = db.scalar(select(func.coalesce(func.sum(Lead.estimate_amount), 0)).where(where)) or Decimal(0)
        leads = db.scalars(
            select(Lead)
            .where(where)
            .options(joinedload(Lead.contact), joinedload(Lead.assigned_rep))
            .order_by(Lead.is_emergency.desc(), Lead.created_at.desc(), Lead.id.desc())
            .limit(CARD_LIMIT)
        ).all()
        columns.append(BoardColumn(stage=stage, total=total, value=Decimal(value), cards=[_card(lead) for lead in leads]))
    return Board(columns=columns, card_limit=CARD_LIMIT)


def _follow_up_status(lead: Lead, sent: int, plan: dict | None) -> tuple[str, str]:
    total = len(settings.estimate_followup_delays_days)
    if lead.customer_replied_at:
        return "Customer replied: follow-ups stopped", "stopped"
    if lead.contact.unsubscribed_at:
        return "Opted out of marketing emails: call them instead", "stopped"
    if not lead.contact.email:
        return "No email on file: call them", "stopped"
    if not settings.followups_enabled:
        return "Automatic follow-ups are switched off", "stopped"
    if plan:
        return f"{plan['label']} due", "ok"
    if sent >= total:
        return f"All {total} follow-ups sent: time to call", "warn"
    return "Automatic follow-ups have ended: time to call", "warn"


@router.get("/estimates", response_model=EstimateList)
def open_estimates(db: Session = Depends(get_db)):
    """Estimates waiting for an answer, oldest first, with what the automation will do next."""
    now = utcnow()
    leads = db.scalars(
        select(Lead)
        .where(Lead.status == "estimate_sent")
        .options(joinedload(Lead.contact), joinedload(Lead.assigned_rep), selectinload(Lead.emails))
    ).all()
    rows = []
    for lead in leads:
        since = lead.estimate_sent_at or lead.created_at
        sent = sum(1 for e in lead.emails if e.kind.startswith("estimate_followup_") and e.status == "sent" and e.created_at >= since)
        plan = followups.next_followup(lead, now)
        text, tone = _follow_up_status(lead, sent, plan)
        rows.append(
            EstimateRow(
                lead_id=lead.id,
                customer=lead.contact.full_name,
                phone=lead.contact.phone,
                email=lead.contact.email,
                service_type=lead.service_type,
                amount=lead.estimate_amount,
                sent_at=since,
                days_open=max(0, (now - since).days),
                rep_name=lead.assigned_rep.name if lead.assigned_rep else None,
                follow_up=text,
                follow_up_tone=tone,
                next_due_at=plan["due_at"] if plan else None,
                follow_ups_sent=sent,
                customer_replied=lead.customer_replied_at is not None,
            )
        )
    rows.sort(key=lambda r: r.sent_at)
    return EstimateList(items=rows, total_value=sum((r.amount or Decimal(0) for r in rows), Decimal(0)))


@router.get("/callbacks", response_model=list[CallbackRow])
def callback_list(db: Session = Depends(get_db)):
    """Inquiries with no email address that nobody has called yet. Emergencies first, then oldest first."""
    leads = db.scalars(
        select(Lead)
        .join(Lead.contact)
        .where(Contact.email.is_(None), Lead.first_response_at.is_(None), Lead.status.not_in(("won", "completed", "lost")))
        .options(joinedload(Lead.contact), joinedload(Lead.assigned_rep))
        .order_by(Lead.is_emergency.desc(), Lead.created_at, Lead.id)
    ).all()
    return [
        CallbackRow(
            lead_id=lead.id,
            customer=lead.contact.full_name,
            phone=lead.contact.phone,
            city=lead.contact.city,
            message=lead.message,
            service_type=lead.service_type,
            urgency=lead.urgency,
            is_emergency=lead.is_emergency,
            created_at=lead.created_at,
            rep_name=lead.assigned_rep.name if lead.assigned_rep else None,
        )
        for lead in leads
    ]


@router.get("/emergencies", response_model=list[EmergencyRow])
def open_emergencies(db: Session = Depends(get_db)):
    """Emergencies that were alerted but not acknowledged yet. Feeds the red banner on every page."""
    leads = db.scalars(
        select(Lead)
        .where(Lead.is_emergency.is_(True), Lead.emergency_alerted_at.is_not(None), Lead.acknowledged_at.is_(None))
        .options(joinedload(Lead.contact))
        .order_by(Lead.created_at)
    ).all()
    return [
        EmergencyRow(
            lead_id=lead.id,
            customer=lead.contact.full_name,
            city=lead.contact.city,
            service_type=lead.service_type,
            created_at=lead.created_at,
            alerted_at=lead.emergency_alerted_at,
            escalated_at=lead.escalated_at,
        )
        for lead in leads
    ]


# ------------------------------------------------------------------ error monitor

@router.get("/errors", response_model=ErrorReport)
def error_report(db: Session = Depends(get_db)):
    emails = [
        FailedEmail(
            id=e.id, lead_id=e.lead_id, customer=e.lead.contact.full_name, kind=e.kind, to_email=e.to_email,
            error=e.error or (monitor.INTERRUPTED if e.status == "queued" else None), created_at=e.created_at,
            auto_retry=monitor.auto_retried(e),
        )
        for e in monitor.open_failed_emails(db)
    ]
    crm = [
        FailedSync(
            lead_id=lead.id, customer=lead.contact.full_name, attempts=lead.crm_sync_attempts, error=lead.crm_sync_error,
            last_attempt_at=lead.crm_last_attempt_at, gave_up=lead.crm_sync_attempts >= settings.crm_max_attempts,
        )
        for lead in monitor.failed_syncs(db)
    ]
    stuck = [StuckLead(lead_id=lead.id, customer=lead.contact.full_name, created_at=lead.created_at, error=lead.pipeline_error) for lead in monitor.stuck_leads(db)]
    return ErrorReport(total=len(emails) + len(crm) + len(stuck), emails=emails, crm=crm, stuck=stuck)


@router.post("/errors/emails/{email_id}/retry", response_model=RetryResult)
def retry_failed_email(email_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        message = monitor.retry_email(db, email_id, user.full_name)
    except monitor.MonitorError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RetryResult(resolved=message == "Sent.", message=message)


@router.post("/errors/leads/{lead_id}/process", response_model=RetryResult)
def retry_stuck_lead(lead_id: int, db: Session = Depends(get_db)):
    lead = db.get(Lead, lead_id)
    if lead is None or lead.pipeline_error is None or lead.qualified_at is not None:
        raise HTTPException(409, "This lead has already been processed")
    try:
        jobs.enqueue("process_lead", lead_id)
    except Exception as exc:  # noqa: BLE001 - the job already stored the error; tell the user plainly
        raise HTTPException(500, f"The pipeline failed again: {exc}") from exc
    db.expire_all()
    return RetryResult(resolved=True, message="Pipeline ran for this lead.")
