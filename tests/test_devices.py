"""Devices that report themselves: their keys, their reports, and the model
calls the reporter counts from Splash's log."""

import json
import os
from datetime import datetime, timedelta, timezone

from app import device_reporter as reporter
from app.models import Device, UptimeHour

METRICS = {"cpu_percent": 12.5, "memory_used": 28000, "memory_total": 32768, "disk_used": 145, "disk_total": 228}


def _admin(client, make_user):
    make_user("root", is_admin=True)
    client.post("/login", data={"username": "root", "password": "hunter2-secret"})


def _add(client, name="Mac mini"):
    return client.post("/devices", json={"name": name}).json()


def _report(client, key, **more):
    client.cookies.clear()
    return client.post("/devices/report", json={"metrics": METRICS, **more},
                       headers={"Authorization": f"Bearer {key}"})


def _usage(hour, calls=1):
    return {"model": "qwen", "hour": hour.isoformat(), "calls": calls, "input": 100, "cached": 80, "output": 10}


def test_only_an_admin_sees_or_adds_devices(client, make_user):
    make_user("bob")
    client.post("/login", data={"username": "bob", "password": "hunter2-secret"})
    assert client.get("/devices").status_code == 403
    assert client.post("/devices", json={"name": "x"}).status_code == 403
    assert client.get("/models/usage").status_code == 403


def test_a_device_reports_with_its_own_key(client, make_user, TestSession):
    _admin(client, make_user)
    added = _add(client)
    assert client.post("/devices", json={"name": "Mac mini"}).status_code == 409
    assert client.get("/devices").json()[0]["online"] is False
    assert _report(client, "wrong").status_code == 401
    assert _report(client, added["key"], services=[{"name": "splash", "state": "up"}]).status_code == 200
    headers = {"Authorization": f"Bearer {added['key']}"}
    assert client.get("/devices", headers=headers).status_code == 401
    assert client.get("/auth/verify", headers=headers).status_code == 401
    db = TestSession()
    assert added["key"] not in db.query(Device).one().key_hash
    assert db.query(UptimeHour).one().name == "Mac mini/splash"

    client.post("/login", data={"username": "root", "password": "hunter2-secret"})
    device = client.get("/devices").json()[0]
    assert device["online"] and device["metrics"]["memory_total"] == 32768
    assert device["services"] == [{"name": "splash", "state": "up"}]


def test_a_quiet_device_goes_offline(client, make_user, TestSession):
    _admin(client, make_user)
    _report(client, _add(client)["key"])
    db = TestSession()
    db.query(Device).one().last_seen = datetime.now(timezone.utc) - timedelta(minutes=4)
    db.commit()
    client.post("/login", data={"username": "root", "password": "hunter2-secret"})
    assert client.get("/devices").json()[0]["online"] is False


def test_usage_adds_up_by_local_day_and_can_be_sent_twice(client, make_user):
    _admin(client, make_user)
    one, two = _add(client, "a")["key"], _add(client, "b")["key"]
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    _report(client, one, usage=[_usage(now, 2)])
    _report(client, one, usage=[_usage(now, 3)])
    _report(client, two, usage=[_usage(now, 4), _usage(now - timedelta(days=1), 5)])
    client.post("/login", data={"username": "root", "password": "hunter2-secret"})
    body = client.get("/models/usage?days=3").json()
    assert [d["calls"] for d in body["days"]] == [0, 5, 7]
    assert body["days"][2]["input"] == 200
    assert {p["id"] for p in body["prices"]} == {"sonnet", "opus", "haiku"}


def test_removing_a_device_takes_its_history(client, make_user, TestSession):
    _admin(client, make_user)
    added = _add(client)
    _report(client, added["key"], services=[{"name": "splash", "state": "up"}], usage=[_usage(datetime.now(timezone.utc))])
    client.post("/login", data={"username": "root", "password": "hunter2-secret"})
    assert client.delete(f"/devices/{added['id']}").status_code == 200
    assert client.get("/devices").json() == []
    assert sum(d["calls"] for d in client.get("/models/usage").json()["days"]) == 0
    assert TestSession().query(UptimeHour).count() == 0
    assert _report(client, added["key"]).status_code == 401


def _log(path, text, changed):
    path.write_text(text)
    os.utime(path, (changed.timestamp(), changed.timestamp()))


def test_calls_are_dated_back_from_the_logs_last_change(tmp_path):
    log, state = tmp_path / "splash.log", {}
    end = datetime(2026, 12, 24, 0, 30).astimezone()
    done = "Done · request 1 · input 1,180 · cached 512 · deduplicated 480 · output 140 · TTFT 0.5s · 88.8 tok/s"
    _log(log, f"Downloading\n22:41:03 Loading\n23:59:59 {done}\n10:00:01 {done}\n10:00:00 x\n"
              f"00:10:00 Done · request 3 · input 20 · output 5 · TTFT 1s\n00:20:00 half a li", end)
    reporter.read_calls(log, state, end)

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
    reporter.read_calls(log, state, later)
    assert state["hours"][hour(24, 0)] == [2, 1200, 512, 145]
    assert state["unsent"] == [hour(24, 0)]


def test_a_report_that_fails_is_sent_again(tmp_path, monkeypatch):
    for name in ("CONFIG", "STATE"):
        monkeypatch.setattr(reporter, name, tmp_path / name)
    reporter.CONFIG.write_text(json.dumps({"url": "https://x", "key": "k"}))
    hours = {"2026-12-24T00:00:00+00:00": [1, 2, 3, 4]}
    reporter.STATE.write_text(json.dumps({"hours": hours, "unsent": list(hours), "model": "qwen"}))
    sent = []

    def build(config, state, now):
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


def test_the_reporter_is_served_as_it_is(client):
    assert client.get("/devices/reporter.py").text.startswith("#!/usr/bin/env python3")


def test_apps_report_their_own_calls(client, make_user, monkeypatch):
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", "s3cret")
    _admin(client, make_user)
    key = _add(client)["key"]
    client.cookies.clear()
    call = {"app": "library", "input": 100, "cached": 80, "output": 10}
    assert client.post("/models/calls", json=call).status_code == 401
    assert client.post("/models/calls", json=call, headers={"X-Internal-Auth": "no"}).status_code == 401
    for _ in range(2):
        assert client.post("/models/calls", json=call, headers={"X-Internal-Auth": "s3cret"}).status_code == 200
    device = {"Authorization": f"Bearer {key}"}
    assert client.post("/models/calls", json={**call, "app": "dadiao"}, headers=device).status_code == 200
    client.post("/login", data={"username": "root", "password": "hunter2-secret"})
    apps = {a["app"]: a for a in client.get("/models/usage").json()["apps"]}
    assert apps["library"] == {"app": "library", "calls": 2, "input": 200, "cached": 160, "output": 20}
    assert apps["dadiao"]["calls"] == 1
