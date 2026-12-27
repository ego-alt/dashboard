#!/usr/bin/env python3
"""Reports this device to the home dashboard every minute: its CPU, memory and
disk, whether its apps answer, and the calls its model server took. On a Mac it
also reads their logs, restarts and updates them when the dashboard asks, and
sends their data to be backed up.

One file, standard library only (Python 3.9+), for macOS and Linux. Get the
install command from the dashboard: Monitor → Devices → Add a device.

    reporter.py install --url https://<dashboard> [--app DIR ...] [--service NAME=URL ...] [--splash DIR]
    reporter.py start       start it at boot (the end of install, on its own; asks for your password)
    reporter.py once        send one report now
    reporter.py run         report every minute (what the installed service does)
    reporter.py apply [DIR ...]   on a Mac: add these apps, and set up every app that has a `run`
                                  as a service that starts at boot (asks for your password)

`install` asks for the device's key, keeps it in ~/.config/home-reporter/ and
sets up a service that starts at boot. It also keeps the dashboard's
certificate, and from then on talks to nothing that shows another one.

--app is the folder of an app with a homestack.toml (see the dashboard's docs/APPS.md):
only what that file names can be read, restarted, updated or backed up. The dashboard
never connects here: the reporter asks it for work. --service only watches an address.

--splash is the folder with Splash's `api-key`; its calls are read from its log.

`apply` makes each app's launchd service from its homestack.toml (`service`, `run`, `port`,
`log`), so no app keeps a launchd file of its own. One whose file hasn't changed is left running.
"""
import argparse
import ctypes
import getpass
import json
import os
import platform
import plistlib
import re
import shlex
import shutil
import signal
import sqlite3
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

HOME = Path.home()
FOLDER = Path(os.environ.get("HOME_REPORTER_DIR", HOME / ".config" / "home-reporter"))
CONFIG, STATE, CERT = FOLDER / "config.json", FOLDER / "state.json", FOLDER / "dashboard.pem"
LABEL = "local.home-reporter"
EVERY = 60
BACKUP_EVERY = 6 * 3600
LOG_LINES, LOG_BYTES = 200, 200_000
HEALTH_BYTES = 65_536
MAC = platform.system() == "Darwin"
MB = 1024 * 1024
GB = MB * 1024
SPLASH_URL = "http://127.0.0.1:8000"
SERVICE_PATH = "{home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
SPLASH_LOG = HOME / "Library/Logs/splash/splash.log"
CLOCK = re.compile(r"(\d\d):(\d\d):(\d\d) ")
DONE = re.compile(r"Done · request \d+ · input ([\d,]+)(?: · cached ([\d,]+))?.*? · output ([\d,]+)")
SPEED = re.compile(r"([\d.]+) tok/s")


def _run(*command):
    return subprocess.run(command, capture_output=True, text=True, timeout=10).stdout


# ---------- the device ----------

