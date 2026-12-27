"""What a device's reporter counts from Splash's log, and what it sends again."""
import json
import os
import sqlite3
import subprocess
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import reporter


def _log(path, text, changed):
    path.write_text(text)
    os.utime(path, (changed.timestamp(), changed.timestamp()))


def test_calls_are_dated_back_from_the_logs_last_change(tmp_path):
    log, state = tmp_path / "splash.log", {}
    end = datetime(2026, 12, 24, 0, 30).astimezone()
    done = "Done · request 1 · input 1,180 · cached 512 · deduplicated 480 · output 140 · TTFT 0.5s · 88.8 tok/s"
    _log(log, f"Downloading\n22:41:03 Loading\n23:59:59 {done}\n10:00:01 {done}\n10:00:00 x\n"
              f"00:10:00 Done · request 3 · input 20 · output 5 · TTFT 1s\n00:20:00 half a li", end)
    reporter.read_calls(log, state)

    def hour(day, h):
        return datetime(2026, 12, day, h).astimezone(timezone.utc).isoformat()

    assert state["hours"] == {hour(22, 23): [1, 1180, 512, 140], hour(23, 10): [1, 1180, 512, 140],
                              hour(24, 0): [1, 20, 0, 5]}
    assert state["tokens_per_second"] == 88.8
    state["unsent"] = []
    with log.open("a") as f:
        f.write(f"ne\n00:40:00 {done}\n")
    later = end + timedelta(minutes=10)
    os.utime(log, (later.timestamp(), later.timestamp()))
    reporter.read_calls(log, state)
    assert state["hours"][hour(24, 0)] == [2, 1200, 512, 145]
    assert state["unsent"] == [hour(24, 0)]


def test_a_report_that_fails_is_sent_again(tmp_path, monkeypatch):
    for name in ("CONFIG", "STATE"):
        monkeypatch.setattr(reporter, name, tmp_path / name)
    reporter.CONFIG.write_text(json.dumps({"url": "https://x", "key": "k"}))
    hours = {"2026-12-24T00:00:00+00:00": [1, 2, 3, 4]}
    reporter.STATE.write_text(json.dumps({"hours": hours, "unsent": list(hours), "model": "qwen"}))
    sent = []

    def build(config, state):
        return {"usage": [{"hour": h} for h in state["unsent"]]}

    def fail(config, report):
        raise OSError("down")

    monkeypatch.setattr(reporter, "build", build)
    monkeypatch.setattr(reporter, "send", fail)
    try:
        reporter.report_once()
    except OSError:
        pass
    monkeypatch.setattr(reporter, "send", lambda config, report: sent.append(report))
    reporter.report_once()
    reporter.report_once()
    assert [len(r["usage"]) for r in sent] == [1, 0]


def _app(folder, extra=""):
    folder.mkdir(exist_ok=True)
    (folder / "homestack.toml").write_text(f'# How it runs\ntitle = "大鵰"\nhealth = "http://127.0.0.1:1"\n{extra}')
    return {"apps": [str(folder)]}


def test_only_what_an_apps_file_names_can_be_asked_for(tmp_path, capsys):
    log = tmp_path / "server.log"
    log.write_text("\n".join(str(n) for n in range(500)))
    config = _app(tmp_path / "dadiao", f'log = "{log}"\n')
    config["apps"].append(str(tmp_path / "missing"))
    assert reporter.answer(config, {"app": "大鵰", "verb": "logs"})["text"].splitlines()[-1] == "499"
    assert len(reporter.answer(config, {"app": "大鵰", "verb": "logs"})["text"].splitlines()) == reporter.LOG_LINES
    for app, verb in (("大鵰", "restart"), ("大鵰", "deploy"), ("大鵰", "run"), ("missing", "logs")):
        assert reporter.answer(config, {"app": app, "verb": verb})["ok"] is False
    assert "missing/homestack.toml" in capsys.readouterr().err


def test_an_apps_cpu_and_memory_are_the_sum_of_its_processes(monkeypatch):
    ps = "80924     1   12.5\n80930 80924    3.0\n99999     1    0.5\n"
    monkeypatch.setattr(reporter, "_run", lambda *command: ps)
    monkeypatch.setattr(reporter, "footprint", {80924: 500.0, 80930: 256.0}.get)
    assert reporter.app_usage(80924) == (15.5, 756.0)
    assert reporter.app_usage(12345) is None


@pytest.mark.skipif(not reporter.MAC, reason="reads macOS's own figure")
def test_memory_is_read_from_the_system():
    assert 1 < reporter.footprint(os.getpid()) < 2000
    assert reporter.footprint(2**30) == 0


