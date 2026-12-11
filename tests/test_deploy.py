"""The Deploy tab's API, the app manifest, and the Pi-side renderer, with
GitHub and Docker stubbed out."""
import importlib.util
import json
import pathlib

import pytest

import app.github as github
import app.routes.deploy as deploy
from app.stack_manifest import ManifestError, name_problem, parse

ROOT = pathlib.Path(__file__).resolve().parent.parent

GOOD_MANIFEST = 'title = "Situation"\ndescription = "World news"\nicon = "icon.svg"\n[env]\nNTFY_TOPIC = "${NTFY_TOPIC}"\n'


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(deploy, "STATE_DIR", tmp_path)
    monkeypatch.setattr(github, "_cache", {})
    (tmp_path / "status.json").write_text(json.dumps(
        {"dashboard": {"state": "live", "sha": "abc1234", "at": "2026-10-19T03:22:11+00:00"}}))
    repos = [
        {"repo": "ego-alt/situation", "name": "situation", "description": "World news", "branch": "main",
         "pushed_at": "2026-10-19T10:00:00Z", "private": False},
        {"repo": "ego-alt/half-done", "name": "half-done", "description": "", "branch": "main",
         "pushed_at": "2026-10-18T10:00:00Z", "private": False},
        {"repo": "ego-alt/library", "name": "library", "description": "", "branch": "master",
         "pushed_at": None, "private": False},
    ]
    monkeypatch.setattr(deploy, "owner_repos", lambda: repos)
    files = {
        ("ego-alt/situation", "Dockerfile"): "FROM python:3.11-slim",
        ("ego-alt/situation", "homestack.toml"): GOOD_MANIFEST,
        ("ego-alt/situation", ".github/workflows/ci.yml"): "name: CI",
        ("ego-alt/situation", "icon.svg"): '<svg viewBox="0 0 24 24"></svg>',
        ("ego-alt/half-done", "Dockerfile"): "FROM node:22",
    }
    monkeypatch.setattr(github, "raw", lambda repo, branch, path: (200, files[(repo, path)])
                        if (repo, path) in files else (404, ""))
    monkeypatch.setattr(github, "latest_commit", lambda repo, branch: {
        "sha": "def5678", "message": "small/fix", "at": "2026-10-19T10:00:00Z", "ci": "passed"})
    import app.docker_control as dc
    monkeypatch.setattr(dc, "get_containers", lambda: [{"name": "dashboard", "state": "up", "status": "running"}])
    return tmp_path


def _admin(client, make_user):
    make_user(username="admin", is_admin=True)
    assert client.post("/login", data={"username": "admin", "password": "hunter2-secret"}).status_code == 200
    return client


def test_admins_only(client, make_user, state):
    make_user(username="bob")
    client.post("/login", data={"username": "bob", "password": "hunter2-secret"})
    assert client.get("/deploy/apps").status_code == 403


def test_lists_the_stack_without_waiting_for_github(client, make_user, state, monkeypatch):
    """The list is the Pi's view and comes straight back; GitHub's side comes from /apps/latest."""
    def no_github(*_):
        raise AssertionError("the list mustn't ask GitHub")
    monkeypatch.setattr(github, "latest_commit", no_github)
    apps = _admin(client, make_user).get("/deploy/apps").json()["apps"]
    assert [a["name"] for a in apps] == ["dashboard", "mcp", "library", "calendar", "tapes"]
    dash = apps[0]
    assert dash["pi"]["sha"] == "abc1234" and dash["latest"] is None
    assert dash["container"]["state"] == "up" and dash["queued"] is False


def test_latest_asks_github_about_every_repo_at_once(client, make_user, state, monkeypatch):
    import threading
    import time
    lock, running, peak = threading.Lock(), [0], [0]

    def slow(repo, branch):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.2)
        with lock:
            running[0] -= 1
        return {"sha": "def5678", "message": f"{repo}@{branch}", "at": None, "ci": "passed"}
    monkeypatch.setattr(github, "latest_commit", slow)
    c = _admin(client, make_user)
    started = time.monotonic()
    latest = c.get("/deploy/apps/latest").json()["latest"]
    assert set(latest) == {"dashboard", "mcp", "library", "calendar", "tapes"}
    assert latest["mcp"]["message"] == latest["dashboard"]["message"]       # one repo, asked once
    assert peak[0] >= 4 and time.monotonic() - started < 0.6                 # 4 repos side by side, not 0.8 s in a row


