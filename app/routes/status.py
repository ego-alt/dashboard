"""One read-only summary of the stack for assistants (the MCP server's
homehub_status): whether each app is up, what's deployed, the last backup and
the Pi's load.

Unlike the rest of the dashboard, this also answers an admin's API token (the
local model in stdio mode) and the MCP container, which proves itself with
X-Internal-Auth as the apps' callers do. That's safe because it only reads,
changes nothing, and carries no logs."""
import hmac
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session as DbSession

from app.auth import current_user_cookie_or_token
from app.db import get_db
from app.models import User
from app.system_stats import get_system_stats
from app.uptime import uptime_summary

router = APIRouter(tags=["status"])


def status_reader(request: Request, db: DbSession = Depends(get_db)) -> User:
    user = current_user_cookie_or_token(request, db)
    secret = os.environ.get("INTERNAL_AUTH_SECRET", "")
    if user is None and secret and hmac.compare_digest(request.headers.get("x-internal-auth", ""), secret):
        name = request.headers.get("x-forwarded-user", "")
        user = db.query(User).filter(User.username == name).first() if name else None
    if user is None:
        raise HTTPException(status_code=401, detail="not authenticated")
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    return user


@router.get("/stack/status")
def stack_status(_: User = Depends(status_reader), db: DbSession = Depends(get_db)):
    from app.routes.backups import backup_status_endpoint
    from app.routes.deploy import CORE, list_apps

    apps = list_apps(None)
    uptime = uptime_summary(db, days=1)["services"]
    containers = {a["name"]: a["container"] for a in CORE}
    return {
        "apps": [{**a, "container_name": containers.get(a["name"], a["name"])} for a in apps["apps"]],
        "github_problem": apps["github_problem"],
        # Per container (Tapes runs as "music"): % of the last 24 hours it was up.
        "uptime_24h": {name: entry["pct"] for name, entry in sorted(uptime.items())},
        "backup": backup_status_endpoint(None),
        "system": get_system_stats(),
    }
