import uuid


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_leads_require_auth(client):
    assert client.get("/api/leads").status_code == 401
    assert client.get("/api/dashboard/summary").status_code == 401


def test_signup_and_login_flow(client):
    unique = uuid.uuid4().hex[:8]  # the users table survives seed --reset, so keep the email unique per run
    body = {"email": f"New.Person.{unique}@example.com", "full_name": "New Person", "password": "a-long-password"}
    r = client.post("/api/auth/signup", json=body)
    assert r.status_code == 201
    assert r.json()["user"]["role"] == "user"  # the demo admin was seeded first
    assert client.post("/api/auth/signup", json=body).status_code == 409  # duplicate email
    assert client.post("/api/auth/login", json={"email": body["email"], "password": "wrong-password"}).status_code == 401
    ok = client.post("/api/auth/login", json={"email": body["email"], "password": body["password"]})
    assert ok.status_code == 200
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {ok.json()['access_token']}"})
    assert me.json()["email"] == body["email"].lower()


def test_short_password_rejected(client):
    r = client.post("/api/auth/signup", json={"email": "x@example.com", "full_name": "X", "password": "short"})
    assert r.status_code == 422


def test_list_and_filter_leads(client, auth_headers):
    page = client.get("/api/leads?limit=100", headers=auth_headers).json()
    assert page["total"] >= 50
    assert len(page["items"]) == page["total"]
    emergencies = client.get("/api/leads?emergency=true", headers=auth_headers).json()
    assert emergencies["total"] >= 1
    assert all(item["is_emergency"] for item in emergencies["items"])
    by_status = client.get("/api/leads?status=estimate_sent", headers=auth_headers).json()
    assert all(item["status"] == "estimate_sent" for item in by_status["items"])


def test_search_by_name(client, auth_headers):
    first = client.get("/api/leads?limit=1", headers=auth_headers).json()["items"][0]
    hits = client.get(f"/api/leads?q={first['contact']['last_name']}", headers=auth_headers).json()
    assert any(item["id"] == first["id"] for item in hits["items"])


def test_lead_detail_has_timeline(client, auth_headers):
    items = client.get("/api/leads?status=completed&limit=1", headers=auth_headers).json()["items"]
    detail = client.get(f"/api/leads/{items[0]['id']}", headers=auth_headers).json()
    assert detail["activities"]
    assert client.get("/api/leads/999999", headers=auth_headers).status_code == 404


def test_no_duplicate_contacts(client, auth_headers):
    items = client.get("/api/leads?limit=100", headers=auth_headers).json()["items"]
    emails = [i["contact"]["email"] for i in items if i["contact"]["email"]]
    phones = [i["contact"]["phone"] for i in items]
    assert len(emails) == len(set(emails))
    assert len(phones) == len(set(phones))
    assert all("555" in p for p in phones)  # fictional numbers only


def test_dashboard_summary(client, auth_headers):
    s = client.get("/api/dashboard/summary?days=365", headers=auth_headers).json()
    assert s["total_leads"] >= 50
    assert 0 <= s["conversion_rate"] <= 1
    assert s["open_estimates"] == s["by_status"].get("estimate_sent", 0)
    assert len(s["weekly"]) == 8
    assert sum(s["by_source"].values()) == s["total_leads"]