def test_a_cached_latest_shows_in_the_list(client, make_user, state, monkeypatch):
    monkeypatch.setattr(github, "_cache", {"commit:ego-alt/dashboard:master": (github.time.monotonic(), {"sha": "f00d"})})
    apps = _admin(client, make_user).get("/deploy/apps").json()["apps"]
    assert apps[0]["latest"] == {"sha": "f00d"} and apps[2]["latest"] is None


def test_repos_on_offer_exclude_the_stack(client, make_user, state):
    body = _admin(client, make_user).get("/deploy/repos").json()
    assert [r["name"] for r in body["repos"]] == ["situation", "half-done"] and body["private_hidden"] is True


def test_checklist(client, make_user, state):
    c = _admin(client, make_user)
    ready = c.get("/deploy/repos/situation/check").json()
    assert ready["ok"] and ready["manifest"]["title"] == "Situation" and ready["manifest"]["port"] == 8000
    assert "Icon (icon.svg)" in {x["label"] for x in ready["checks"]}
    half = c.get("/deploy/repos/half-done/check").json()
    assert not half["ok"]
    missing = {x["label"] for x in half["checks"] if not x["ok"]}
    assert missing == {"homestack.toml", "CI workflow (.github/workflows/ci.yml)"}


def test_add_deploy_and_remove(client, make_user, state):
    c = _admin(client, make_user)
    assert c.post("/deploy/apps", json={"name": "half-done"}).status_code == 400   # not ready
    r = c.post("/deploy/apps", json={"name": "situation"})
    assert r.status_code == 201
    entry = json.loads((state / "apps" / "situation.json").read_text())
    assert entry["repo"] == "ego-alt/situation" and entry["title"] == "Situation" and entry["added_by"] == "admin"
    assert (state / "requests" / "situation").exists()                             # deploys at once
    assert "situation" in [a["name"] for a in c.get("/deploy/apps").json()["apps"]]
    assert "situation" not in [r["name"] for r in c.get("/deploy/repos").json()["repos"]]

    (state / "requests" / "situation").unlink()
    assert c.post("/deploy/apps/mcp/deploy").status_code == 202
    assert (state / "requests" / "mcp").exists()                                   # mcp is started again on its own

    assert c.delete("/deploy/apps/library").status_code == 404                     # core apps stay
    assert c.delete("/deploy/apps/situation").status_code == 200
    assert not (state / "apps" / "situation.json").exists() and (state / "requests" / "situation").exists()


def test_log_tail(client, make_user, state):
    (state / "logs").mkdir()
    (state / "logs" / "tapes.log").write_text("\n".join(f"line {i}" for i in range(500)))
    lines = _admin(client, make_user).get("/deploy/apps/tapes/log?tail=3").json()["lines"]
    assert lines == ["line 497", "line 498", "line 499"]


def test_manifest_rules():
    m = parse(GOOD_MANIFEST)
    assert (m["port"], m["health"], m["data"], m["env"]) == (8000, "/healthz", None, {"NTFY_TOPIC": "${NTFY_TOPIC}"})
    for bad in ('description = "no title"', 'title = "x"\nport = 70000', 'title = "x"\nhealth = "healthz"', 'title = "x"\nglance = "glance"',
                'title = "x"\ndata = "relative"', 'title = "x"\nicon = "globe"', 'title = "x"\naccent = "gold"', 'title = "x"\naccent = "#1a2030"', 'title = "x"\nicon = "../x.svg"', 'title = "x"\n[env]\nlower = "1"', "not toml ["):
        with pytest.raises(ManifestError):
            parse(bad)
    assert parse('title = "x"\naccent = "#FFB020"')["accent"] == "#ffb020"
    assert name_problem("situation") is None
    assert name_problem("library") and name_problem("Bad_Name") and name_problem("login")


