from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import emailtemplates, jobs
from app.db import get_db, utcnow
from app.deps import get_current_user
from app.models import Campaign, User
from app.schemas import CampaignOut, CampaignPreview, FollowupRun, SeasonIn
from app.services import campaigns, ratelimit

router = APIRouter(prefix="/api", tags=["campaigns"], dependencies=[Depends(get_current_user)])


def _out(db: Session, camp: Campaign) -> CampaignOut:
    out = CampaignOut.model_validate(camp)
    out.remaining = campaigns.remaining(db, camp)
    return out


@router.get("/campaigns", response_model=list[CampaignOut])
def list_campaigns(db: Session = Depends(get_db)):
    rows = db.scalars(select(Campaign).order_by(Campaign.created_at.desc())).all()
    return [_out(db, c) for c in rows]


@router.get("/campaigns/preview", response_model=CampaignPreview)
def preview(season: str, db: Session = Depends(get_db)):
    """How many customers a seasonal campaign would reach, before starting it."""
    if season not in emailtemplates.SEASONS:
        raise HTTPException(422, "Season must be spring or fall")
    year = utcnow().year
    key = campaigns.campaign_key(season, year)
    return CampaignPreview(
        season=season,
        name=f"{emailtemplates.SEASONS[season][0]} {year}",
        eligible=len(campaigns.eligible_leads(db, key)),
        already_started=db.scalar(select(Campaign.id).where(Campaign.key == key)) is not None,
    )


@router.post("/campaigns", response_model=CampaignOut, status_code=201, dependencies=ratelimit.BULK)
def start_campaign(body: SeasonIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Start a seasonal campaign. Emails go out gradually (the send-rate limits apply), not all at once."""
    try:
        camp = campaigns.start(db, body.season, body.year or utcnow().year, user.full_name)
    except campaigns.CampaignError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _out(db, camp)


@router.post("/followups/run", response_model=FollowupRun, dependencies=ratelimit.BULK)
def run_followups_now():
    """Run one pass of the automatic follow-ups right now (they also run on their own every minute)."""
    return FollowupRun(**jobs.run_followups())
