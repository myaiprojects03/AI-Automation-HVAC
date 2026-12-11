"""Automatic follow-up emails, run by the periodic job.

- nurture:            a silent lead (replied, booked or opted out stops it): nudges at 1, 3 and 7 days
- estimate_followup:  an open estimate: nudges at 3, 7 and 14 days after it was sent
- review_request:     one Google review request a day after the job is completed

Rules that apply to all of them:
- each step is sent once; the email's `kind` (e.g. nurture_2) is the record, including an unconfirmed ("queued") one
- a step that is more than `followup_grace_hours` late ends that lead's sequence instead of going out stale,
  so downtime or old data can't cause a burst of out-of-date emails
- opt-outs and the send-rate limits are enforced in `marketing.send`
- a failed send is retried after an hour, up to three times
"""
import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app import emailtemplates
from app.config import settings
from app.db import utcnow
from app.models import Activity, Lead
from app.services import campaigns, marketing

log = logging.getLogger(__name__)

NURTURE, ESTIMATE, REVIEW = "nurture", "estimate_followup", "review_request"


def _grace() -> timedelta:
    return timedelta(hours=settings.followup_grace_hours)


def _kinds(prefix: str, n: int) -> list[str]:
    return [f"{prefix}_{i}" for i in range(1, n + 1)]


def nurture_dues(lead: Lead) -> list[datetime]:
    return [lead.created_at + timedelta(hours=h) for h in settings.nurture_delays_hours]


def estimate_dues(lead: Lead) -> list[datetime]:
    return [lead.estimate_sent_at + timedelta(days=d) for d in settings.estimate_followup_delays_days]


def _eligible_nurture(lead: Lead) -> bool:
    c = lead.contact
    return (
        bool(c.email)
        and c.unsubscribed_at is None
        and lead.customer_replied_at is None
        and lead.status in ("contacted", "qualified")
        and not lead.appointments  # anyone who has ever booked is engaged, not silent
        and not lead.is_emergency  # emergencies are handled by phone
        and lead.in_service_area is not False
        and lead.source != "campaign"
    )


def _eligible_estimate(lead: Lead) -> bool:
    c = lead.contact
    replied_since = lead.customer_replied_at and lead.estimate_sent_at and lead.customer_replied_at > lead.estimate_sent_at
    return bool(c.email) and c.unsubscribed_at is None and lead.status == "estimate_sent" and lead.estimate_sent_at is not None and not replied_since


def _eligible_review(lead: Lead) -> bool:
    c = lead.contact
    return bool(c.email) and c.unsubscribed_at is None and lead.status == "completed" and lead.completed_at is not None


def _sent_kinds(lead: Lead, since: datetime | None = None) -> set[str]:
    return {
        e.kind
        for e in lead.emails
        if e.status in ("sent", "queued") and (since is None or (e.sent_at or e.created_at) >= since)
    }


def next_step(kinds: list[str], dues: list[datetime], sent: set[str], now: datetime) -> tuple[int, datetime] | None:
    """The next step to send, in order. Returns (step, due), or None when the sequence is finished or a step
    was missed: a step more than the grace period late ends the sequence rather than going out stale or out of order."""
    for i, (kind, due) in enumerate(zip(kinds, dues), start=1):
        if kind in sent:
            continue
        return None if now > due + _grace() else (i, due)
    return None


def _failed_recently(lead: Lead, kind: str, now: datetime) -> bool:
    failed = [e for e in lead.emails if e.kind == kind and e.status == "failed"]
    if len(failed) >= 3:
        return True
    return any(e.created_at > now - timedelta(hours=1) for e in failed)


