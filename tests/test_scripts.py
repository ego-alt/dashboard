"""The Python that runs on the Pi, and the settings only read there."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import ci
import pytest
import stack_manifest
import stack_render

ROOT = Path(__file__).resolve().parent.parent
MANIFESTS = json.loads((ROOT / "tests/manifests.json").read_text())


def test_a_commit_passes_ci_by_the_shared_rule():
    for case in json.loads((ROOT / "tests/ci.json").read_text()):
        assert ci.result(case["runs"]) == case["result"], case


def test_the_deploy_script_runs_ci_on_githubs_answer():
    answer = json.dumps({"workflow_runs": [{"status": "completed", "conclusion": "success"}]})
    command = [sys.executable, "-I", str(ROOT / "scripts/ci.py")]
    assert subprocess.run(command, input=answer, capture_output=True, text=True, check=True).stdout.strip() == "passed"
    assert "$COMPOSE_DIR/scripts/ci.py" in (ROOT / "scripts/deploy.sh").read_text()


@pytest.mark.parametrize("case", MANIFESTS["manifests"], ids=lambda c: c["toml"])
def test_manifests_follow_the_shared_rule(case):
    if "reads" in case:
        assert stack_manifest.parse(case["toml"]) == case["reads"]
    else:
        with pytest.raises(stack_manifest.ManifestError):
            stack_manifest.parse(case["toml"])


def test_names_follow_the_shared_rule():
    for name, good in MANIFESTS["names"].items():
        assert (stack_manifest.name_problem(name) is None) == good, name


def test_render_compose_and_routes(tmp_path):
    stack, state_dir = tmp_path / "stack", tmp_path / "state"
    (stack / "situation").mkdir(parents=True)
    (stack / "situation" / "homestack.toml").write_text('title = "Situation"\nport = 5000\ndata = "/app/instance"\nicon = "icon.svg"\naccent = "#ffb020"\nmemory = 768\n')
    (stack / "situation" / "icon.svg").write_text('<svg viewBox="0 0 24 24"><circle r="9"/></svg>')
    (state_dir / "apps").mkdir(parents=True)
    (state_dir / "apps" / "situation.json").write_text(json.dumps({"name": "situation", "repo": "ego-alt/situation"}))
    (state_dir / "apps" / "broken.json").write_text("{not json")

    assert stack_render.render(state_dir, stack) is True
    compose = (state_dir / "generated" / "compose.apps.yml").read_text()
    assert f'build: "{stack / "situation"}"' in compose and 'APPLICATION_ROOT: "/situation"' in compose
    assert f'"{stack / "situation" / "instance"}:/app/instance"' in compose and '"5000"' in compose
    assert 'homehub.accent: "#ffb020"' in compose
    assert "mem_limit: 768m" in compose
    assert 'INTERNAL_AUTH_SECRET: "${INTERNAL_AUTH_SECRET:-}"' in compose          # read from the Pi's .env
    assert 'DASHBOARD_URL: "http://dashboard:8000"' in compose
    route = (state_dir / "generated" / "nginx" / "situation.locations").read_text()
    assert "set                $app_situation http://situation:5000;" in route and "auth_request" in route
    assert "proxy_set_header   X-Internal-Auth $internal_auth;" in route           # with who you are
    assert (state_dir / "generated" / "icons" / "situation.svg").read_text().startswith("<svg")
    assert stack_render.render(state_dir, stack) is False                       # nothing changed: no nginx reload

    (state_dir / "apps" / "situation.json").unlink()                 # removed in the Deploy tab
    assert stack_render.render(state_dir, stack) is True
    assert not list((state_dir / "generated" / "nginx").glob("*.locations"))
    assert not list((state_dir / "generated" / "icons").glob("*.svg"))
    assert "services: {}" in (state_dir / "generated" / "compose.apps.yml").read_text()


def test_signed_files_come_straight_from_the_folder(tmp_path):
    """A file the app signed is sent by nginx from the shared folder, with no sign-in, and
    only on a signature made with the stack's secret."""
    routes = stack_render.nginx_locations(
        "tapes", stack_manifest.parse('title = "Tapes"\npath = "music"\nfolders = ["music"]\nfiles = ["music"]'))
    block = routes.split("location ^~ /music/files/music/ {", 1)[1].split("\n}", 1)[0]
    assert "alias              /data/music/;" in block
    assert 'secure_link_md5    "$uri $arg_v $internal_auth";' in block
    assert "return 403;" in block and "auth_request" not in block
    assert "files/" not in stack_render.nginx_locations("situation", stack_manifest.parse('title = "Situation"'))


