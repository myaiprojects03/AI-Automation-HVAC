"""Lets an outside scheduler run the timed jobs, for hosts that can't keep a process running."""
import hmac

from fastapi import APIRouter, Header, HTTPException

from app import jobs
from app.config import settings

router = APIRouter(prefix="/api/cron", tags=["cron"])


@router.post("/run")
def run_timed_jobs(authorization: str | None = Header(None)):
    if not settings.cron_secret:
        raise HTTPException(404, "Not found")
    if not hmac.compare_digest((authorization or "").encode(), f"Bearer {settings.cron_secret}".encode()):
        raise HTTPException(401, "Not authorized")
    failed = jobs.periodic()
    if failed:
        raise HTTPException(500, f"Timed jobs failed: {', '.join(failed)}")
    return {"status": "ok"}
