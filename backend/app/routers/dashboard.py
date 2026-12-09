from collections import Counter
from datetime import timedelta
from decimal import Decimal
from statistics import median

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db, utcnow
from app.deps import get_current_user
from app.models import Lead
from app.schemas import Summary, WeeklyPoint

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"], dependencies=[Depends(get_current_user)])

BOOKED_OR_BEYOND = {"booked", "estimate_sent", "won", "completed"}


@router.get("/summary", response_model=Summary)
def summary(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db)):
    now = utcnow()
    since = now - timedelta(days=days)

    # Row counts are small (hundreds), so aggregating in Python keeps this
    # portable across SQLite and Postgres and easy to read.
    leads = db.scalars(
        select(Lead).where(Lead.created_at >= since).options(joinedload(Lead.contact))
    ).all()

    total = len(leads)
    won_or_done = sum(1 for lead in leads if lead.status in ("won", "completed"))
    open_estimates = [lead for lead in leads if lead.status == "estimate_sent"]
    response_times = [
        (lead.first_response_at - lead.created_at).total_seconds()
        for lead in leads
        if lead.first_response_at and lead.contact.email
    ]

    # Weekly series for the last 8 weeks, Monday-based.
    this_monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    week_starts = [this_monday - timedelta(weeks=i) for i in range(7, -1, -1)]
    since_weeks = week_starts[0]
    recent = db.scalars(select(Lead).where(Lead.created_at >= since_weeks)).all()
    leads_per_week: Counter = Counter()
    booked_per_week: Counter = Counter()
    for lead in recent:
        idx = int((lead.created_at - since_weeks).total_seconds() // (7 * 86400))
        leads_per_week[idx] += 1
        if lead.status in BOOKED_OR_BEYOND:
            booked_per_week[idx] += 1
    weekly = [
        WeeklyPoint(week_start=start.date().isoformat(), leads=leads_per_week[i], booked=booked_per_week[i])
        for i, start in enumerate(week_starts)
    ]

    return Summary(
        period_days=days,
        total_leads=total,
        new_leads=sum(1 for lead in leads if lead.status == "new"),
        emergency_leads=sum(1 for lead in leads if lead.is_emergency),
        unacknowledged_emergencies=db.scalar(
            select(func.count())
            .select_from(Lead)
            .where(
                Lead.is_emergency.is_(True),
                Lead.emergency_alerted_at.is_not(None),
                Lead.acknowledged_at.is_(None),
            )
        )
        or 0,
        booked_appointments=sum(1 for lead in leads if lead.status in BOOKED_OR_BEYOND),
        conversion_rate=round(won_or_done / total, 4) if total else 0.0,
        open_estimates=len(open_estimates),
        open_estimates_value=sum((lead.estimate_amount or Decimal(0) for lead in open_estimates), Decimal(0)),
        median_first_response_seconds=round(median(response_times), 1) if response_times else None,
        callback_list=sum(1 for lead in leads if not lead.contact.email and lead.first_response_at is None),
        by_source=dict(Counter(lead.source for lead in leads)),
        by_status=dict(Counter(lead.status for lead in leads)),
        weekly=weekly,
    )
