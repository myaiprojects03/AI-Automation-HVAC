"""Settings page: business hours, on-call schedule and the instant-reply wording."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import get_current_user, require_admin
from app.models import Rep, User
from app.schemas import BusinessHoursIO, OnCallIO, OnCallOut, ReplyTemplateIO, SettingsOut
from app.services import app_settings, assignment

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _out(db: Session, user: User) -> SettingsOut:
    hours = app_settings.business_hours(db)
    default = db.scalar(select(Rep.id).where(Rep.is_on_call.is_(True)).order_by(Rep.id))
    current = assignment.on_call_rep(db)
    return SettingsOut(
        can_edit=user.role == "admin",
        timezone=settings.timezone,
        business_hours=BusinessHoursIO(open_hour=hours.open_hour, close_hour=hours.close_hour, days=hours.days),
        reply_template=ReplyTemplateIO(**app_settings.reply_template(db)),
        reply_defaults=ReplyTemplateIO(**app_settings.DEFAULT_REPLY),
        placeholders=list(app_settings.PLACEHOLDERS),
        on_call=OnCallOut(default_rep_id=default, schedule=app_settings.on_call_schedule(db), current_rep_id=current.id if current else None),
        reps=db.scalars(select(Rep).order_by(Rep.name)).all(),
    )


def _apply(db: Session, user: User, fn, *args) -> SettingsOut:
    try:
        fn(db, *args, user.full_name)
    except app_settings.SettingsError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    return _out(db, user)


@router.get("", response_model=SettingsOut)
def get_settings(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _out(db, user)


@router.put("/business-hours", response_model=SettingsOut)
def put_business_hours(body: BusinessHoursIO, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return _apply(db, user, app_settings.save_business_hours, body.open_hour, body.close_hour, body.days)


@router.put("/reply-template", response_model=SettingsOut)
def put_reply_template(body: ReplyTemplateIO, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return _apply(db, user, app_settings.save_reply_template, body.model_dump())


@router.put("/on-call", response_model=SettingsOut)
def put_on_call(body: OnCallIO, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return _apply(db, user, app_settings.save_on_call, body.default_rep_id, body.schedule)
