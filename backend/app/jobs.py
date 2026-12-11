"""Synchronous job bodies plus the enqueue switch.

`queue_mode=inline`: jobs run immediately in the calling process (dev, tests).
`queue_mode=arq`: jobs go to Redis and the ARQ worker (app/worker.py) runs them.
"""
import asyncio
import logging

from app.config import settings
from app.db import SessionLocal, try_advisory_lock
from app.models import Lead
from app.services import booking, crm_sync, followups, pipeline

log = logging.getLogger(__name__)


def _record_pipeline_error(lead_id: int, error: str | None) -> None:
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        if lead is not None and lead.pipeline_error != error:
            lead.pipeline_error = error
            db.commit()


def process_lead(lead_id: int) -> None:
    try:
        with SessionLocal() as db:
            pipeline.process_new_lead(db, lead_id)
    except Exception as exc:  # noqa: BLE001 - remember it for the error monitor, then let the queue see it too
        log.exception("Pipeline failed for lead %s", lead_id)
        _record_pipeline_error(lead_id, f"{type(exc).__name__}: {exc}"[:500])
        raise
    _record_pipeline_error(lead_id, None)
    sync_lead(lead_id)  # push the finished lead to the CRM


def send_booking_email(appointment_id: int, kind: str) -> None:
    with SessionLocal() as db:
        booking.send_booking_email(db, appointment_id, kind)


def sync_lead(lead_id: int) -> bool:
    with SessionLocal() as db:
        return crm_sync.sync_lead(db, lead_id)


def run_followups() -> dict[str, int]:
    """One pass of the automatic emails. Only one pass runs at a time: if the last one is still going
    (a slow mail server), this tick does nothing instead of risking duplicate emails."""
    with try_advisory_lock(7002) as got:
        if not got:
            return {"nurture": 0, "estimate_followup": 0, "review_request": 0, "campaign": 0}
        with SessionLocal() as db:
            return followups.run_followups(db)


def sync_pending() -> int:
    with SessionLocal() as db:
        return crm_sync.sync_pending(db)


def check_escalations() -> list[int]:
    with SessionLocal() as db:
        return pipeline.check_escalations(db)


def send_reminders() -> int:
    with SessionLocal() as db:
        return booking.send_due_reminders(db)


def periodic() -> list[str]:
    """Everything that runs on a timer. The ARQ worker schedules the parts as cron jobs;
    in inline mode the API process calls this every 30 seconds; hosted, a scheduler calls /api/cron/run.
    Returns the names of the jobs that failed."""
    failed = []
    for job in (check_escalations, send_reminders, run_followups, sync_pending):
        try:
            job()
        except Exception:  # noqa: BLE001 - one broken job must not silence the others
            name = getattr(job, "__name__", str(job))
            log.exception("Timed job %s failed", name)
            failed.append(name)
    return failed


JOBS = {"process_lead": process_lead, "send_booking_email": send_booking_email, "sync_lead": sync_lead}


async def _enqueue_arq(job: str, *args) -> None:
    from arq import create_pool
    from arq.connections import RedisSettings

    pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    try:
        await pool.enqueue_job(job, *args)
    finally:
        await pool.aclose()


def enqueue(job: str, *args) -> None:
    if settings.queue_mode == "arq":
        asyncio.run(_enqueue_arq(job, *args))
    else:
        JOBS[job](*args)


def start_pipeline(lead_id: int) -> bool:
    """Run or queue the pipeline for a lead that is already saved. A failure (a crash, or Redis being down)
    must not turn into an error for whoever sent the lead: it is stored for the error monitor instead."""
    try:
        enqueue("process_lead", lead_id)
        return True
    except Exception as exc:  # noqa: BLE001
        log.exception("Could not run the pipeline for lead %s", lead_id)
        _record_pipeline_error(lead_id, f"{type(exc).__name__}: {exc}"[:500])
        return False