def test_a_running_app_brings_its_own_cpu_and_memory(tmp_path, monkeypatch):
    config = _app(tmp_path / "dadiao", 'service = "local.dadiaochat"\n')
    app = reporter.apps(config)[0]
    monkeypatch.setattr(reporter, "MAC", True)
    monkeypatch.setattr(reporter, "service_state", lambda url: "up")
    monkeypatch.setattr(reporter, "started", lambda pid: None)
    monkeypatch.setattr(reporter, "_run", lambda *command: "4242 1 2.0\n")
    monkeypatch.setattr(reporter, "footprint", lambda pid: 1.0)
    monkeypatch.setattr(reporter, "launchd", lambda label: (4242, False))
    report = reporter.app_report(app)
    assert (report["cpu_percent"], report["mem_used_mb"]) == (2.0, 1.0)
    monkeypatch.setattr(reporter, "launchd", lambda label: (None, False))
    assert "cpu_percent" not in reporter.app_report(app)


def test_a_backup_holds_what_the_file_names_and_whole_databases(tmp_path):
    folder = tmp_path / "dadiao"
    config = _app(folder, 'backup = ["chats", "data/*.db"]\n')
    (folder / "chats").mkdir()
    (folder / "chats" / "a.json").write_text("{}")
    (folder / "data").mkdir()
    (folder / "data" / "key").write_text("secret")
    live = sqlite3.connect(folder / "data" / "tickets.db")
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("CREATE TABLE t (x)")
    live.execute("INSERT INTO t VALUES (7)")
    live.commit()
    reporter.pack(reporter.apps(config)[0], tmp_path / "open.tar")
    live.close()   # nobody has it open: its -wal and -shm files are gone
    reporter.pack(reporter.apps(config)[0], tmp_path / "out.tar")
    with tarfile.open(tmp_path / "out.tar") as tar:
        assert sorted(tar.getnames()) == ["chats", "chats/a.json", "data/tickets.db"]
        tar.extractall(tmp_path / "back")
    assert sqlite3.connect(tmp_path / "back/data/tickets.db").execute("SELECT x FROM t").fetchone() == (7,)


def test_deploying_never_overwrites_work_that_isnt_pushed(tmp_path, monkeypatch):
    def git(where, *command):
        subprocess.run(["git", "-C", str(where), "-c", "user.name=x", "-c", "user.email=x", *command], check=True, capture_output=True)

    origin, here = tmp_path / "origin", tmp_path / "here"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    git(origin, "commit", "-q", "--allow-empty", "-m", "one")
    git(tmp_path, "clone", "-q", str(origin), str(here))
    git(origin, "commit", "-q", "--allow-empty", "-m", "two")
    monkeypatch.setattr(reporter, "restart", lambda app: "Restarted.")
    app = {"title": "x", "folder": here}
    assert reporter.deploy(app) == "Restarted."
    assert reporter.commits(here, None)["unpushed"] == 0
    git(here, "commit", "-q", "--allow-empty", "-m", "mine")
    git(origin, "commit", "-q", "--allow-empty", "-m", "three")
    assert reporter.commits(here, None)["unpushed"] == 1
    try:
        reporter.deploy(app)
    except reporter.Refused as e:
        assert "fast-forward" in str(e)
    else:
        raise AssertionError("it merged")


def test_the_models_an_apps_health_lists_are_reported_and_go_down_when_it_is_silent(tmp_path, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Health(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = json.dumps({"models": [{"name": "qwen3-asr-1.7b", "state": "idle", "seconds": 1.2},
                                          {"name": "kokoro", "state": "loaded"}]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
    server = HTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(reporter, "metrics", dict)
    config = _app(tmp_path / "speech", f'health = "http://127.0.0.1:{server.server_port}/health"\n')
    state = {}
    assert reporter.build(config, state)["models"] == [{"name": "qwen3-asr-1.7b", "state": "idle", "seconds": 1.2},
                                                       {"name": "kokoro", "state": "down", "seconds": None}]
    server.shutdown()
    server.server_close()
    report = reporter.build(config, state)
    assert report["services"][0]["state"] == "down"
    assert report["models"] == [{"name": "qwen3-asr-1.7b", "state": "down", "seconds": 1.2},
                                {"name": "kokoro", "state": "down", "seconds": None}]


def test_an_apps_launchd_service_is_made_from_its_homestack_toml(tmp_path):
    import plistlib
    folder = tmp_path / "speech"
    _app(folder, 'service = "local.speech"\nrun = "uv run --frozen python -m speech --port {port}"\nport = 8001\n'
                 'health = "/health"\nlog = "~/Library/Logs/speech/server.log"\n')
    app = reporter.read_app(folder)
    assert app["health"] == "http://127.0.0.1:8001/health"
    made = plistlib.loads(reporter.service_file(app, home=Path("/Users/eg"), user="eg"))
    assert made["Label"] == "local.speech" and made["UserName"] == "eg" and made["WorkingDirectory"] == str(folder)
    assert made["ProgramArguments"][0].endswith("/uv") and made["ProgramArguments"][-1] == "8001"
    assert made["EnvironmentVariables"]["PORT"] == "8001" and made["EnvironmentVariables"]["HOME"] == "/Users/eg"
    assert made["StandardOutPath"] == str(Path("~/Library/Logs/speech/server.log").expanduser())
    app["run"] = "./serve.sh"
    assert plistlib.loads(reporter.service_file(app))["ProgramArguments"] == [str(folder / "serve.sh")]
