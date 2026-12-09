import os
import tempfile
from pathlib import Path

# Must be set before the app is imported so it binds to a throwaway database.
# Set TEST_DATABASE_URL to run the suite against Postgres instead of SQLite.
_tmp = Path(tempfile.mkdtemp()) / "test.db"
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_tmp.as_posix()}"
os.environ["QUEUE_MODE"] = "inline"
os.environ["INLINE_PERIODIC"] = "false"  # no background timer thread: tests call the jobs themselves
os.environ["EMAIL_PROVIDER"] = "outbox"
os.environ["GEMINI_API_KEY"] = ""  # tests never call the real LLM
os.environ["CALENDAR_PROVIDER"] = "none"  # ...or write to the real Google Calendar
os.environ["CRM_PROVIDER"] = "none"  # ...or the real CRM
os.environ["FOLLOWUPS_ENABLED"] = "false"  # automatic follow-ups are switched on per test
os.environ["HUBSPOT_PRIVATE_APP_TOKEN"] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.seed import seed  # noqa: E402


@pytest.fixture(scope="session")
def client():
    seed(reset=True)  # runs the Alembic migrations first, so migrations are tested too
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def auth_headers(client):
    r = client.post("/api/auth/login", json={"email": "demo@example.com", "password": "demo-password-123"})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


_n = {"i": 0}


@pytest.fixture
def make_lead(client, auth_headers):
    """Factory: a fresh fictional lead (with email) pushed through the intake endpoint."""

    def factory(**overrides):
        _n["i"] += 1
        i = _n["i"]
        body = {
            "first_name": "Book", "last_name": f"Tester{i}", "email": f"book.tester{i}@example.com",
            "phone": f"720555{200 + i:04d}",  # 0200+ stays clear of the seed data (555-0100 to 0199)
            "address": "100 Test Street", "city": "Denver", "state": "CO", "zip_code": "80202",
            "message": "Our central air stopped cooling. We would like someone to come out.",
        }
        body.update(overrides)
        r = client.post("/api/leads", json=body, headers=auth_headers)
        assert r.status_code == 201, r.text
        return r.json()["lead"]

    return factory