def test_an_app_runs_only_where_its_folders_are(tmp_path, capsys):
    stack, state_dir = tmp_path / "stack", tmp_path / "state"
    (state_dir / "apps").mkdir(parents=True)
    (stack / "dashboard").mkdir(parents=True)
    for name, extra in {"tapes": 'path = "music"\nfolders = ["music"]', "films": 'folders = ["films"]'}.items():
        (stack / name).mkdir()
        (stack / name / "homestack.toml").write_text(f'title = "{name}"\ndata = "/app/instance"\n{extra}\n')
        (state_dir / "apps" / f"{name}.json").write_text(json.dumps({"name": name, "repo": f"ego-alt/{name}"}))
    (stack / "dashboard" / ".env").write_text("SECRET=x\nFOLDER_MUSIC=/mnt/tapes\nFOLDER_BOOKS=\n")

    stack_render.render(state_dir, stack)
    compose = (state_dir / "generated" / "compose.apps.yml").read_text()
    assert '"/mnt/tapes:/data/music"' in compose and "films" not in compose
    assert 'homehub.route: "/music/"' in compose and 'APPLICATION_ROOT: "/music"' in compose
    assert f'path: "{stack / "tapes" / ".env"}"' in compose and "required: false" in compose
    assert [p.name for p in (state_dir / "generated" / "nginx").iterdir()] == ["tapes.locations"]
    route = (state_dir / "generated" / "nginx" / "tapes.locations").read_text()
    assert "location /music/ {" in route and "location = /music/healthz {" in route and "http://tapes:8000;" in route
    assert json.loads((state_dir / "generated" / "folders.json").read_text()) == ["music"]
    assert "films needs folders this device doesn't have: films" in capsys.readouterr().err


def test_folder_prints_the_device_setting(tmp_path, capsys, monkeypatch):
    (tmp_path / "dashboard").mkdir()
    (tmp_path / "dashboard" / ".env").write_text('FOLDER_BOOKS="/mnt/backup/books"\nFOLDER_MUSIC=\n')
    monkeypatch.setattr(stack_render, "STACK_DIR", tmp_path)
    assert stack_render.main(["stack_render.py", "folder", "books"]) == 0
    assert capsys.readouterr().out.strip() == "/mnt/backup/books"
    assert stack_render.main(["stack_render.py", "folder", "music"]) == 0
    assert capsys.readouterr().out.strip() == ""


def test_an_app_without_a_manifest_gets_no_route_yet(tmp_path):
    (tmp_path / "state" / "apps").mkdir(parents=True)
    (tmp_path / "state" / "apps" / "new.json").write_text(json.dumps({"name": "new-app", "repo": "ego-alt/new-app"}))
    stack_render.render(tmp_path / "state", tmp_path / "stack")                 # not cloned yet
    assert not list((tmp_path / "state" / "generated" / "nginx").glob("*.locations"))


def test_every_route_that_says_who_you_are_sends_the_secret_too():
    """An app trusts X-Forwarded-User only with X-Internal-Auth (docs/APPS.md, the contract), so
    a route that passes one on without the other would sign everyone out of that app."""
    conf = (ROOT / "nginx" / "conf.d" / "home.conf").read_text()
    routes = conf + stack_render.nginx_locations("situation", stack_manifest.parse('title = "Situation"'))
    named = [b for b in routes.split("location ")[1:] if "X-Forwarded-User $user;" in b]
    assert len(named) == 1 and all("X-Internal-Auth $internal_auth;" in b for b in named)
    assert "include /etc/nginx/internal/*.conf;" in conf
    template = (ROOT / "nginx" / "templates" / "internal-auth.conf.template").read_text()
    assert '"${INTERNAL_AUTH_SECRET}"' in template and "$internal_auth" in template


def test_new_settings_restart_searxng():
    checksum = hashlib.sha256((ROOT / "searxng/settings.yml").read_bytes()).hexdigest()[:12]
    assert f'settings: "{checksum}"' in (ROOT / "docker-compose.yml").read_text(), f'set the label to "{checksum}"'
