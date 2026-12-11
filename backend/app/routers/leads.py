from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app import demo_leads, jobs
from app.db import get_db
from app.deps import get_current_user
from app.models import Contact, Lead, Rep, User
from app.schemas import DemoLeadIn, EstimateIn, IntakeResult, LeadDetail, LeadIntake, LeadPage, ProcessResult, RepOut
from app.services import crm_sync, followups, lead_actions, pipeline, ratelimit
from app.services.crm import get_crm
from app.services.contacts import LeadInput, create_lead

router = APIRouter(prefix="/api", tags=["leads"], dependencies=[Depends(get_current_user)])


def _detail(db: Session, lead_id: int) -> Lead:
    lead = db.scalar(
        select(Lead)
        .where(Lead.id == lead_id)
        .options(
            joinedload(Lead.contact),
            joinedload(Lead.assigned_rep),
            selectinload(Lead.activities),
            selectinload(Lead.emails),
            selectinload(Lead.appointments),
        )
    )
    if lead is None:
        raise HTTPException(404, "Lead not found")
    lead.next_followup = followups.next_followup(lead)
    return lead


def _intake(db: Session, data: LeadInput) -> IntakeResult:
    lead, existing = create_lead(db, data)
    jobs.start_pipeline(lead.id)
    db.expire_all()  # the job may have changed the row from another session
    return IntakeResult(lead=_detail(db, lead.id), contact_was_existing=existing)


@router.get("/leads", response_model=LeadPage)
def list_leads(
    db: Session = Depends(get_db),
    q: str | None = Query(None, description="Search name, email or phone"),
    status: str | None = None,
    urgency: str | None = None,
    source: str | None = None,
    emergency: bool | None = None,
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    stmt = select(Lead).join(Lead.contact)
    if q:
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Contact.first_name + " " + Contact.last_name).like(like),
                func.lower(Contact.email).like(like),
                Contact.phone.like(f"%{q.strip()}%"),
            )
        )
    if status:
        stmt = stmt.where(Lead.status == status)
    if urgency:
        stmt = stmt.where(Lead.urgency == urgency)
    if source:
        stmt = stmt.where(Lead.source == source)
    if emergency is not None:
        stmt = stmt.where(Lead.is_emergency == emergency)

    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    items = db.scalars(
        stmt.options(joinedload(Lead.contact), joinedload(Lead.assigned_rep))
        .order_by(Lead.created_at.desc(), Lead.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return LeadPage(items=items, total=total or 0, limit=limit, offset=offset)


@router.post("/leads", response_model=IntakeResult, status_code=201, dependencies=ratelimit.INTAKE)
def create_new_lead(body: LeadIntake, db: Session = Depends(get_db)):
    """Intake for a new inquiry. Same-email/phone contacts are reused, then the pipeline runs."""
    return _intake(db, LeadInput(**body.model_dump(mode="json")))


@router.post("/leads/process-new", response_model=ProcessResult, dependencies=ratelimit.BULK)
def process_unqualified(db: Session = Depends(get_db)):
    """Run the pipeline on every lead that hasn't been qualified yet."""
    ids = db.scalars(
        select(Lead.id).where(Lead.status == "new", Lead.qualified_at.is_(None)).order_by(Lead.created_at)
    ).all()
    return ProcessResult(processed=sum(jobs.start_pipeline(lead_id) for lead_id in ids))


@router.post("/leads/demo", response_model=IntakeResult, status_code=201, dependencies=ratelimit.INTAKE)
def simulate_lead(body: DemoLeadIn, db: Session = Depends(get_db)):
    """Drops a random fictional inquiry into the system: the demo trigger."""
    data = demo_leads.returning_customer_lead(db) if body.returning_customer else None
    data = data or demo_leads.random_lead(db, emergency=body.emergency, no_email=body.no_email)
    return _intake(db, data)


@router.get("/leads/{lead_id}", response_model=LeadDetail)
def get_lead(lead_id: int, db: Session = Depends(get_db)):
    return _detail(db, lead_id)


@router.post("/leads/{lead_id}/acknowledge", response_model=LeadDetail)
def acknowledge_emergency(
    lead_id: int, background: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    lead = _detail(db, lead_id)
    if not lead.is_emergency:
        raise HTTPException(400, "This lead is not an emergency")
    pipeline.acknowledge(db, lead, user.full_name)
    background.add_task(jobs.enqueue, "sync_lead", lead_id)
    return _detail(db, lead_id)


def _action(db: Session, background: BackgroundTasks, lead_id: int, fn, *args) -> Lead:
    lead = _detail(db, lead_id)
    try:
        fn(db, lead, *args)
    except lead_actions.ActionError as exc:
        raise HTTPException(409, str(exc)) from exc
    background.add_task(jobs.enqueue, "sync_lead", lead_id)
    db.expire_all()
    return _detail(db, lead_id)


@router.post("/leads/{lead_id}/estimate", response_model=LeadDetail)
def estimate_sent(
    lead_id: int, body: EstimateIn, background: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """Dashboard button "Estimate sent": records the amount and moves the deal to the estimate stage in the CRM."""
    return _action(db, background, lead_id, lead_actions.mark_estimate_sent, body.amount, user.full_name)


@router.post("/leads/{lead_id}/complete", response_model=LeadDetail)
def job_completed(lead_id: int, background: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Dashboard button "Job completed": closes the deal as won in the CRM and starts the review-request timer."""
    return _action(db, background, lead_id, lead_actions.mark_completed, user.full_name)


@router.post("/leads/{lead_id}/replied", response_model=LeadDetail)
def customer_replied(lead_id: int, background: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Staff log that the customer answered, which stops the automatic nurture and estimate follow-ups."""
    return _action(db, background, lead_id, lead_actions.mark_replied, user.full_name)


@router.post("/leads/{lead_id}/called", response_model=LeadDetail)
def customer_called(lead_id: int, background: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Staff log a phone call to the customer. Takes the lead off the callback list."""
    return _action(db, background, lead_id, lead_actions.mark_called, user.full_name)


@router.post("/leads/{lead_id}/crm-sync", response_model=LeadDetail)
def sync_to_crm(lead_id: int, db: Session = Depends(get_db)):
    """Push this lead to the CRM right now (also the manual retry after a failed sync)."""
    if get_crm().name == "none":
        raise HTTPException(409, "No CRM is connected. Set HUBSPOT_PRIVATE_APP_TOKEN in backend/.env.")
    lead = _detail(db, lead_id)
    crm_sync.sync_lead(db, lead.id)
    db.expire_all()
    return _detail(db, lead_id)


@router.get("/reps", response_model=list[RepOut])
def list_reps(db: Session = Depends(get_db)):
    return db.scalars(select(Rep).order_by(Rep.name)).all()
