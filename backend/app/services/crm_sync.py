"""Pushes a lead into the CRM: contact, deal (stage follows the lead status), and one note per timeline entry.

`sync_lead` is a full-state, idempotent sync: running it twice sends nothing twice. Ids returned
by the CRM are saved straight away and each note is marked as it goes, so a crash or a CRM
outage halfway through resumes where it stopped instead of creating duplicates.

Failures never reach the customer-facing flow. They are recorded on the lead (status, attempts, error)
and retried by `pending_lead_ids` / the periodic job with growing waits, up to `crm_max_attempts`.
"""
import logging
from datetime import timedelta

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.db import try_advisory_lock, utcnow
from app.models import Activity, Contact, Lead
from app.services.crm import ContactData, CrmError, CrmProvider, DealData, get_crm

log = logging.getLogger(__name__)

BATCH = 10  # leads per periodic run: keeps well under HubSpot's burst limit


def _label(value: str | None) -> str:
    return (value or "other").replace("_", " ").title()


def _contact_lock(contact_id: int):
    """One sync at a time per contact, so two workers can't both create the same HubSpot contact or deal."""
    return try_advisory_lock(8_000_000 + contact_id)


def _contact_data(contact: Contact) -> ContactData:
    return ContactData(
        first_name=contact.first_name,
        last_name=contact.last_name,
        email=contact.email,
        phone=contact.phone,
        address=contact.address,
        city=contact.city,
        state=contact.state,
        zip_code=contact.zip_code,
    )


def _deal_data(lead: Lead) -> DealData:
    lines = [
        f"Lead #{lead.id} via {lead.source}. Urgency: {lead.urgency or 'not qualified yet'}.",
        f"Assigned rep: {lead.assigned_rep.name}." if lead.assigned_rep else "Not assigned yet.",
        f"Booking link: {lead.booking_url}",
        f"Customer message: {lead.message[:400]}",
    ]
    return DealData(
        name=f"{_label(lead.service_type)}: {lead.contact.full_name} (#{lead.id})",
        status=lead.status,
        amount=float(lead.estimate_amount) if lead.estimate_amount is not None else None,
        description="\n".join(lines),
    )


def sync_lead(db: Session, lead_id: int, crm: CrmProvider | None = None) -> bool:
    """Returns True when the lead is fully in sync. False means skipped or failed (see the lead's
    crm_sync_* columns). Never raises for CRM problems."""
    crm = crm or get_crm()
    if crm.name == "none":
        return False
    lead = db.scalar(
        select(Lead)
        .where(Lead.id == lead_id)
        .options(joinedload(Lead.contact), joinedload(Lead.assigned_rep), joinedload(Lead.activities))
    )
    if lead is None:
        return False

    with _contact_lock(lead.contact_id) as got:
        if not got:
            log.info("CRM sync for lead %s skipped: another worker holds the contact lock", lead_id)
            return False
        db.refresh(lead)  # state may have moved while we waited for the lock
        try:
            contact = lead.contact
            contact_id = crm.upsert_contact(_contact_data(contact), contact.crm_id)
            if contact.crm_id != contact_id:
                contact.crm_id = contact_id
                db.commit()

            deal_id = crm.upsert_deal(contact_id, _deal_data(lead), lead.crm_deal_id)
            if lead.crm_deal_id != deal_id:
                lead.crm_deal_id = deal_id
                db.commit()

            for act in [a for a in lead.activities if a.crm_synced_at is None]:
                stamp = act.created_at.strftime("%Y-%m-%d %H:%M UTC")
                crm.add_note(contact_id, deal_id, f"[{act.type.replace('_', ' ')}] {act.body}\n({stamp})", act.created_at)
                act.crm_synced_at = utcnow()
                db.commit()

            lead.crm_sync_status = "ok"
            lead.crm_synced_at = lead.crm_last_attempt_at = utcnow()
            lead.crm_sync_attempts = 0
            lead.crm_sync_error = None
            db.commit()
            return True
        except CrmError as exc:
            db.rollback()
            lead = db.get(Lead, lead_id)
            lead.crm_sync_status = "failed"
            lead.crm_last_attempt_at = utcnow()
            lead.crm_sync_attempts = (lead.crm_sync_attempts or 0) + 1
            lead.crm_sync_error = str(exc)[:500]
            # A permanent error (bad token, missing scope) won't fix itself: stop retrying it.
            if not exc.retryable:
                lead.crm_sync_attempts = max(lead.crm_sync_attempts, settings.crm_max_attempts)
            db.commit()
            log.warning("CRM sync failed for lead %s (attempt %s): %s", lead_id, lead.crm_sync_attempts, exc)
            return False


def retry_wait(attempts: int) -> timedelta:
    """2, 4, 8, 16 ... minutes, capped at 30."""
    return timedelta(minutes=min(2 ** max(attempts, 1), 30))


def pending_lead_ids(db: Session, limit: int = BATCH, ignore_wait: bool = False) -> list[int]:
    """Leads that need a (re)sync: failed ones whose wait is over, never-synced ones, and synced
    ones that have gained timeline entries since. Newest first. `ignore_wait` is for a manual
    "sync everything" press: it retries every failed lead now, including ones that gave up."""
    now = utcnow()
    candidates = db.scalars(
        select(Lead)
        .where(
            or_(
                Lead.crm_sync_status.is_(None),
                Lead.crm_sync_status == "failed",
                exists().where(Activity.lead_id == Lead.id, Activity.crm_synced_at.is_(None)),
            )
        )
        .order_by(Lead.created_at.desc())
    ).all()
    ready = []
    for lead in candidates:
        if lead.crm_sync_status == "failed":
            if not ignore_wait and lead.crm_sync_attempts >= settings.crm_max_attempts:
                continue
            if not ignore_wait and lead.crm_last_attempt_at and now - lead.crm_last_attempt_at < retry_wait(lead.crm_sync_attempts):
                continue
        ready.append(lead.id)
        if len(ready) >= limit:
            break
    return ready


def sync_pending(db: Session, limit: int = BATCH, crm: CrmProvider | None = None) -> int:
    crm = crm or get_crm()
    if crm.name == "none":
        return 0
    done = 0
    for lead_id in pending_lead_ids(db, limit):
        done += sync_lead(db, lead_id, crm)
    return done


def status_counts(db: Session) -> dict[str, int]:
    """How many leads are synced, failed (or given up on) and waiting."""
    rows = dict(db.execute(select(Lead.crm_sync_status, func.count()).group_by(Lead.crm_sync_status)).all())
    return {"synced": rows.get("ok", 0), "failed": rows.get("failed", 0), "pending": rows.get(None, 0)}
