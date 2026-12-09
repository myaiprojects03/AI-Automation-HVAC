"""Lead qualification: service, urgency, availability and emergency flag.

Two layers, as the brief asks ("an LLM plus simple rules"):
1. An LLM (Gemini) reads the message and returns structured JSON.
2. Plain rules always run too. They are the fallback when the LLM is off or fails,
   and a safety net: if the rules see an emergency the LLM missed, the rules win.
"""
import json
import logging
import re
from typing import Literal

import httpx
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.enums import SERVICE_TYPES
from app.service_area import CITIES

log = logging.getLogger(__name__)

ServiceType = Literal["ac_repair", "furnace_repair", "system_install", "maintenance", "duct_cleaning", "thermostat", "air_quality", "other"]
Urgency = Literal["emergency", "high", "normal", "low"]


class Qualification(BaseModel):
    service_type: ServiceType
    urgency: Urgency
    is_emergency: bool
    city: str | None = None
    availability: str | None = None
    source: str = "rules"  # rules | gemini | gemini+rules


# ---------------------------------------------------------------- rules

# Checked in this order; the service with the most keyword hits wins, ties go to the earlier one.
SERVICE_KEYWORDS: dict[str, list[str]] = {
    "thermostat": ["thermostat"],
    "duct_cleaning": ["duct"],
    "air_quality": ["purifier", "humidifier", "allerg", "filtration", "uv light", "air quality"],
    "maintenance": ["tune-up", "tune up", "maintenance", "inspection", "annual", "seasonal"],
    "system_install": ["replace our", "replacement", "new system", "heat pump", "install a", "installation", "addition", "high-efficiency"],
    "furnace_repair": ["furnace", "pilot light", "no heat", "heating", "boiler"],
    "ac_repair": ["air conditioner", " ac ", "ac unit", "central air", "cooling", "warm air", "compressor", "air handler"],
}

# Phrases that mean danger on their own.
EMERGENCY_STRONG = [
    "smell gas", "smell of gas", "smells like gas", "gas leak", "gas smell", "smelling gas", "rotten egg",
    "smoke", "burning smell", "carbon monoxide", "co detector", "sparking", "sparks",
    "flooding", "pouring", "leaking through", "water is leaking from the",
]
# An outage plus a vulnerable person or extreme weather also counts as an emergency.
OUTAGE = ["no heat", "without heat", "no cooling", "no air", " died", "stopped working", "not working at all"]
VULNERABLE = ["elderly", "infant", "newborn", "baby", "young kids", "small children", "oxygen", "medical", "pregnant", "degrees out"]

HIGH_KEYWORDS = ["asap", "as soon as possible", "urgent", "today", "tomorrow", "day or two", "no heat", "no cooling", "stopped", "won't", "shuts off", "shutting itself off"]
LOW_KEYWORDS = ["tune-up", "tune up", "maintenance", "quote", "pricing", "flexible", "whenever", "annual", "next month", "looking into", "interested in"]


def _pad(text: str) -> str:
    return f" {text.lower()} "


def detect_emergency(text: str) -> bool:
    t = _pad(text)
    if any(k in t for k in EMERGENCY_STRONG):
        return True
    return any(k in t for k in OUTAGE) and any(k in t for k in VULNERABLE)


def _availability(text: str) -> str | None:
    t = text.lower()
    if "weekend" in t:
        return "Weekends"
    if "evening" in t or "after 5" in t:
        return "Evenings after 5pm"
    if "morning" in t:
        return "Mornings"
    if "afternoon" in t:
        return "Afternoons"
    if any(k in t for k in ("flexible", "any day", "anytime", "any time")):
        return "Flexible"
    return None


def _city(text: str) -> str | None:
    for city in CITIES:
        if re.search(rf"\b{re.escape(city)}\b", text, re.IGNORECASE):
            return city
    return None


def rule_qualify(message: str) -> Qualification:
    t = _pad(message)
    best, best_score = "other", 0
    for service, words in SERVICE_KEYWORDS.items():
        score = sum(1 for w in words if w in t)
        if score > best_score:
            best, best_score = service, score

    emergency = detect_emergency(message)
    if emergency:
        urgency = "emergency"
    elif any(k in t for k in HIGH_KEYWORDS):
        urgency = "high"
    elif any(k in t for k in LOW_KEYWORDS):
        urgency = "low"
    else:
        urgency = "normal"
    return Qualification(
        service_type=best,  # type: ignore[arg-type]
        urgency=urgency,  # type: ignore[arg-type]
        is_emergency=emergency,
        city=_city(message),
        availability=_availability(message),
        source="rules",
    )


# ---------------------------------------------------------------- Gemini

PROMPT = """You triage inquiries for an HVAC company. Read the customer message and return JSON.

service_type: ac_repair, furnace_repair, system_install, maintenance, duct_cleaning, thermostat, air_quality, or other.
urgency: emergency (gas smell, smoke, flooding, carbon monoxide, or no heat/cooling with a vulnerable person or dangerous weather),
high (system down, wants service within a day or two), normal, or low (maintenance or price shopping).
is_emergency: true only for urgency emergency.
city: the city the customer mentions, or null.
availability: a short phrase about when they are free, or null.

Customer message:
{message}"""

RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "service_type": {"type": "STRING", "enum": list(SERVICE_TYPES)},
        "urgency": {"type": "STRING", "enum": ["emergency", "high", "normal", "low"]},
        "is_emergency": {"type": "BOOLEAN"},
        "city": {"type": "STRING", "nullable": True},
        "availability": {"type": "STRING", "nullable": True},
    },
    "required": ["service_type", "urgency", "is_emergency"],
}


def gemini_qualify(message: str, client: httpx.Client | None = None) -> Qualification:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": PROMPT.format(message=message)}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
            "temperature": 0,
        },
    }
    headers = {"x-goog-api-key": settings.gemini_api_key}
    own_client = client is None
    client = client or httpx.Client(timeout=settings.llm_timeout_seconds)
    try:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        return Qualification(**json.loads(text), source="gemini")
    finally:
        if own_client:
            client.close()


# ---------------------------------------------------------------- public entry point

def qualify(message: str, client: httpx.Client | None = None) -> Qualification:
    rules = rule_qualify(message)
    if not settings.gemini_api_key:
        return rules
    try:
        result = gemini_qualify(message, client)
    except (httpx.HTTPError, KeyError, IndexError, ValueError, ValidationError) as exc:
        log.warning("Gemini qualification failed (%s); using rules", exc)
        return rules

    # Safety net: never let the LLM downgrade something the rules call an emergency.
    if rules.is_emergency and not result.is_emergency:
        result.is_emergency = True
        result.urgency = "emergency"
        result.source = "gemini+rules"
    # Keep the two emergency fields consistent.
    if result.is_emergency:
        result.urgency = "emergency"
    elif result.urgency == "emergency":
        result.is_emergency = True
    result.availability = result.availability or rules.availability
    result.city = result.city or rules.city
    return result
