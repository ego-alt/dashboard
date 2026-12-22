"""The stack status summary: admins only, by session, API token or the MCP
container's internal secret; and it reads, so tokens reaching it doesn't widen
what they can change."""
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def quiet_stack(monkeypatch):
    """No Docker, GitHub or status files in tests: each part answers something small."""
    monkeypatch.setattr("app.routes.deploy.list_apps", lambda _: {"apps": [{"name": "library", "pi": {"state": "live", "sha": "abc1234", "at": "x"}}], "github_problem": None})
    monkeypatch.setattr("app.routes.backups.backup_status_endpoint", lambda _: {"available": True, "state": "healthy"})
    monkeypatch.setattr("app.routes.status.get_system_stats", lambda: {"cpu_percent": 3.0})


def _login(client, username, password="hunter2-secret"):
    assert client.post("/login", data={"username": username, "password": password}).status_code == 200


def _bare():
    from app.main import app
    return TestClient(app)


def test_admin_session_gets_the_summary(client, make_user, quiet_stack):
    make_user(username="admin", is_admin=True)
    _login(client, "admin")
    body = client.get("/stack/status").json()
    assert body["apps"][0]["pi"]["state"] == "live" and body["backup"]["state"] == "healthy"
    assert body["apps"][0]["container_name"] == "library"
    assert body["system"] == {"cpu_percent": 3.0} and body["uptime_24h"] == {}


def test_an_admins_api_token_reads_it_but_still_controls_nothing(client, make_user, quiet_stack):
    make_user(username="admin", is_admin=True)
    _login(client, "admin")
    token = client.post("/auth/tokens", data={"name": "local model"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert _bare().get("/stack/status", headers=headers).status_code == 200
    assert _bare().get("/containers", headers=headers).status_code == 401
    assert _bare().get("/backups/status", headers=headers).status_code == 401


def test_non_admins_and_strangers_are_refused(client, make_user, quiet_stack):
    assert _bare().get("/stack/status").status_code == 401
    make_user(username="bob")
    _login(client, "bob")
    assert client.get("/stack/status").status_code == 403


def test_the_mcp_container_vouches_with_the_internal_secret(client, make_user, quiet_stack, monkeypatch):
    make_user(username="admin", is_admin=True)
    make_user(username="bob")
    def as_(user, secret):
        return _bare().get("/stack/status", headers={"X-Internal-Auth": secret, "X-Forwarded-User": user}).status_code

    assert as_("admin", "s3cret") == 401, "no secret configured: the headers mean nothing"
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", "s3cret")
    assert as_("admin", "s3cret") == 200
    assert as_("admin", "wrong") == 401
    assert as_("bob", "s3cret") == 403
    assert as_("nobody", "s3cret") == 401
