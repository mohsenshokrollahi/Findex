"""When is a Data_Source due for a scan? Cron or fixed interval (R7.7), plus the reconcile interval (R14.7)."""
import json
from datetime import datetime, timedelta
from typing import Any

_RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


def _field_values(part: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for item in part.split(","):
        base, _, step = item.partition("/")
        stp = int(step) if step else 1
        if base == "*":
            a, b = lo, hi
        else:
            x, _, y = base.partition("-")
            a, b = int(x), int(y or x)
            if not step:
                stp = 1
        out.update(range(a, b + 1, stp))
    return out


def cron_matches(expr: str, t: datetime) -> bool:
    return _matches([_field_values(p, lo, hi) for p, (lo, hi) in zip(expr.split(), _RANGES, strict=True)], t)


def _matches(fields: list[set[int]], t: datetime) -> bool:
    minute, hour, dom, month, dow = fields
    dow_ok = (t.isoweekday() % 7) in dow or (t.isoweekday() == 7 and 7 in dow)  # Sunday is 0 or 7
    return t.minute in minute and t.hour in hour and t.day in dom and t.month in month and dow_ok


def parse_schedule(raw: Any) -> str | int | None:
    """Stored form is a cron string or JSON {"interval_seconds": n}. Returns cron text, seconds, or None."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        return int(raw["interval_seconds"])
    s = str(raw).strip()
    if s.startswith("{"):
        return int(json.loads(s)["interval_seconds"])
    return s or None


def is_due(schedule: Any, last_run: datetime | None, now: datetime) -> bool:
    sched = parse_schedule(schedule)
    if sched is None:
        return False
    if last_run is None:
        return True
    if isinstance(sched, int):
        return now - last_run >= timedelta(seconds=sched)
    t = last_run.replace(second=0, microsecond=0) + timedelta(minutes=1)
    end = now.replace(second=0, microsecond=0)
    if end - t > timedelta(days=30):  # look back 30 days at most, so a long gap stays cheap to check
        t = end - timedelta(days=30)
    fields = [_field_values(p, lo, hi) for p, (lo, hi) in zip(sched.split(), _RANGES, strict=True)]
    while t <= end:
        if _matches(fields, t):
            return True
        t += timedelta(minutes=1)
    return False
