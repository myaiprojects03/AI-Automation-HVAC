import json

import httpx
import pytest

from app.config import settings
from app.demo_data import EMERGENCIES, SERVICES
from app.services.qualification import detect_emergency, qualify, rule_qualify


def test_rules_flag_every_seeded_emergency():
    for _, message in EMERGENCIES:
        q = rule_qualify(message)
        assert q.is_emergency and q.urgency == "emergency", message


def test_rules_do_not_flag_ordinary_requests_as_emergencies():
    for service, (messages, _) in SERVICES.items():
        for message in messages:
            assert not detect_emergency(message), f"false emergency for {service}: {message}"


def test_a_gas_furnace_is_not_a_gas_leak():
    assert not detect_emergency("Please tune up my gas furnace before winter.")


def test_rules_pick_the_right_service():
    wrong = []
    for service, (messages, _) in SERVICES.items():
        for message in messages:
            got = rule_qualify(message).service_type
            if got != service:
                wrong.append((service, got, message))
    assert not wrong, wrong


def test_rules_read_availability_and_city():
    q = rule_qualify("We're in Lakewood and only free on weekends.")
    assert q.availability == "Weekends" and q.city == "Lakewood"


# ---- Gemini, with the HTTP layer mocked ----

def gemini_client(payload: dict | None = None, status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "test-key"
        if status != 200:
            return httpx.Response(status, json={"error": "boom"})
        body = {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
        return httpx.Response(200, json=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")


def test_no_key_means_rules_only():
    assert qualify("My AC is broken").source == "rules"


def test_gemini_result_is_used(with_key):
    client = gemini_client({"service_type": "heating_oops_not_valid", "urgency": "high", "is_emergency": False})
    # An invalid enum from the model must not crash: we fall back to rules.
    assert qualify("My furnace won't start", client).source == "rules"

    client = gemini_client(
        {"service_type": "furnace_repair", "urgency": "high", "is_emergency": False, "city": "Aurora", "availability": "Mornings"}
    )
    q = qualify("My furnace won't start", client)
    assert (q.source, q.service_type, q.urgency, q.city, q.availability) == ("gemini", "furnace_repair", "high", "Aurora", "Mornings")


def test_rules_override_an_llm_that_misses_an_emergency(with_key):
    client = gemini_client({"service_type": "furnace_repair", "urgency": "normal", "is_emergency": False})
    q = qualify("I smell gas by the furnace", client)
    assert q.is_emergency and q.urgency == "emergency" and q.source == "gemini+rules"


def test_llm_failure_falls_back_to_rules(with_key):
    q = qualify("I smell gas by the furnace", gemini_client(status=500))
    assert q.source == "rules" and q.is_emergency
