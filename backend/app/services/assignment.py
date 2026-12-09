"""Who gets the lead."""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Lead, Rep

OPEN_STATUSES = ("new", "contacted", "qualified", "booked", "estimate_sent")


def on_call_rep(db: Session) -> Rep | None:
    return db.scalars(select(Rep).where(Rep.is_on_call.is_(True)).order_by(Rep.id)).first()


def manager(db: Session) -> Rep | None:
    return db.scalars(select(Rep).where(Rep.role == "manager").order_by(Rep.id)).first()


def pick_rep(db: Session, lead: Lead) -> Rep | None:
    """Emergencies go to the on-call tech, out-of-area leads to the manager,
    everything else to the sales rep with the fewest open leads."""
    if lead.is_emergency:
        return on_call_rep(db) or manager(db)
    if lead.in_service_area is False:
        return manager(db)

    open_counts = (
        select(Lead.assigned_rep_id, func.count().label("n"))
        .where(Lead.status.in_(OPEN_STATUSES), Lead.assigned_rep_id.is_not(None))
        .group_by(Lead.assigned_rep_id)
        .subquery()
    )
    return db.scalars(
        select(Rep)
        .outerjoin(open_counts, open_counts.c.assigned_rep_id == Rep.id)
        .where(Rep.role == "sales")
        .order_by(func.coalesce(open_counts.c.n, 0), Rep.id)
    ).first()