def _linux_cpu_times():
    fields = [int(x) for x in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
    return sum(fields), fields[3] + fields[4]


def cpu_percent():
    if MAC:
        used = sum(float(x) for x in _run("ps", "-A", "-o", "%cpu=").split())
        return round(min(100.0, used / (os.cpu_count() or 1)), 1)
    total, idle = _linux_cpu_times()
    time.sleep(1)
    total2, idle2 = _linux_cpu_times()
    return round(100 * (1 - (idle2 - idle) / max(1, total2 - total)), 1)


def memory_mb():
    """(used, total) in MB."""
    if MAC:
        text = _run("vm_stat")
        size = int(re.search(r"page size of (\d+)", text)[1])
        pages = {k: int(v) for k, v in re.findall(r"^(.+?):\s+(\d+)\.", text, re.M)}
        used = sum(pages.get(k, 0) for k in ("Pages active", "Pages wired down", "Pages occupied by compressor"))
        return used * size / MB, int(_run("sysctl", "-n", "hw.memsize")) / MB
    info = {k: int(v) for k, v in re.findall(r"^(\w+):\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M)}
    return (info["MemTotal"] - info["MemAvailable"]) / 1024, info["MemTotal"] / 1024


def temperature():
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


def metrics():
    used, total = memory_mb()
    disk = shutil.disk_usage("/")
    return {
        "cpu_percent": cpu_percent(),
        "memory_used": round(used),
        "memory_total": round(total),
        "disk_used": round((disk.total - disk.free) / GB, 1),
        "disk_total": round(disk.total / GB, 1),
        "cpu_temp_c": temperature(),
    }


def health(url):
    """(up if it answers at all (a sign-in page counts), degraded on a server error, or down; and its
    answer, when that's JSON)."""
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            try:
                return "up", json.loads(r.read(HEALTH_BYTES))
            except ValueError:
                return "up", None
    except urllib.error.HTTPError as e:
        return ("degraded" if e.code >= 500 else "up"), None
    except (OSError, ValueError):
        return "down", None


def service_state(url):
    return health(url)[0]


# ---------- the apps here ----------

class Refused(Exception):
    """Why something asked for can't be done, in words for the dashboard."""


def read_app(folder):
    """An app's homestack.toml. Python 3.9 can't read TOML, so it's one `name = "value"`
    or `name = ["a", "b"]` a line."""
    app = {"folder": Path(folder)}
    for line in (app["folder"] / "homestack.toml").read_text().splitlines():
        name, equals, value = line.partition("=")
        if equals and not name.lstrip().startswith("#"):
            app[name.strip()] = json.loads(value)
    if str(app.get("health", "")).startswith("/") and app.get("port"):
        app["health"] = f"http://127.0.0.1:{app['port']}{app['health']}"
    return app


def apps(config):
    found = []
    for folder in config.get("apps", []):
        try:
            app = read_app(folder)
            found.append({**app, "title": app["title"], "health": app["health"]})
        except (OSError, ValueError, KeyError) as e:
            print(f"can't read {folder}/homestack.toml: {e!r}", file=sys.stderr, flush=True)
    return found


def launchd(label):
    """(its pid or None, whether it's only started again after a crash)."""
    text = _run("launchctl", "print", f"system/{label}")
    pid = re.search(r"^\tpid = (\d+)", text, re.M)
    return int(pid[1]) if pid else None, "successful exit => 0" in text


def started(pid):
    text = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10,
                          env={**os.environ, "LC_ALL": "C"}).stdout
    try:
        return datetime.strptime(" ".join(text.split()), "%a %b %d %H:%M:%S %Y").astimezone()
    except ValueError:
        return None


def git(folder, *command):
    done = subprocess.run(["git", "-C", str(folder), *command], capture_output=True, text=True, timeout=40,
                          env={**os.environ, "HOME": str(HOME), "GIT_TERMINAL_PROMPT": "0"})
    if done.returncode:
        raise Refused((done.stderr.strip() or f"git {command[0]} failed")[-300:])
    return done.stdout.strip()


def commits(folder, since):
    """Where its code comes from, and the commit it was started on."""
    branch = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
    return {
        "repo": re.sub(r"^.*github\.com[:/]|\.git$", "", git(folder, "remote", "get-url", "origin")),
        "branch": branch,
        "running": git(folder, "rev-parse", f"HEAD@{{{since:%Y-%m-%d %H:%M:%S}}}" if since else "HEAD"),
        "unpushed": int(git(folder, "rev-list", "--count", f"origin/{branch}..HEAD")),
    }


def footprint(pid):
    """A process's memory in MB as Activity Monitor shows it. Unlike ps, it counts what the graphics chip holds."""
    usage = (ctypes.c_uint64 * 64)()
    failed = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage(pid, 2, ctypes.byref(usage))
    return 0 if failed else usage[9] / MB


def app_usage(pid):
    """(cpu %, memory MB) over the app's process and everything it started, or None when it isn't running."""
    kids, cpu = {}, {}
    for line in _run("ps", "-A", "-o", "pid=,ppid=,%cpu=").splitlines():
        p, parent, percent = line.split()
        kids.setdefault(int(parent), []).append(int(p))
        cpu[int(p)] = float(percent)
    if pid not in cpu:
        return None
    family = [pid]
    for p in family:
        family += kids.get(p, [])
    return round(sum(cpu[p] for p in family), 1), round(sum(map(footprint, family)), 1)


def app_report(app, state=None):
    report = {"name": app["title"], "state": state or service_state(app["health"]), "actions": ["logs"] if app.get("log") else []}
    if MAC and app.get("service"):
        pid, _ = launchd(app["service"])
        since = started(pid) if pid else None
        report["since"] = since and since.isoformat()
        report["actions"].append("restart")
        usage = app_usage(pid) if pid else None
        if usage:
            report["cpu_percent"], report["mem_used_mb"] = usage
        if (app["folder"] / ".git").exists():
            try:
                report.update(commits(app["folder"], since))
                report["actions"].append("deploy")
            except (Refused, OSError, ValueError, subprocess.SubprocessError) as e:
                print(f"{app['title']}: {e}", file=sys.stderr, flush=True)
    return report


def logs(app):
    with Path(app["log"]).expanduser().open("rb") as f:
        f.seek(max(0, f.seek(0, os.SEEK_END) - LOG_BYTES))
        return "\n".join(f.read().decode(errors="replace").splitlines()[-LOG_LINES:])


def restart(app):
    """launchd starts it again once it stops, which needs no password. One it only starts
    after a crash is killed, since a clean stop would leave it off."""
    old, after_crash = launchd(app["service"])
    if not old:
        raise Refused(f"{app['title']} isn't running, and starting it needs a password on the device.")
    os.kill(old, signal.SIGKILL if after_crash else signal.SIGTERM)
    for second in range(40):
        time.sleep(1)
        pid, _ = launchd(app["service"])
        if pid and pid != old and service_state(app["health"]) == "up":
            return "Restarted."
        if pid == old and second == 10:
            os.kill(old, signal.SIGKILL)
    if pid and pid != old:
        return "Restarted; it's still loading."
    raise Refused(f"{app['title']} stopped and hasn't started again.")


def deploy(app):
    """Its newest commit from GitHub. Work here that isn't pushed is never overwritten."""
    branch = git(app["folder"], "rev-parse", "--abbrev-ref", "HEAD")
    git(app["folder"], "fetch", "-q", "origin", branch)
    git(app["folder"], "merge", "-q", "--ff-only", f"origin/{branch}")
    return restart(app)


DO = {"logs": logs, "restart": restart, "deploy": deploy}


def answer(config, job):
    """Does what the dashboard asked, if the app's own file allows it."""
    app = next((a for a in apps(config) if a["title"] == job["app"]), None)
    if not app or job["verb"] not in app_report(app)["actions"]:
        return {"ok": False, "text": f"This device can't {job['verb']} {job['app']}."}
    try:
        return {"ok": True, "text": DO[job["verb"]](app)}
    except (Refused, OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "text": str(e)}


def work():
    """Asks for work and does it, one thing at a time. The dashboard holds each question a few seconds."""
    while True:
        try:
            config = json.loads(CONFIG.read_text())
            job = call(config, "GET", "/devices/work")
            if job:
                call(config, "POST", f"/devices/work/{job['id']}", json.dumps(answer(config, job)).encode())
                if job["verb"] != "logs":
                    report_once()
        except Exception as e:  # noqa: BLE001
            print(f"{datetime.now():%F %T} asking for work failed: {e}", file=sys.stderr, flush=True)
            time.sleep(15)


# ---------- their data ----------

def pack(app, to):
    """What the app's `backup` names, in one tar. Databases are copied as SQLite does it, and checked."""
    with tempfile.TemporaryDirectory() as folder, tarfile.open(to, "w") as tar:
        for path in sorted({p for pattern in app["backup"] for p in app["folder"].glob(pattern)}):
            name = path.relative_to(app["folder"])
            if path.suffix == ".db":
                copy = Path(folder) / "copy.db"
                copy.unlink(missing_ok=True)
                live, still = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=10), sqlite3.connect(copy)
                try:
                    live.backup(still)
                    if still.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise Refused(f"{path} is damaged; the last good copy is kept")
                finally:
                    live.close()
                    still.close()
                path = copy
            tar.add(path, arcname=str(name))


def back_up(config):
    for app in apps(config):
        if app.get("backup"):
            with tempfile.TemporaryDirectory() as folder:
                tar = Path(folder) / "data.tar"
                pack(app, tar)
                call(config, "PUT", f"/devices/backup/{app['folder'].name}", tar.read_bytes(), "application/x-tar")


# ---------- the model server's calls ----------

def read_calls(log, state):
    """Count the calls finished since the last read into `state["hours"]`, by UTC hour.

    The log has times but no dates. Its last line is about as old as the file's
    last change, so days are counted back from there, one at each midnight.
    """
    size = log.stat().st_size
    inode = log.stat().st_ino
    if state.get("inode") != inode or size < state.get("offset", 0):
        state.update(inode=inode, offset=0)
    changed = datetime.fromtimestamp(log.stat().st_mtime).astimezone()
    with log.open("rb") as f:
        f.seek(state["offset"])
        text = f.read(size - state["offset"])
    text = text[:text.rfind(b"\n") + 1]
    state["offset"] += len(text)
    calls, day, previous = [], 0, None
    for line in text.decode(errors="replace").splitlines():
        clock = CLOCK.match(line)
        if not clock:
            continue
        h, m, s = map(int, clock.groups())
        seconds = h * 3600 + m * 60 + s
        if previous is not None and seconds < previous - 300:
            day += 1
        previous = seconds
        done = DONE.search(line)
        if done:
            calls.append((day, h, [int((x or "0").replace(",", "")) for x in done.groups()]))
            speed = SPEED.search(line)
            if speed:
                state["tokens_per_second"] = float(speed[1])
    if previous is not None and previous > changed.hour * 3600 + changed.minute * 60 + changed.second + 300:
        changed -= timedelta(days=1)
    for d, h, (read, cached, written) in calls:
        local = datetime.combine(changed.date() - timedelta(days=day - d), datetime.min.time()).replace(hour=h)
        hour = local.astimezone(timezone.utc).replace(minute=0).isoformat()
        total = state.setdefault("hours", {}).setdefault(hour, [0, 0, 0, 0])
        for i, n in enumerate((1, read, cached, written)):
            total[i] += n
        if hour not in state.setdefault("unsent", []):
            state["unsent"].append(hour)


def served(answer):
    """The models an app's health answer lists, each with its state (up, idle or down) and the seconds its
    last answer took; None if it lists none."""
    try:
        return [{"name": str(m["name"]), "state": m["state"] if m["state"] in ("up", "idle", "down") else "down",
                 "seconds": m.get("seconds")} for m in answer["models"]]
    except (KeyError, TypeError):
        return None


def remembered(state, source, found):
    """The models a source serves now; while it's silent (None), those it served last, as down."""
    known = state.setdefault("served", {})
    if found is not None:
        known[source] = found
        return found
    return [{**m, "state": "down"} for m in known.get(source, [])]


def splash_model(folder):
    """The served model's name, or None when Splash isn't answering."""
    try:
        key = (Path(folder) / "api-key").read_text().strip()
        request = urllib.request.Request(SPLASH_URL + "/v1/models", headers={"x-api-key": key})
        with urllib.request.urlopen(request, timeout=5) as r:
            return json.load(r)["data"][0]["id"]
    except (OSError, ValueError, KeyError, IndexError):
        return None


# ---------- reporting ----------

def build(config, state):
    checked = [(a, *health(a["health"])) for a in apps(config)]
    report = {
        "metrics": metrics(),
        "services": [app_report(a, up) for a, up, _ in checked]
                    + [{"name": n, "state": service_state(u)} for n, u in config.get("services", {}).items()],
        "models": [],
        "usage": [],
    }
    if config.get("splash"):
        model = splash_model(config["splash"])
        if model:
            state["model"] = model
        try:
            read_calls(SPLASH_LOG, state)
        except OSError as e:
            print(f"can't read Splash's log: {e}", file=sys.stderr)
        report["models"] = remembered(state, "splash", model and [
            {"name": model, "state": "up", "tokens_per_second": state.get("tokens_per_second")}])
        if state.get("model"):
            report["usage"] = [
                dict(zip(("model", "hour", "calls", "input", "cached", "output"), (state["model"], h, *state["hours"][h])))
                for h in state.get("unsent", [])
            ]
    report["models"] += [m for a, _, answer in checked for m in remembered(state, a["title"], served(answer))]
    return report


def call(config, method, path, body=None, kind="application/json"):
    context = None
    if CERT.exists():
        context = ssl.create_default_context(cafile=str(CERT))
        context.check_hostname = False
    request = urllib.request.Request(
        config["url"].rstrip("/") + path, data=body, method=method,
        headers={"Content-Type": kind, "Authorization": f"Bearer {config['key']}"})
    with urllib.request.urlopen(request, timeout=30, context=context) as r:
        return json.load(r)


def send(config, report):
    return call(config, "POST", "/devices/report", json.dumps(report).encode())


REPORTING = threading.Lock()


def report_once():
    with REPORTING:
        _report_once()


def _report_once():
    """Send one report. Hours whose counts got through are only sent again once they change."""
    config = json.loads(CONFIG.read_text())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    report = build(config, state)
    try:
        send(config, report)
        if report["usage"]:
            state["unsent"] = []
            state["hours"] = dict(sorted(state["hours"].items())[-48:])
    finally:
        partial = STATE.with_suffix(".part")
        partial.write_text(json.dumps(state))
        partial.replace(STATE)


def run():
    threading.Thread(target=work, daemon=True).start()
    next_backup = 0
    while True:
        started = time.monotonic()
        try:
            report_once()
        except Exception as e:  # noqa: BLE001
            print(f"{datetime.now():%F %T} report failed: {e}", file=sys.stderr, flush=True)
        if time.time() >= next_backup:
            try:
                back_up(json.loads(CONFIG.read_text()))
                next_backup = time.time() + BACKUP_EVERY
            except Exception as e:  # noqa: BLE001
                print(f"{datetime.now():%F %T} backup failed: {e}", file=sys.stderr, flush=True)
                next_backup = time.time() + 600
        time.sleep(max(1, EVERY - (time.monotonic() - started)))


# ---------- installing ----------

def plist(python, script, user):
    log = FOLDER / "reporter.log"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>{LABEL}</string>
<key>UserName</key><string>{user}</string>
<key>ProgramArguments</key><array><string>{python}</string><string>{script}</string><string>run</string></array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
<key>ProcessType</key><string>Background</string>
<key>StandardOutPath</key><string>{log}</string>
<key>StandardErrorPath</key><string>{log}</string>
</dict></plist>
"""


def unit(python, script, user):
    return f"""[Unit]
Description=Reports this device to the home dashboard
After=network-online.target
Wants=network-online.target

[Service]
User={user}
ExecStart={python} {script} run
Restart=always

[Install]
WantedBy=multi-user.target
"""


def install(args):
    services = dict(s.split("=", 1) for s in args.service)
    key = os.environ.get("HOME_REPORTER_KEY") or getpass.getpass("This device's key: ")
    FOLDER.mkdir(parents=True, exist_ok=True)
    FOLDER.chmod(0o700)
    where = urlparse(args.url)
    if where.scheme == "https":
        CERT.write_text(ssl.get_server_certificate((where.hostname, where.port or 443)))
    CONFIG.touch(mode=0o600)
    CONFIG.write_text(json.dumps({"url": args.url, "key": key.strip(), "services": services,
                                  "apps": [str(Path(a).expanduser().resolve()) for a in args.app],
                                  "splash": str(Path(args.splash).expanduser().resolve()) if args.splash else None},
                                 indent=2, ensure_ascii=False))
    script = FOLDER / "reporter.py"
    if Path(__file__).resolve() != script.resolve():
        shutil.copyfile(__file__, script)
    report_once()
    print("The dashboard has this device's first report.")
    if not args.no_service:
        start()


def start():
    script = FOLDER / "reporter.py"
    python, user = os.path.realpath(sys.executable), getpass.getuser()
    if MAC:
        text, target = plist(python, script, user), f"/Library/LaunchDaemons/{LABEL}.plist"
        after = [["launchctl", "bootout", f"system/{LABEL}"], ["launchctl", "bootstrap", "system", target]]
    else:
        text, target = unit(python, script, user), "/etc/systemd/system/home-reporter.service"
        after = [["systemctl", "daemon-reload"], ["systemctl", "enable", "home-reporter"],
                 ["systemctl", "restart", "home-reporter"]]
    print("Starting it at boot needs your password.")
    subprocess.run(["sudo", "tee", target], input=text, text=True, stdout=subprocess.DEVNULL, check=True)
    for command in after:
        subprocess.run(["sudo", *command], check="bootout" not in command,
                       stderr=subprocess.DEVNULL if "bootout" in command else None)
    print("Done. It reports every minute from now on.")


def service_file(app, home=HOME, user=None):
    """The launchd file an app's homestack.toml describes: `run`, with `{port}` filled in and `PORT` set,
    in its folder, as this user, started at boot and again whenever it stops."""
    path = SERVICE_PATH.format(home=home)
    port = str(app.get("port", ""))
    command = [word.replace("{port}", port) for word in shlex.split(app["run"])]
    if "/" not in command[0]:
        command[0] = shutil.which(command[0], path=path) or command[0]
    elif not command[0].startswith("/"):
        command[0] = str(app["folder"] / command[0])
    log = str(Path(app["log"]).expanduser())
    env = {"HOME": str(home), "USER": user or getpass.getuser(), "PATH": path, "LANG": "en_US.UTF-8"}
    if port:
        env["PORT"] = port
    return plistlib.dumps({
        "Label": app["service"], "UserName": env["USER"], "ProgramArguments": command,
        "WorkingDirectory": str(app["folder"]), "EnvironmentVariables": env,
        "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10, "ProcessType": "Interactive",
        "StandardOutPath": log, "StandardErrorPath": log,
    })


def apply(folders):
    """Adds these apps to the config, then sets up every app with a `run` as a launchd service."""
    if not MAC:
        sys.exit("apply is for a Mac: on Linux, apps run in Docker")
    config = json.loads(CONFIG.read_text())
    for folder in folders:
        folder = str(Path(folder).expanduser().resolve())
        read_app(folder)
        if folder not in config["apps"]:
            config["apps"].append(folder)
    partial = CONFIG.with_suffix(".part")
    partial.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n")
    partial.chmod(0o600)
    partial.replace(CONFIG)
    for app in apps(config):
        if not app.get("run"):
            continue
        text, target = service_file(app), Path(f"/Library/LaunchDaemons/{app['service']}.plist")
        Path(app["log"]).expanduser().parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and _readable(target) == text:
            print(f"{app['title']}: unchanged")
            continue
        subprocess.run(["sudo", "tee", str(target)], input=text, stdout=subprocess.DEVNULL, check=True)
        subprocess.run(["sudo", "launchctl", "bootout", f"system/{app['service']}"], stderr=subprocess.DEVNULL, check=False)
        subprocess.run(["sudo", "launchctl", "bootstrap", "system", str(target)], check=True)
        print(f"{app['title']}: started")


def _readable(target):
    """A launchd file's bytes; root's files can only be read with sudo."""
    return subprocess.run(["sudo", "cat", str(target)], capture_output=True, check=False).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("install")
    setup.add_argument("--url", required=True)
    setup.add_argument("--service", action="append", default=[], metavar="NAME=URL")
    setup.add_argument("--app", action="append", default=[], metavar="DIR")
    setup.add_argument("--splash", metavar="DIR")
    setup.add_argument("--no-service", action="store_true", help="set it up and send one report, but don't keep it running")
    commands.add_parser("start")
    commands.add_parser("once")
    commands.add_parser("run")
    commands.add_parser("apply").add_argument("folders", nargs="*", metavar="DIR")
    args = parser.parse_args()
    if args.command == "install":
        install(args)
    elif args.command == "start":
        start()
    elif args.command == "once":
        report_once()
    elif args.command == "apply":
        apply(args.folders)
    else:
        run()


if __name__ == "__main__":
    main()
