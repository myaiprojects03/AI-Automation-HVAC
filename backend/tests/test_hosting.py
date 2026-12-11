"""Phase 8: settings, access limits and the scheduler endpoint used when hosted."""
import pytest
from pydantic import ValidationError
from sqlalchemy import delete

from app import jobs
from app.config import Settings, settings
from app.db import SessionLocal, engine, engine_options, try_advisory_lock
from app.models import RateHit, User
from app.services import calendar

HOSTED = {
    "vercel": True,
    "secret_key": "x" * 40,
    "database_url": "postgresql://u:p@db.example.com/hvac",
    "public_base_url": "https://dashboard.example.com",
}


def make(**values):
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize("given", ["postgres://u:p@h/db", "postgresql://u:p@h/db", "postgresql+psycopg://u:p@h/db"])
def test_postgres_addresses_use_the_installed_driver(given):
    assert make(database_url=given).database_url == "postgresql+psycopg://u:p@h/db"


def test_hosted_defaults_are_closed_and_limited(monkeypatch):
    for name in ("INLINE_PERIODIC", "SIGNUP_ENABLED", "RATE_LIMITS_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    hosted = make(**HOSTED)
    assert (hosted.signup_enabled, hosted.rate_limits_enabled, hosted.inline_periodic) == (False, True, False)
    local = make(vercel=False)
    assert (local.signup_enabled, local.rate_limits_enabled) == (True, False)


@pytest.mark.parametrize(
    "bad",
    [{"secret_key": "short"}, {"database_url": "sqlite:///./dev.db"}, {"public_base_url": "http://localhost:5173"}],
)
def test_hosted_refuses_unsafe_settings(bad):
    with pytest.raises(ValidationError):
        make(**{**HOSTED, **bad})


def test_hosted_database_leaves_pooling_to_the_provider():
    options = engine_options("postgresql+psycopg://u:p@h/db", hosted=True)
    assert options["connect_args"] == {"prepare_threshold": None}
    assert options["poolclass"].__name__ == "NullPool"


def test_lock_is_exclusive_on_postgres(client):
    with try_advisory_lock(4242) as first, try_advisory_lock(4242) as second:
        assert first is True
        assert second is (engine.dialect.name != "postgresql")
    with try_advisory_lock(4242) as again:  # released afterwards
        assert again is True


def test_signup_can_be_closed(client, monkeypatch):
    monkeypatch.setattr(settings, "signup_enabled", False)
    assert client.get("/api/auth/config").json() == {"signup_enabled": False}
    r = client.post("/api/auth/signup", json={"full_name": "Nora Hale", "email": "nora.hale@example.com", "password": "dummy-pass-123"})
    assert r.status_code == 403
    with SessionLocal() as db:
        assert db.query(User).filter_by(email="nora.hale@example.com").count() == 0


def test_repeated_logins_are_limited(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limits_enabled", True)
    body = {"email": "nobody@example.com", "password": "wrong-password"}
    try:
        codes = [client.post("/api/auth/login", json=body).status_code for _ in range(11)]
        assert codes == [401] * 10 + [429]
        # A forged header doesn't buy a fresh allowance when we are not behind Vercel.
        assert client.post("/api/auth/login", json=body, headers={"x-forwarded-for": "203.0.113.9"}).status_code == 429
        monkeypatch.setattr(settings, "vercel", True)  # behind Vercel the header is the visitor's address
        assert client.post("/api/auth/login", json=body, headers={"x-forwarded-for": "203.0.113.9"}).status_code == 401
    finally:
        with SessionLocal() as db:
            db.execute(delete(RateHit))
            db.commit()


def test_cron_is_off_without_a_secret(client, monkeypatch):
    monkeypatch.setattr(settings, "cron_secret", "")
    assert client.post("/api/cron/run").status_code == 404


def test_cron_runs_the_timed_jobs_for_the_right_secret(client, monkeypatch):
    calls = []
    monkeypatch.setattr(settings, "cron_secret", "test-cron-secret")
    monkeypatch.setattr(jobs, "periodic", lambda: calls.append(1) or [])
    assert client.post("/api/cron/run").status_code == 401
    assert client.post("/api/cron/run", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert not calls
    assert client.post("/api/cron/run", headers={"Authorization": "Bearer test-cron-secret"}).json() == {"status": "ok"}
    assert calls == [1]


def test_cron_reports_a_failed_job(client, monkeypatch):
    monkeypatch.setattr(settings, "cron_secret", "test-cron-secret")
    monkeypatch.setattr(jobs, "send_reminders", lambda: 1 / 0)
    r = client.post("/api/cron/run", headers={"Authorization": "Bearer test-cron-secret"})
    assert r.status_code == 500 and "Timed jobs failed" in r.json()["detail"]


def test_google_key_can_come_from_a_setting(monkeypatch):
    monkeypatch.setattr(settings, "google_service_account_file", "")
    monkeypatch.setattr(settings, "google_service_account_json", '{"type": "service_account"}')
    monkeypatch.setattr(settings, "google_calendar_id", "demo@group.calendar.google.com")
    assert calendar.google_is_configured()
