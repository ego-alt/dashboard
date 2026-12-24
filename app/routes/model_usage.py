"""What the home's models were asked: the totals per day, each app's part, and
the prices Claude would have charged. The totals come with the devices' reports
(app/routes/devices.py); each app reports its own calls here."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session as DbSession

from app.auth import current_admin, internal_caller, reporting_device
from app.db import get_db
from app.models import AppHour, ModelHour, User

router = APIRouter(tags=["models"])

#: Claude's list prices, in dollars per million tokens (platform.claude.com,
#: 2026-12-24). New input is priced as a 5-minute cache write.
PRICES = [
    {"id": "sonnet", "name": "Claude Sonnet 5.6", "input": 2.50, "cached": 0.10, "output": 10.0},
    {"id": "opus", "name": "Claude Opus 5.6", "input": 5.00, "cached": 0.20, "output": 20.0},
    {"id": "haiku", "name": "Claude Haiku 5.5", "input": 0.125, "cached": 0.01, "output": 0.50},
]


class Call(BaseModel):
    app: str = Field(min_length=1, max_length=60)
    input: int = Field(ge=0)
    cached: int = Field(ge=0)
    output: int = Field(ge=0)


def known_caller(request: Request, db: DbSession = Depends(get_db)) -> None:
    """One of the stack's own apps, or an app on a device, with its key."""
    if not internal_caller(request):
        reporting_device(request, db)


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
    sums = [func.sum(getattr(AppHour, k)).label(k) for k in counts]
    apps = db.query(AppHour.app, *sums).filter(AppHour.hour >= start).group_by(AppHour.app)
    return {"days": list(rows.values()), "apps": [dict(a._mapping) for a in apps], "prices": PRICES}
