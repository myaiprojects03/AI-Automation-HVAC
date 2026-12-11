from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from app import jobs
from app.config import settings
from app.db import get_db
from app.deps import get_current_user
from app.schemas import CrmQueued, CrmStatus
from app.services import crm_sync, ratelimit
from app.services.crm import get_crm

router = APIRouter(prefix="/api/crm", tags=["crm"], dependencies=[Depends(get_current_user)])


@router.get("/status", response_model=CrmStatus)
def crm_status(db: Session = Depends(get_db)):
    provider = get_crm().name
    return CrmStatus(provider=provider, connected=provider != "none", **crm_sync.status_counts(db))


@router.post("/sync", response_model=CrmQueued, dependencies=ratelimit.BULK)
def sync_everything_pending(background: BackgroundTasks, db: Session = Depends(get_db)):
    """Backfill: queue every lead that is not in the CRM yet, plus failed ones. Runs in the background."""
    if get_crm().name == "none":
        raise HTTPException(409, "No CRM is connected. Set HUBSPOT_PRIVATE_APP_TOKEN in backend/.env.")
    # Hosted requests have a time limit; the scheduler picks up whatever is left.
    ids = crm_sync.pending_lead_ids(db, limit=50 if settings.vercel else 1000, ignore_wait=True)
    for lead_id in ids:
        background.add_task(jobs.enqueue, "sync_lead", lead_id)
    return CrmQueued(queued=len(ids))
