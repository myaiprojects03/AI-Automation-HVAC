"""ARQ background worker. Run with: arq app.worker.WorkerSettings"""
import asyncio

from arq import cron
from arq.connections import RedisSettings

from app import jobs
from app.config import settings


async def ping(ctx) -> str:
    return "pong"


async def process_lead(ctx, lead_id: int) -> None:
    await asyncio.to_thread(jobs.process_lead, lead_id)


async def send_booking_email(ctx, appointment_id: int, kind: str) -> None:
    await asyncio.to_thread(jobs.send_booking_email, appointment_id, kind)


async def check_escalations(ctx) -> list[int]:
    return await asyncio.to_thread(jobs.check_escalations)


async def send_reminders(ctx) -> int:
    return await asyncio.to_thread(jobs.send_reminders)


async def run_followups(ctx) -> dict:
    return await asyncio.to_thread(jobs.run_followups)


async def sync_lead(ctx, lead_id: int) -> bool:
    return await asyncio.to_thread(jobs.sync_lead, lead_id)


async def sync_pending(ctx) -> int:
    return await asyncio.to_thread(jobs.sync_pending)


class WorkerSettings:
    functions = [ping, process_lead, send_booking_email, sync_lead]
    # Once a minute, offset so the jobs don't all start at the same instant.
    cron_jobs = [cron(check_escalations, second=0), cron(send_reminders, second=30), cron(sync_pending, second=15), cron(run_followups, second=45)]
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
