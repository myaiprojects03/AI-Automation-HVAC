"""Request limits for a public demo, so one visitor can't use up the email, LLM and CRM allowances."""
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db, utcnow
from app.models import RateHit


def client_ip(request: Request) -> str:
    # Only trust the header behind Vercel, which sets it itself; elsewhere a caller could put anything in it.
    if settings.vercel:
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded[:60]
    return request.client.host if request.client else "unknown"


def limit(name: str, times: int, per: timedelta, everyone: bool = False):
    """Route dependency: at most `times` requests per `per`, per caller (or in total with `everyone`)."""

    def check(request: Request, db: Session = Depends(get_db)) -> None:
        if not settings.rate_limits_enabled:
            return
        bucket = name if everyone else f"{name}:{client_ip(request)}"
        db.execute(delete(RateHit).where(RateHit.bucket == bucket, RateHit.created_at < utcnow() - per))
        used = db.scalar(select(func.count()).select_from(RateHit).where(RateHit.bucket == bucket))
        if used >= times:
            db.commit()
            raise HTTPException(429, "Too many requests. Please try again later.", {"Retry-After": str(int(per.total_seconds()))})
        db.add(RateHit(bucket=bucket))
        db.commit()

    return Depends(check)


HOUR, DAY = timedelta(hours=1), timedelta(days=1)

LOGIN = [limit("login", 10, timedelta(minutes=5))]
SIGNUP = [limit("signup", 5, HOUR)]
INTAKE = [limit("intake", 20, HOUR), limit("intake-total", 100, DAY, everyone=True)]  # each one emails and calls the LLM
BULK = [limit("bulk", 10, HOUR)]  # buttons that act on many leads at once
PUBLIC = [limit("public", 30, HOUR)]  # booking and unsubscribe changes
