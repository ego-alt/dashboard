#!/usr/bin/env python3
"""Reports this device to the home dashboard every minute: its CPU, memory and
disk, whether its services answer, and the calls its model server took.

One file, standard library only (Python 3.9+), for macOS and Linux. Get the
install command from the dashboard: Monitor → Devices → Add a device.

    reporter.py install --url https://<dashboard> [--service NAME=URL ...] [--splash DIR]
    reporter.py start       start it at boot (the end of install, on its own; asks for your password)
    reporter.py once        send one report now
    reporter.py run         report every minute (what the installed service does)

`install` asks for the device's key, keeps it in ~/.config/home-reporter/ and
sets up a service that starts at boot. It also keeps the dashboard's
certificate, and from then on talks to nothing that shows another one.

--splash is the folder with Splash's `api-key`; its calls are read from its log.
"""
import argparse
import getpass
import json
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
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
MAC = platform.system() == "Darwin"
MB = 1024 * 1024
GB = MB * 1024
SPLASH_URL = "http://127.0.0.1:8000"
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


def service_state(url):
    """Up if it answers at all (a sign-in page counts), degraded on a server error."""
    try:
        with urllib.request.urlopen(url, timeout=5):
            return "up"
    except urllib.error.HTTPError as e:
        return "degraded" if e.code >= 500 else "up"
    except (OSError, ValueError):
        return "down"


# ---------- the model server's calls ----------

def read_calls(log, state, now):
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

def build(config, state, now):
    report = {
        "metrics": metrics(),
        "services": [{"name": n, "state": service_state(u)} for n, u in config.get("services", {}).items()],
        "models": [],
        "usage": [],
    }
    if config.get("splash"):
        model = splash_model(config["splash"])
        if model:
            state["model"] = model
        try:
            read_calls(SPLASH_LOG, state, now)
        except OSError as e:
            print(f"can't read Splash's log: {e}", file=sys.stderr)
        if state.get("model"):
            report["models"] = [{"name": state["model"], "state": "up" if model else "down",
                                 "tokens_per_second": state.get("tokens_per_second")}]
            report["usage"] = [
                dict(zip(("model", "hour", "calls", "input", "cached", "output"), (state["model"], h, *state["hours"][h])))
                for h in state.get("unsent", [])
            ]
    return report


def send(config, report):
    context = ssl.create_default_context(cafile=str(CERT)) if CERT.exists() else ssl.create_default_context()
    if CERT.exists():
        context.check_hostname = False
    request = urllib.request.Request(
        config["url"].rstrip("/") + "/devices/report", data=json.dumps(report).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {config['key']}"})
    with urllib.request.urlopen(request, timeout=15, context=context) as r:
        return json.load(r)


def report_once():
    """Send one report. Hours whose counts got through are only sent again once they change."""
    config = json.loads(CONFIG.read_text())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = datetime.now(timezone.utc)
    report = build(config, state, now)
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
    while True:
        started = time.monotonic()
        try:
            report_once()
        except Exception as e:  # noqa: BLE001
            print(f"{datetime.now():%F %T} report failed: {e}", file=sys.stderr, flush=True)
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
    if args.splash:
        services.setdefault("splash", SPLASH_URL + "/health")
    key = os.environ.get("HOME_REPORTER_KEY") or getpass.getpass("This device's key: ")
    FOLDER.mkdir(parents=True, exist_ok=True)
    FOLDER.chmod(0o700)
    where = urlparse(args.url)
    if where.scheme == "https":
        CERT.write_text(ssl.get_server_certificate((where.hostname, where.port or 443)))
    CONFIG.touch(mode=0o600)
    CONFIG.write_text(json.dumps({"url": args.url, "key": key.strip(), "services": services,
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("install")
    setup.add_argument("--url", required=True)
    setup.add_argument("--service", action="append", default=[], metavar="NAME=URL")
    setup.add_argument("--splash", metavar="DIR")
    setup.add_argument("--no-service", action="store_true", help="set it up and send one report, but don't keep it running")
    commands.add_parser("start")
    commands.add_parser("once")
    commands.add_parser("run")
    args = parser.parse_args()
    if args.command == "install":
        install(args)
    elif args.command == "start":
        start()
    elif args.command == "once":
        report_once()
    else:
        run()


if __name__ == "__main__":
    main()