# ---------- the Pi-side renderer ----------

def _renderer():
    spec = importlib.util.spec_from_file_location("stack_render", ROOT / "scripts" / "stack_render.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_render_compose_and_routes(tmp_path):
    r = _renderer()
    stack, state_dir = tmp_path / "stack", tmp_path / "state"
    (stack / "situation").mkdir(parents=True)
    (stack / "situation" / "homestack.toml").write_text('title = "Situation"\nport = 5000\ndata = "/app/instance"\nicon = "icon.svg"\naccent = "#ffb020"\nglance = "/glance"\n')
    (stack / "situation" / "icon.svg").write_text('<svg viewBox="0 0 24 24"><circle r="9"/></svg>')
    (state_dir / "apps").mkdir(parents=True)
    (state_dir / "apps" / "situation.json").write_text(json.dumps({"name": "situation", "repo": "ego-alt/situation"}))
    (state_dir / "apps" / "broken.json").write_text("{not json")

    assert r.render(state_dir, stack) is True
    compose = (state_dir / "generated" / "compose.apps.yml").read_text()
    assert f'build: "{stack / "situation"}"' in compose and 'APPLICATION_ROOT: "/situation"' in compose
    assert f'"{stack / "situation" / "instance"}:/app/instance"' in compose and '"5000"' in compose
    assert 'homehub.accent: "#ffb020"' in compose
    assert 'homehub.glance: "http://situation:5000/glance"' in compose            # asked on the compose network
    assert 'INTERNAL_AUTH_SECRET: "${INTERNAL_AUTH_SECRET:-}"' in compose          # read from the Pi's .env
    route = (state_dir / "generated" / "nginx" / "situation.locations").read_text()
    assert "set                $app_situation http://situation:5000;" in route and "auth_request" in route
    assert "proxy_set_header   X-Internal-Auth $internal_auth;" in route           # with who you are
    assert (state_dir / "generated" / "icons" / "situation.svg").read_text().startswith("<svg")
    assert r.render(state_dir, stack) is False                       # nothing changed: no nginx reload

    (state_dir / "apps" / "situation.json").unlink()                 # removed in the Deploy tab
    assert r.render(state_dir, stack) is True
    assert not list((state_dir / "generated" / "nginx").glob("*.locations"))
    assert not list((state_dir / "generated" / "icons").glob("*.svg"))
    assert "services: {}" in (state_dir / "generated" / "compose.apps.yml").read_text()


def test_an_app_without_a_manifest_gets_no_route_yet(tmp_path):
    r = _renderer()
    (tmp_path / "state" / "apps").mkdir(parents=True)
    (tmp_path / "state" / "apps" / "new.json").write_text(json.dumps({"name": "new-app", "repo": "ego-alt/new-app"}))
    r.render(tmp_path / "state", tmp_path / "stack")                 # not cloned yet
    assert not list((tmp_path / "state" / "generated" / "nginx").glob("*.locations"))


def test_github_trouble_is_said_not_hidden(client, make_user, state, monkeypatch):
    monkeypatch.undo()                                       # the real owner_repos, with GitHub refusing
    monkeypatch.setattr(deploy, "STATE_DIR", state)
    monkeypatch.setattr(github, "_cache", {})
    monkeypatch.setattr(github, "get", lambda url, api=True, timeout=10: (403, b""))
    r = _admin(client, make_user).get("/deploy/repos")
    assert r.status_code == 502 and "rate limit" in r.json()["detail"]
    monkeypatch.setattr(github, "_cache", {})
    monkeypatch.setattr(github, "get", lambda url, api=True, timeout=10: (401, b""))
    assert "expired" in client.get("/deploy/repos").json()["detail"]


def test_running_is_what_the_pi_has_checked_out(client, make_user, state):
    data = json.loads((state / "status.json").read_text())
    data["_heads"] = {"dashboard": "abc1234", "library": "0ff1ce0"}
    (state / "status.json").write_text(json.dumps(data))
    apps = {a["name"]: a for a in _admin(client, make_user).get("/deploy/apps").json()["apps"]}
    assert apps["dashboard"]["running"] == "abc1234" and apps["dashboard"]["pi"]["state"] == "live"
    assert apps["library"]["running"] == "0ff1ce0" and apps["library"]["pi"] is None
    assert apps["mcp"]["running"] == "abc1234"                              # mcp runs the dashboard's commit


def test_the_pis_state_comes_through_as_it_is(client, make_user, state):
    """A rollback records the bad commit while the good one stays checked out:
    the row must still say rolled back, not "new commit on its way"."""
    (state / "status.json").write_text(json.dumps({
        "library": {"state": "rolled-back", "sha": "bad0000", "at": "2026-11-08T04:00:00+00:00"},
        "_heads": {"library": "good000"}}))
    lib = next(a for a in _admin(client, make_user).get("/deploy/apps").json()["apps"] if a["name"] == "library")
    assert lib["running"] == "good000"
    assert lib["pi"] == {"state": "rolled-back", "sha": "bad0000", "at": "2026-11-08T04:00:00+00:00"}


def test_an_added_app_brings_its_own_icon(client, make_user, state, monkeypatch):
    import app.services as services
    monkeypatch.setattr(services, "ICON_DIR", state / "icons")
    (state / "icons").mkdir()
    (state / "icons" / "situation.svg").write_text('<svg viewBox="0 0 24 24"></svg>')
    monkeypatch.setattr(services, "list_service_candidates", lambda: [
        {"name": n, "status": "running", "state": "up", "labels": {"homehub.enable": "true", "homehub.route": f"/{n}/"}}
        for n in ("situation", "library")])
    c = _admin(client, make_user)
    tiles = {s["slug"]: s for s in c.get("/services").json()}
    assert tiles["situation"]["icon_url"] == "/services/situation/icon.svg" and tiles["library"]["icon_url"] is None
    r = c.get("/services/situation/icon.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert "sandbox" in r.headers["content-security-policy"]
    assert c.get("/services/library/icon.svg").status_code == 404
    assert c.get("/services/..%2Fstatus/icon.svg").status_code == 404


def test_private_repos_need_the_dashboards_token(client, make_user, state, monkeypatch):
    repos = deploy.owner_repos()
    repos[0]["private"] = True
    c = _admin(client, make_user)
    r = c.post("/deploy/apps", json={"name": "situation"})
    assert r.status_code == 400 and "DEPLOY_GITHUB_TOKEN" in r.json()["detail"]
    monkeypatch.setattr(github, "TOKEN", "github_pat_test")
    assert c.post("/deploy/apps", json={"name": "situation"}).status_code == 201


def test_with_a_token_files_come_through_the_api(monkeypatch):
    calls = []
    monkeypatch.setattr(github, "TOKEN", "github_pat_test")
    monkeypatch.setattr(github, "get", lambda url, **kw: calls.append((url, kw)) or (200, b"title = 'x'"))
    assert github.raw("ego-alt/situation", "main", "homestack.toml") == (200, "title = 'x'")
    assert calls[0][0] == "https://api.github.com/repos/ego-alt/situation/contents/homestack.toml?ref=main"
    assert calls[0][1]["accept"] == "application/vnd.github.raw"


def test_every_route_that_says_who_you_are_sends_the_secret_too():
    """An app trusts X-Forwarded-User only with X-Internal-Auth (docs/APPS.md, the contract), so
    a route that passes one on without the other would sign everyone out of that app."""
    conf = (ROOT / "nginx" / "conf.d" / "home.conf").read_text()
    blocks = conf.split("location ")[1:]
    named = [b for b in blocks if "X-Forwarded-User $user;" in b]
    assert len(named) >= 3 and all("X-Internal-Auth $internal_auth;" in b for b in named)
    assert "include /etc/nginx/internal/*.conf;" in conf
    template = (ROOT / "nginx" / "templates" / "internal-auth.conf.template").read_text()
    assert '"${INTERNAL_AUTH_SECRET}"' in template and "$internal_auth" in template