def _plan(lead: Lead, now: datetime):
    """What would the automation do next for this lead? (family, kinds, step, due) or None."""
    if _eligible_nurture(lead):
        kinds = _kinds(NURTURE, len(settings.nurture_delays_hours))
        step = next_step(kinds, nurture_dues(lead), _sent_kinds(lead), now)
        return (NURTURE, kinds, *step) if step else None
    if _eligible_estimate(lead):
        kinds = _kinds(ESTIMATE, len(settings.estimate_followup_delays_days))
        step = next_step(kinds, estimate_dues(lead), _sent_kinds(lead, lead.estimate_sent_at), now)
        return (ESTIMATE, kinds, *step) if step else None
    if _eligible_review(lead):
        due = lead.completed_at + timedelta(hours=settings.review_request_delay_hours)
        step = next_step([REVIEW], [due], _sent_kinds(lead, lead.completed_at), now)
        return (REVIEW, [REVIEW], *step) if step else None
    return None


def next_followup(lead: Lead, now: datetime | None = None) -> dict | None:
    """For the lead page: what automatic email is coming next, and when."""
    if not settings.followups_enabled:
        return None
    now = now or utcnow()
    plan = _plan(lead, now)
    if plan is None:
        return None
    family, kinds, step, due = plan
    label = {
        NURTURE: f"Follow-up {step} of {len(kinds)} (silent lead)",
        ESTIMATE: f"Estimate follow-up {step} of {len(kinds)}",
        REVIEW: "Google review request",
    }[family]
    return {"label": label, "due_at": due}


def _send_step(db: Session, lead: Lead, now: datetime) -> str | None:
    """Sends the due step for one lead. Returns "sent", "cap" (stop the whole run) or None."""
    plan = _plan(lead, now)
    if plan is None:
        return None
    family, kinds, step, due = plan
    kind = kinds[step - 1]
    if due > now or _failed_recently(lead, kind, now):
        return None
    total = len(kinds)
    msg = {
        NURTURE: lambda: emailtemplates.nurture(lead, step, total),
        ESTIMATE: lambda: emailtemplates.estimate_followup(lead, step, total),
        REVIEW: lambda: emailtemplates.review_request(lead),
    }[family]()
    result = marketing.send(db, lead, kind, msg, now)
    if result == "cap":
        return "cap"
    if result != "sent":
        return None
    text = {
        NURTURE: f"Follow-up {step} of {total} emailed (no reply or booking yet).",
        ESTIMATE: f"Estimate follow-up {step} of {total} emailed.",
        REVIEW: "Google review request emailed.",
    }[family]
    db.add(Activity(lead_id=lead.id, type="email_sent", body=text))
    db.commit()
    return "sent"


def _candidates(db: Session, now: datetime) -> list[Lead]:
    """Only leads still inside a follow-up window, so the job doesn't load every old lead each minute."""
    grace = _grace()
    nurture_from = now - timedelta(hours=max(settings.nurture_delays_hours, default=0)) - grace
    estimate_from = now - timedelta(days=max(settings.estimate_followup_delays_days, default=0)) - grace
    review_from = now - timedelta(hours=settings.review_request_delay_hours) - grace
    stmt = (
        select(Lead)
        .where(
            or_(
                and_(Lead.status.in_(("contacted", "qualified")), Lead.created_at >= nurture_from),
                and_(Lead.status == "estimate_sent", Lead.estimate_sent_at >= estimate_from),
                and_(Lead.status == "completed", Lead.completed_at >= review_from),
            )
        )
        .options(joinedload(Lead.contact), selectinload(Lead.emails), selectinload(Lead.appointments))
        .order_by(Lead.created_at)
    )
    return list(db.scalars(stmt).unique().all())


def run_followups(db: Session, now: datetime | None = None) -> dict[str, int]:
    """One pass of all automatic emails. Called every 30 seconds (inline) or every minute (worker)."""
    stats = {"nurture": 0, "estimate_followup": 0, "review_request": 0, "campaign": 0}
    if not settings.followups_enabled:
        return stats
    now = now or utcnow()
    for lead in _candidates(db, now):
        plan = _plan(lead, now)
        if plan is None:
            continue
        outcome = _send_step(db, lead, now)
        if outcome == "cap":
            return stats
        if outcome == "sent":
            stats[plan[0]] += 1
    stats["campaign"] = campaigns.run_campaigns(db, now)
    return stats
