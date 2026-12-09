"""CRM adapters behind one small interface.

- NoCrm:   does nothing (default when no HubSpot token is set).
- MockCrm: keeps everything in memory. Used by tests and handy for demos without an account.
- HubSpotCrm: HubSpot Free via a private-app token (REST API v3).

The adapters only know how to upsert a contact, upsert a deal and add a note. *What* to send
and *when* is decided in `crm_sync.py`. Duplicate prevention happens here: a contact is matched
by its stored CRM id first, then by email, then by phone, and only created when none match.
"""
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from app.config import settings

log = logging.getLogger(__name__)

API = "https://api.hubapi.com"


class CrmError(Exception):
    """A failed CRM call. `retryable` is False for things a retry can't fix (bad token, missing scope)."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class ContactData:
    first_name: str
    last_name: str
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    zip_code: str | None = None


@dataclass
class DealData:
    name: str
    status: str  # one of enums.LEAD_STATUSES, mapped to a pipeline stage by the adapter
    amount: float | None = None
    description: str | None = None


class CrmProvider(Protocol):
    name: str

    def upsert_contact(self, data: ContactData, known_id: str | None = None) -> str: ...

    def upsert_deal(self, contact_id: str, data: DealData, known_id: str | None = None) -> str: ...

    def add_note(self, contact_id: str, deal_id: str | None, body: str, created_at: datetime) -> str: ...


class NoCrm:
    name = "none"

    def upsert_contact(self, data, known_id=None) -> str:
        return known_id or "none"

    def upsert_deal(self, contact_id, data, known_id=None) -> str:
        return known_id or "none"

    def add_note(self, contact_id, deal_id, body, created_at) -> str:
        return "none"


@dataclass
class MockCrm:
    """In-memory CRM with the same matching rules as the real one. Tests inspect the dicts."""

    name: str = "mock"
    contacts: dict[str, dict] = field(default_factory=dict)
    deals: dict[str, dict] = field(default_factory=dict)
    notes: list[dict] = field(default_factory=list)
    fail_next: list[CrmError | None] = field(default_factory=list)  # one entry per upcoming call; None = succeed

    def _maybe_fail(self) -> None:
        err = self.fail_next.pop(0) if self.fail_next else None
        if err:
            raise err

    def upsert_contact(self, data: ContactData, known_id: str | None = None) -> str:
        self._maybe_fail()
        cid = known_id if known_id in self.contacts else None
        if cid is None:
            for key, value in (("email", data.email), ("phone", data.phone)):
                if value:
                    cid = next((i for i, c in self.contacts.items() if c.get(key) == value), None)
                    if cid:
                        break
        if cid is None:
            cid = f"c{len(self.contacts) + 1}"
            self.contacts[cid] = {}
        self.contacts[cid].update({k: v for k, v in data.__dict__.items() if v})
        return cid

    def upsert_deal(self, contact_id: str, data: DealData, known_id: str | None = None) -> str:
        self._maybe_fail()
        did = known_id if known_id in self.deals else f"d{len(self.deals) + 1}"
        self.deals[did] = {**data.__dict__, "contact_id": contact_id}
        return did

    def add_note(self, contact_id: str, deal_id: str | None, body: str, created_at: datetime) -> str:
        self._maybe_fail()
        self.notes.append({"contact_id": contact_id, "deal_id": deal_id, "body": body})
        return f"n{len(self.notes)}"


# ---- HubSpot ----

# Our lead status -> the default HubSpot deal pipeline. Matched by stage id first, then by label
# keywords, so a renamed or custom pipeline still maps sensibly. "New" and "contacted" share the
# first stage.
STAGE_IDS = {
    "new": None,
    "contacted": None,
    "qualified": ("qualifiedtobuy",),
    "booked": ("presentationscheduled",),
    "estimate_sent": ("contractsent",),
    "won": ("closedwon",),
    "completed": ("closedwon",),
    "lost": ("closedlost",),
}
STAGE_WORDS = {
    "qualified": ("qualif",),
    "booked": ("scheduled", "booked", "appointment"),
    "estimate_sent": ("estimate", "proposal", "contract"),
    "won": ("won",),
    "completed": ("won", "complete"),
    "lost": ("lost",),
}
DEAL_TO_CONTACT = 3  # association type ids (HubSpot-defined)
NOTE_TO_CONTACT = 202
NOTE_TO_DEAL = 214


def _assoc(to_id: str, type_id: int) -> dict:
    return {"to": {"id": to_id}, "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": type_id}]}


class HubSpotCrm:
    name = "hubspot"

    def __init__(self, session=None, token: str | None = None, retries: int = 2, pause=time.sleep):
        self.token = token or settings.hubspot_private_app_token
        self._session = session
        self.retries = retries
        self._pause = pause
        self._stages: dict[str, str] | None = None
        self._pipeline_id: str | None = None

    @property
    def session(self):
        if self._session is None:
            import requests

            self._session = requests.Session()
            self._session.headers.update({"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        return self._session

    # -- plumbing --

    @staticmethod
    def _error_text(resp) -> str:
        """Short, readable error from a HubSpot reply: its messages, and the scopes it names if any."""
        try:
            body = resp.json()
            parts = [body.get("message", "")]
            for err in body.get("errors", []):
                parts.append(err.get("message", ""))
                parts.append(", ".join(err.get("context", {}).get("requiredGranularScopes", [])))
            return " ".join(p for p in parts if p)[:500]
        except Exception:  # noqa: BLE001
            return (getattr(resp, "text", "") or "")[:300]

    def _request(self, method: str, path: str, **kwargs) -> dict:
        """One API call. 429 and 5xx are retried a couple of times with a short wait;
        anything else raises straight away. Returns the JSON body ({} for empty replies)."""
        last = "no response"
        for attempt in range(self.retries + 1):
            try:
                resp = self.session.request(method, API + path, timeout=20, **kwargs)
            except Exception as exc:  # noqa: BLE001  (network errors, timeouts)
                last = f"network error: {exc}"
            else:
                code = resp.status_code
                if code < 300:
                    return resp.json() if resp.content else {}
                text = self._error_text(resp)
                if code in (401, 403):
                    raise CrmError(f"HubSpot refused the request ({code}). Check the token and its CRM scopes. {text}", retryable=False)
                if code == 409:
                    raise CrmError(text, retryable=False) from None  # caller inspects 409s (contact already exists)
                if code == 429 or code >= 500:
                    last = f"HubSpot {code}: {text}"
                    retry_after = resp.headers.get("Retry-After") if hasattr(resp, "headers") else None
                    if attempt < self.retries:
                        self._pause(min(float(retry_after), 10) if retry_after and retry_after.isdigit() else 1.0 + attempt)
                        continue
                    break
                if code == 404:
                    raise CrmError(f"HubSpot 404: {text}", retryable=False)
                raise CrmError(f"HubSpot {code}: {text}", retryable=False)
            if attempt < self.retries:
                self._pause(1.0 + attempt)
        raise CrmError(last, retryable=True)

    # -- contacts --

    @staticmethod
    def _contact_props(data: ContactData) -> dict:
        props = {
            "firstname": data.first_name,
            "lastname": data.last_name,
            "email": data.email,
            "phone": data.phone,
            "address": data.address,
            "city": data.city,
            "state": data.state,
            "zip": data.zip_code,
        }
        return {k: v for k, v in props.items() if v}

    def _find_contact(self, data: ContactData) -> str | None:
        """Look up by email, then by phone. Separate searches so email always wins."""
        for prop, value in (("email", data.email), ("phone", data.phone)):
            if not value:
                continue
            body = {
                "filterGroups": [{"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]}],
                "limit": 1,
                "properties": ["email", "phone"],
            }
            found = self._request("POST", "/crm/v3/objects/contacts/search", json=body).get("results", [])
            if found:
                return found[0]["id"]
        return None

    def upsert_contact(self, data: ContactData, known_id: str | None = None) -> str:
        props = self._contact_props(data)
        contact_id = known_id
        if contact_id is None:
            contact_id = self._find_contact(data)
        if contact_id is not None:
            try:
                self._request("PATCH", f"/crm/v3/objects/contacts/{contact_id}", json={"properties": props})
                return contact_id
            except CrmError as exc:
                if "404" not in str(exc) or known_id is None:
                    raise
                # The stored id points at a contact deleted in HubSpot: fall through and re-resolve.
                contact_id = self._find_contact(data)
                if contact_id is not None:
                    self._request("PATCH", f"/crm/v3/objects/contacts/{contact_id}", json={"properties": props})
                    return contact_id
        try:
            created = self._request("POST", "/crm/v3/objects/contacts", json={"properties": {**props, "lifecyclestage": "lead"}})
            return created["id"]
        except CrmError as exc:
            # HubSpot's search index lags a few seconds behind writes, so a contact created a moment
            # ago can be missed above. Its 409 reply names the existing contact: use that one.
            match = re.search(r"Existing ID: (\d+)", str(exc))
            if match:
                return match.group(1)
            raise

    # -- deals --

    def _load_pipeline(self) -> None:
        if self._stages is not None:
            return
        pipelines = self._request("GET", "/crm/v3/pipelines/deals").get("results", [])
        if not pipelines:
            raise CrmError("This HubSpot account has no deal pipeline", retryable=False)
        wanted = settings.hubspot_pipeline_label.strip().lower()
        pipe = next((p for p in pipelines if p.get("label", "").strip().lower() == wanted), None) or next(
            (p for p in pipelines if p.get("id") == "default"), pipelines[0]
        )
        stages = sorted(pipe.get("stages", []), key=lambda s: s.get("displayOrder", 0))
        if not stages:
            raise CrmError(f"Deal pipeline '{pipe.get('label')}' has no stages", retryable=False)
        self._pipeline_id = pipe["id"]
        mapping: dict[str, str] = {}
        for status in STAGE_IDS:
            stage = None
            for sid in STAGE_IDS[status] or ():
                stage = next((s for s in stages if s["id"] == sid), None)
                if stage:
                    break
            if stage is None:
                words = STAGE_WORDS.get(status, ())
                stage = next((s for s in stages if any(w in s.get("label", "").lower() for w in words)), None)
            mapping[status] = (stage or stages[0])["id"]
        self._stages = mapping

    def stage_for(self, status: str) -> tuple[str, str]:
        self._load_pipeline()
        return self._pipeline_id, self._stages.get(status, next(iter(self._stages.values())))

    def upsert_deal(self, contact_id: str, data: DealData, known_id: str | None = None) -> str:
        pipeline_id, stage_id = self.stage_for(data.status)
        props = {"dealname": data.name, "pipeline": pipeline_id, "dealstage": stage_id}
        if data.amount is not None:
            props["amount"] = f"{data.amount:.2f}"
        if data.description:
            props["description"] = data.description
        if known_id:
            try:
                self._request("PATCH", f"/crm/v3/objects/deals/{known_id}", json={"properties": props})
                return known_id
            except CrmError as exc:
                if "404" not in str(exc):
                    raise
                # Deal was deleted in HubSpot: create a fresh one below.
        created = self._request(
            "POST",
            "/crm/v3/objects/deals",
            json={"properties": props, "associations": [_assoc(contact_id, DEAL_TO_CONTACT)]},
        )
        return created["id"]

    # -- notes --

    def add_note(self, contact_id: str, deal_id: str | None, body: str, created_at: datetime) -> str:
        associations = [_assoc(contact_id, NOTE_TO_CONTACT)]
        if deal_id:
            associations.append(_assoc(deal_id, NOTE_TO_DEAL))
        stamp = created_at.isoformat().replace("+00:00", "Z")
        created = self._request(
            "POST",
            "/crm/v3/objects/notes",
            json={"properties": {"hs_note_body": body, "hs_timestamp": stamp}, "associations": associations},
        )
        return created["id"]


# ---- factory ----

_cached: CrmProvider | None = None


def hubspot_is_configured() -> bool:
    return bool(settings.hubspot_private_app_token.strip())


def get_crm() -> CrmProvider:
    global _cached
    mode = settings.crm_provider
    if mode == "none" or (mode == "auto" and not hubspot_is_configured()):
        return NoCrm()
    if mode == "mock":
        if not isinstance(_cached, MockCrm):
            _cached = MockCrm()
        return _cached
    if not hubspot_is_configured():
        raise RuntimeError("CRM_PROVIDER=hubspot but HUBSPOT_PRIVATE_APP_TOKEN is empty")
    if not isinstance(_cached, HubSpotCrm):
        _cached = HubSpotCrm()
    return _cached
