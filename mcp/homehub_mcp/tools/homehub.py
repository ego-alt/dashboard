"""The stack itself: is everything up, what's deployed, did last night's backup
run, how loaded is the Pi. Read-only and admin-only (the dashboard's /stack/status)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from mcp.server.mcpserver import MCPServer

from ..common import READ, Deps, current_user

# What deploy.sh records, in words.
DEPLOY = {
    "live": "deployed", "deploying": "deploying now", "failed": "deploy FAILED", "ci-failed": "CI FAILED, not deployed",
    "waiting-for-ci": "waiting for CI", "no-ci": "no CI run, not deployed", "rolled-back": "ROLLED BACK after a failed start",
    "rollback-failed": "ROLLBACK FAILED",
}
BACKUP = {"healthy": "ok", "running": "running now", "interrupted": "INTERRUPTED", "failed": "FAILED", "stale": "STALE (no recent run)"}


def _ago(stamp: str | None) -> str:
    if not stamp:
        return "?"
    try:
        then = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return stamp
    hours = (datetime.now(UTC) - then).total_seconds() / 3600
    return f"{hours:.0f}h ago" if hours < 48 else f"{hours / 24:.0f}d ago"


def _app(a: dict[str, Any], uptime: dict[str, float | None]) -> str:
    name = a.get("title") or a["name"]
    if a.get("kind") == "phone":
        r = a.get("release")
        return f"{name} (phone app): " + (f"release {r['version_name']}, published {_ago(r['published_at'])}" if r else "no release yet")
    c = a.get("container") or {}
    parts = [c.get("state") or "no container"]
    pi = a.get("pi") or {}
    if pi.get("state"):
        parts.append(f"{DEPLOY.get(pi['state'], pi['state'])} {str(pi.get('sha') or '')[:7]} {_ago(pi.get('at'))}".strip())
    latest = (a.get("latest") or {}).get("sha")
    if latest and pi.get("sha") and not latest.startswith(str(pi["sha"])[:7]):
        parts.append(f"GitHub has newer {latest[:7]}")
    if a.get("queued"):
        parts.append("deploy queued")
    pct = uptime.get(a.get("container_name") or a["name"])
    if pct is not None and pct < 100:
        parts.append(f"up {pct:g}% of the last 24h")
    return f"{name}: " + ", ".join(parts)


def status(data: dict[str, Any]) -> str:
    uptime = data.get("uptime_24h") or {}
    lines = ["Apps:"] + ["  " + _app(a, uptime) for a in data["apps"]]
    b = data.get("backup") or {}
    if not b.get("available"):
        lines.append("Backup: no run recorded yet.")
    else:
        line = f"Backup: {BACKUP.get(b.get('state'), b.get('state'))}, last finished {_ago(b.get('finished_at'))}"
        if b.get("snapshot_count") is not None:
            line += f", {b['snapshot_count']} snapshots"
        if b.get("error"):
            line += f". Error: {b['error']}"
        lines.append(line)
    s = data.get("system") or {}
    pi = [f"CPU {s.get('cpu_percent', 0):.0f}%", f"memory {s.get('memory_percent', 0):.0f}%", f"SD card {s.get('disk_percent') or 0:.0f}% full"]
    if s.get("data_disk_percent") is not None:
        pi.append(f"media disk {s['data_disk_percent']:.0f}% full")
    if s.get("cpu_temp_c") is not None:
        pi.append(f"{s['cpu_temp_c']:.0f}°C")
    lines.append("Pi: " + ", ".join(pi))
    if data.get("github_problem"):
        lines.append(f"(GitHub: {data['github_problem']})")
    return "\n".join(lines)


def register(server: MCPServer, deps: Deps) -> None:
    @server.tool(
        name="homehub_status",
        annotations=READ,
        description=(
            "How the home stack itself is doing: each app's container and what's deployed (and "
            "whether GitHub has something newer), uptime over the last 24 hours, the last backup, "
            "and the Pi's CPU, memory, disks and temperature. Admins only."
        ),
    )
    async def homehub_status() -> str:
        return status(await deps.backend.request("dashboard", "GET", "/stack/status", user=current_user()))
