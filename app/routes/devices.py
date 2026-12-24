"""The other devices on the network.

Each device runs app/device_reporter.py, which posts a report every minute with
a key of its own. That key can do nothing else, and the dashboard never
connects to a device, so adding one changes nothing here."""
import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session as DbSession

from app.auth import current_admin, hash_api_token, reporting_device
from app.db import get_db
from app.models import Device, ModelHour, UptimeHour, User
from app.uptime import record_sample

router = APIRouter(tags=["devices"])

REPORTER = Path(__file__).resolve().parent.parent / "device_reporter.py"
# Reports come every minute; this many without one and the device is offline.
OFFLINE_AFTER = timedelta(minutes=3)

class NewDevice(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^/]+$")]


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


class Report(BaseModel):
    metrics: Metrics
    services: List[Service] = Field(default=[], max_length=50)
    models: List[ModelServer] = Field(default=[], max_length=20)
    usage: List[Usage] = Field(default=[], max_length=5000)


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
    if db.query(Device).filter(Device.name == body.name).first():
        raise HTTPException(409, "There's already a device with that name.")
    key = secrets.token_urlsafe(32)
    device = Device(name=body.name, key_hash=hash_api_token(key))
    db.add(device)
    db.commit()
    return {"id": device.id, "name": device.name, "key": key}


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
        db.merge(ModelHour(device_id=device.id, **u.model_dump()))
    record_sample(db, [{"name": f"{device.name}/{s.name}", "state": s.state} for s in report.services], now)
    return {"ok": True}
