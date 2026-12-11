"""Calendar mirror for appointments, behind a small provider interface.

- NoCalendar: does nothing (default when Google isn't configured).
- GoogleCalendar: writes events to one shared Google Calendar using a service account.

The appointments table is the source of truth. If the calendar is down, the booking still
succeeds and the failure is logged on the lead.
"""
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from app.config import settings

log = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
SCOPES = ["https://www.googleapis.com/auth/calendar"]
API = "https://www.googleapis.com/calendar/v3"


@dataclass
class CalendarEvent:
    id: str
    url: str | None = None


class CalendarProvider(Protocol):
    name: str

    def create_event(self, summary: str, description: str, start: datetime, end: datetime, location: str | None) -> CalendarEvent: ...

    def update_event(self, event_id: str, summary: str, description: str, start: datetime, end: datetime, location: str | None) -> CalendarEvent: ...

    def delete_event(self, event_id: str) -> None: ...


class NoCalendar:
    name = "none"

    def create_event(self, summary, description, start, end, location) -> CalendarEvent:
        return CalendarEvent(id=f"local-{uuid.uuid4().hex[:12]}")

    def update_event(self, event_id, summary, description, start, end, location) -> CalendarEvent:
        return CalendarEvent(id=event_id)

    def delete_event(self, event_id) -> None:
        return None


class GoogleCalendar:
    name = "google"

    def __init__(self, session=None, calendar_id: str | None = None):
        self.calendar_id = calendar_id or settings.google_calendar_id
        self._session = session

    @property
    def session(self):
        if self._session is None:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2 import service_account

            if settings.google_service_account_json:
                info = json.loads(settings.google_service_account_json)
                creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
            else:
                creds = service_account.Credentials.from_service_account_file(str(resolve_key_path()), scopes=SCOPES)
            self._session = AuthorizedSession(creds)
        return self._session

    @property
    def _events_url(self) -> str:
        return f"{API}/calendars/{quote(self.calendar_id, safe='')}/events"

    def _body(self, summary, description, start, end, location) -> dict:
        body = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": start.isoformat(), "timeZone": settings.timezone},
            "end": {"dateTime": end.isoformat(), "timeZone": settings.timezone},
        }
        if location:
            body["location"] = location
        return body

    def create_event(self, summary, description, start, end, location) -> CalendarEvent:
        resp = self.session.post(self._events_url, json=self._body(summary, description, start, end, location), timeout=15)
        resp.raise_for_status()
        data = resp.json()
        return CalendarEvent(id=data["id"], url=data.get("htmlLink"))

    def update_event(self, event_id, summary, description, start, end, location) -> CalendarEvent:
        resp = self.session.patch(
            f"{self._events_url}/{quote(event_id, safe='')}",
            json=self._body(summary, description, start, end, location),
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        return CalendarEvent(id=data["id"], url=data.get("htmlLink"))

    def delete_event(self, event_id) -> None:
        resp = self.session.delete(f"{self._events_url}/{quote(event_id, safe='')}", timeout=15)
        if resp.status_code in (404, 410):  # already gone
            return
        resp.raise_for_status()


def resolve_key_path() -> Path:
    path = Path(settings.google_service_account_file)
    return path if path.is_absolute() else BACKEND_DIR / path


def google_is_configured() -> bool:
    has_key = bool(settings.google_service_account_json) or bool(
        settings.google_service_account_file and resolve_key_path().is_file()
    )
    return bool(has_key and settings.google_calendar_id)


_cached: CalendarProvider | None = None


def get_calendar() -> CalendarProvider:
    global _cached
    mode = settings.calendar_provider
    if mode == "none" or (mode == "auto" and not google_is_configured()):
        return NoCalendar()
    if mode == "google" and not google_is_configured():
        raise RuntimeError("CALENDAR_PROVIDER=google but the service account file or calendar id is missing")
    if _cached is None:
        _cached = GoogleCalendar()
    return _cached
