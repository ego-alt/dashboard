"""The other devices on the network, and what their models were asked.

Each device runs app/device_reporter.py, which posts a report every minute with
a key of its own. That key can do nothing else, and the dashboard never
connects to a device, so adding one changes nothing here."""
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session as DbSession

from app.auth import _hash_api_token, current_admin
from app.db import get_db
from app.models import AppHour, Device, ModelHour, UptimeHour, User
from app.uptime import record_sample

router = APIRouter(tags=["devices"])

REPORTER = Path(__file__).resolve().parent.parent / "device_reporter.py"
# Reports come every minute; this many without one and the device is offline.
OFFLINE_AFTER = timedelta(minutes=3)

#: Claude's list prices, in dollars per million tokens (platform.claude.com,
#: 2026-12-24). New input is priced as a 5-minute cache write.
PRICES = [
    {"id": "sonnet", "name": "Claude Sonnet 5.6", "input": 2.50, "cached": 0.10, "output": 10.0},
    {"id": "opus", "name": "Claude Opus 5.6", "input": 5.00, "cached": 0.20, "output": 20.0},
    {"id": "haiku", "name": "Claude Haiku 5.5", "input": 0.125, "cached": 0.01, "output": 0.50},
]


class NewDevice(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^[^/]+$")


class Metrics(BaseModel):
    cpu_percent: Optional[float] = None
    memory_used: Optional[float] = None
    memory_total: Optional[float] = None
    disk_used: Optional[float] = None
    disk_total: Optional[float] = None
    cpu_temp_c: Optional[float] = None


class Service(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    state: Literal["up", "degraded", "down"]


class ModelServer(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    state: Literal["up", "down"]
    tokens_per_second: Optional[float] = None


class Usage(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    hour: AwareDatetime
    calls: int = Field(ge=0)
    input: int = Field(ge=0)
    cached: int = Field(ge=0)
    output: int = Field(ge=0)


class Call(BaseModel):
    app: str = Field(min_length=1, max_length=60)
    input: int = Field(ge=0)
    cached: int = Field(ge=0)
    output: int = Field(ge=0)


class Report(BaseModel):
    metrics: Metrics
    services: List[Service] = Field(default=[], max_length=50)
    models: List[ModelServer] = Field(default=[], max_length=20)
    usage: List[Usage] = Field(default=[], max_length=5000)


def reporting_device(request: Request, db: DbSession = Depends(get_db)) -> Device:
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    device = None
    if scheme.lower() == "bearer" and key:
        device = db.query(Device).filter(Device.key_hash == _hash_api_token(key.strip())).one_or_none()
    if device is None:
        raise HTTPException(401, "unknown device key")
    return device


def known_caller(request: Request, db: DbSession = Depends(get_db)) -> None:
    """One of the stack's own apps (X-Internal-Auth), or an app on a device, with its key."""
    secret = os.environ.get("INTERNAL_AUTH_SECRET", "")
    if not (secret and hmac.compare_digest(request.headers.get("x-internal-auth", ""), secret)):
        reporting_device(request, db)


def new_device(db: DbSession, name: str) -> tuple[Device, str]:
    key = secrets.token_urlsafe(32)
    device = Device(name=name, key_hash=_hash_api_token(key))
    db.add(device)
    db.commit()
    return device, key


@router.get("/devices/reporter.py", response_class=PlainTextResponse)
def reporter():
    """The script a new device runs. Public: it holds no secrets."""
    return REPORTER.read_text()


@router.get("/devices")
def list_devices(_: User = Depends(current_admin), db: DbSession = Depends(get_db)):
    now = datetime.now(timezone.utc)
    return [
        {
            "id": d.id,
            "name": d.name,
            "last_seen": d.last_seen.isoformat() if d.last_seen else None,
            "online": bool(d.last_seen and now - d.last_seen < OFFLINE_AFTER),
            **{"metrics": {}, "services": [], "models": [], **json.loads(d.report)},
        }
        for d in db.query(Device).order_by(Device.created_at)
    ]


@router.post("/devices")
def add_device(body: NewDevice, _: User = Depends(current_admin), db: DbSession = Depends(get_db)):
    """Add a device. Its key is returned this once; only the hash is kept."""
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "The device needs a name.")
    if db.query(Device).filter(Device.name == name).first():
        raise HTTPException(409, "There's already a device with that name.")
    device, key = new_device(db, name)
    return {"id": device.id, "name": name, "key": key}


@router.delete("/devices/{device_id}")
def remove_device(device_id: int, _: User = Depends(current_admin), db: DbSession = Depends(get_db)):
    """Forget a device, its key and its history."""
    device = db.get(Device, device_id)
    if device is None:
        raise HTTPException(404, "No such device.")
    db.query(ModelHour).filter(ModelHour.device_id == device.id).delete()
    db.query(UptimeHour).filter(UptimeHour.name.startswith(f"{device.name}/", autoescape=True)).delete()
    db.delete(device)
    db.commit()
    return {"ok": True}


@router.post("/devices/report")
def take_report(report: Report, device: Device = Depends(reporting_device), db: DbSession = Depends(get_db)):
    """Keep a device's latest report, count its services' uptime, and store its
    models' hours. Each hour arrives as a total, so sending one twice is harmless."""
    now = datetime.now(timezone.utc)
    device.last_seen = now
    device.report = report.model_dump_json(include={"metrics", "services", "models"})
    for u in report.usage:
        db.merge(ModelHour(device_id=device.id, model=u.model, calls=u.calls, input=u.input, cached=u.cached,
                           output=u.output, hour=u.hour.replace(minute=0, second=0, microsecond=0)))
    record_sample(db, [{"name": f"{device.name}/{s.name}", "state": s.state} for s in report.services], now)
    db.commit()
    return {"ok": True}


@router.post("/models/calls", dependencies=[Depends(known_caller)])
def take_call(call: Call, db: DbSession = Depends(get_db)):
    """One model call, from the app that made it. ``input`` includes ``cached``."""
    hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    added = {"calls": 1, "input": call.input, "cached": call.cached, "output": call.output}
    db.execute(
        insert(AppHour).values(app=call.app, hour=hour, **added).on_conflict_do_update(
            index_elements=["app", "hour"], set_={k: getattr(AppHour, k) + n for k, n in added.items()}))
    db.commit()
    return {"ok": True}


@router.get("/models/usage")
def model_usage(days: int = 7, tz: int = 0, _: User = Depends(current_admin), db: DbSession = Depends(get_db)):
    """Every model's calls and tokens per local day, oldest first, what each app
    reported of them, and the prices to compare with. ``tz`` is the viewer's UTC offset in minutes (east positive)."""
    offset = timedelta(minutes=tz)
    today = (datetime.now(timezone.utc) + offset).date()
    dates = [today - timedelta(days=i) for i in reversed(range(max(1, min(days, 90))))]
    rows = {d: {"date": d.isoformat(), "calls": 0, "input": 0, "cached": 0, "output": 0} for d in dates}
    start = datetime.combine(dates[0], datetime.min.time(), timezone.utc) - offset
    counts = ("calls", "input", "cached", "output")
    for hour in db.query(ModelHour).filter(ModelHour.hour >= start):
        row = rows.get((hour.hour + offset).date())
        if row:
            for k in counts:
                row[k] += getattr(hour, k)
    apps: dict[str, dict] = {}
    for hour in db.query(AppHour).filter(AppHour.hour >= start):
        row = apps.setdefault(hour.app, {"app": hour.app, **dict.fromkeys(counts, 0)})
        for k in counts:
            row[k] += getattr(hour, k)
    return {"days": list(rows.values()), "apps": list(apps.values()), "prices": PRICES}
