"""Office-editable settings, stored in the database. Defaults come from the environment (config.py) and the
built-in email wording, so a fresh install works with nothing saved.

- business hours: which days and hours the booking page offers
- reply template: the wording of the instant reply email (the booking link and safety note stay fixed)
- on-call schedule: who gets emergency alerts on each weekday, falling back to the default on-call person
"""
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import utcnow
from app.models import AppSetting, Rep

MAX_TEMPLATE_CHARS = 400

DEFAULT_REPLY = {
    "greeting": "Hi {first_name}, thanks for contacting {company}. We've received your request.",
    "normal": "You can pick a time that works for you here, and we'll confirm it by email:",
    "urgent": "Your message looks urgent, so we've alerted our on-call technician and someone will call you shortly.",
}
PLACEHOLDERS = ("{first_name}", "{company}")


class SettingsError(ValueError):
    """Invalid value. The message is shown to the user."""


def _load(db: Session, key: str) -> dict | None:
    row = db.get(AppSetting, key)
    return json.loads(row.value) if row else None


def _save(db: Session, key: str, value: dict, by: str | None) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        row = AppSetting(key=key, value="")
        db.add(row)
    row.value = json.dumps(value)
    row.updated_at = utcnow()
    row.updated_by = by


# ------------------------------------------------------------------ business hours

@dataclass(frozen=True)
class BusinessHours:
    open_hour: int
    close_hour: int
    days: list[int]  # Monday=0 ... Sunday=6


def business_hours(db: Session | None = None) -> BusinessHours:
    saved = _load(db, "business_hours") if db is not None else None
    if saved:
        return BusinessHours(saved["open_hour"], saved["close_hour"], sorted(saved["days"]))
    return BusinessHours(settings.business_open_hour, settings.business_close_hour, sorted(settings.business_days))


def save_business_hours(db: Session, open_hour: int, close_hour: int, days: list[int], by: str) -> BusinessHours:
    if not 0 <= open_hour <= 22:
        raise SettingsError("Opening hour must be between 0 and 22")
    if not open_hour < close_hour <= 23:
        raise SettingsError("Closing hour must be after the opening hour and no later than 23")
    if not days or any(d not in range(7) for d in days):
        raise SettingsError("Pick at least one working day")
    hours = BusinessHours(open_hour, close_hour, sorted(set(days)))
    _save(db, "business_hours", asdict(hours), by)
    db.commit()
    return hours


# ------------------------------------------------------------------ reply template

def reply_template(db: Session | None = None) -> dict[str, str]:
    saved = (_load(db, "reply_template") if db is not None else None) or {}
    return {k: (saved.get(k) or default) for k, default in DEFAULT_REPLY.items()}


def fill(text: str, first_name: str) -> str:
    """Plain placeholder replacement (never str.format, so stray braces in the wording are harmless)."""
    return text.replace("{first_name}", first_name).replace("{company}", settings.company_name)


def save_reply_template(db: Session, values: dict[str, str], by: str) -> dict[str, str]:
    cleaned = {}
    for key in DEFAULT_REPLY:
        text = " ".join((values.get(key) or "").split())  # one line: no stray line breaks in the email
        if not text:
            raise SettingsError("Every part of the reply needs some text")
        if len(text) > MAX_TEMPLATE_CHARS:
            raise SettingsError(f"Keep each part under {MAX_TEMPLATE_CHARS} characters")
        cleaned[key] = text
    _save(db, "reply_template", cleaned, by)
    db.commit()
    return cleaned


# ------------------------------------------------------------------ on-call schedule

def on_call_schedule(db: Session | None = None) -> dict[int, int | None]:
    saved = (_load(db, "on_call_schedule") if db is not None else None) or {}
    return {d: saved.get(str(d)) for d in range(7)}


def scheduled_rep(db: Session, now: datetime | None = None) -> Rep | None:
    """The rep scheduled for today (company time zone), if the schedule names one."""
    now = now or utcnow()
    weekday = now.astimezone(ZoneInfo(settings.timezone)).weekday()
    rep_id = on_call_schedule(db).get(weekday)
    return db.get(Rep, rep_id) if rep_id else None


def save_on_call(db: Session, default_rep_id: int | None, schedule: dict[int, int | None], by: str) -> None:
    known = set(db.scalars(select(Rep.id)).all())
    for rep_id in [default_rep_id, *schedule.values()]:
        if rep_id is not None and rep_id not in known:
            raise SettingsError("That person is not on the team list")
    if any(d not in range(7) for d in schedule):
        raise SettingsError("Unknown day of the week")
    for rep in db.scalars(select(Rep)).all():
        rep.is_on_call = rep.id == default_rep_id
    _save(db, "on_call_schedule", {str(d): schedule.get(d) for d in range(7)}, by)
    db.commit()


def updated_info(db: Session) -> dict[str, dict]:
    return {
        row.key: {"updated_at": row.updated_at, "updated_by": row.updated_by}
        for row in db.scalars(select(AppSetting)).all()
    }
