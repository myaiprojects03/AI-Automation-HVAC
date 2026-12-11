import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import jobs, models  # noqa: F401  (models registers tables on Base.metadata)
from app.config import settings
from app.db import get_db
from app.routers import auth, board, campaigns, cron, crm, dashboard, leads, office, public

log = logging.getLogger(__name__)


async def _escalation_loop() -> None:
    """In inline mode there is no ARQ worker, so run the timed jobs (escalations, reminders) here."""
    while True:
        await asyncio.sleep(30)
        try:
            await asyncio.to_thread(jobs.periodic)
        except Exception:  # noqa: BLE001
            log.exception("Periodic job failed")


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Schema is managed by Alembic: run `alembic upgrade head` before starting.
    task = asyncio.create_task(_escalation_loop()) if settings.queue_mode == "inline" and settings.inline_periodic else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="HVAC Lead Automation API", version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(leads.router)
app.include_router(dashboard.router)
app.include_router(crm.router)
app.include_router(campaigns.router)
app.include_router(board.router)
app.include_router(office.router)
app.include_router(public.router)
app.include_router(public.unsub)
app.include_router(cron.router)


@app.get("/health", tags=["meta"])
def health(db: Session = Depends(get_db)):
    """For uptime checks: 503 when the database can't be reached."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        log.exception("Health check: database unreachable")
        return JSONResponse(status_code=503, content={"status": "error", "detail": "database unreachable"})
    return {"status": "ok", "company": settings.company_name}
