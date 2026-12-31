"""Typed validators shared by settings and Data_Source configuration (R27, R7.7, R7.8, R7.11)."""
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MIN_INTERVAL_S = 60
MAX_INTERVAL_S = 30 * 24 * 3600
MAX_PATTERN_LEN = 1024

_CRON_RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
_CRON_PART = re.compile(r"^(\*|\d+(-\d+)?)(/\d+)?$")


@dataclass(frozen=True)
class FieldError:
    field: str
    reason: str

    def as_detail(self) -> dict[str, str]:
        return {"field": self.field, "reason": self.reason}


def validate_range(value: Any, lo: float, hi: float) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "not_a_number"
    return None if lo <= value <= hi else "out_of_range"


def validate_cron(expr: str) -> str | None:
    fields = expr.split()
    if len(fields) != 5:
        return "invalid_cron"
    for part, (lo, hi) in zip(fields, _CRON_RANGES, strict=True):
        for item in part.split(","):
            if not _CRON_PART.match(item):
                return "invalid_cron"
            base, _, step = item.partition("/")
            if step and int(step) < 1:
                return "invalid_cron"
            if base != "*":
                a, _, b = base.partition("-")
                lo_v, hi_v = int(a), int(b or a)
                if not (lo <= lo_v <= hi and lo <= hi_v <= hi and lo_v <= hi_v):
                    return "invalid_cron"
    return None


def validate_schedule(value: Any) -> str | None:
    """A cron expression (string) or {"interval_seconds": 60..2592000}."""
    if isinstance(value, str):
        return validate_cron(value)
    if isinstance(value, Mapping) and set(value) == {"interval_seconds"}:
        r = validate_range(value["interval_seconds"], MIN_INTERVAL_S, MAX_INTERVAL_S)
        return None if r is None else f"interval_{r}"
    return "invalid_schedule"


def validate_path_pattern(p: Any) -> str | None:
    if not isinstance(p, str) or not p:
        return "empty_pattern"
    if len(p) > MAX_PATTERN_LEN:
        return "pattern_too_long"
    if "\x00" in p:
        return "invalid_character"
    depth = 0
    for ch in p:
        if ch == "[":
            depth += 1
            if depth > 1:
                return "invalid_pattern"
        elif ch == "]":
            depth -= 1
            if depth < 0:
                return "invalid_pattern"
    if depth != 0:
        return "invalid_pattern"
    if p.count("{") != p.count("}"):
        return "invalid_pattern"
    return None


def validate_pattern_list(items: Any, max_items: int = 100) -> str | None:
    if not isinstance(items, list | tuple):
        return "not_a_list"
    if len(items) > max_items:
        return "too_many"
    return next((r for r in map(validate_path_pattern, items) if r), None)


@dataclass(frozen=True)
class Spec:
    """One setting. kind: int | float | str | bool | schedule | patterns | secret."""

    kind: str
    required: bool = False
    lo: float | None = None
    hi: float | None = None
    max_items: int = 100
    max_len: int | None = None  # str only


def validate_values(
    schema: Mapping[str, Spec], values: Mapping[str, Any], *, partial: bool = False
) -> list[FieldError]:
    """Return every invalid field, not just the first (R27.2)."""
    errs: list[FieldError] = []
    for name in values:
        if name not in schema:
            errs.append(FieldError(name, "unknown_field"))
    for name, spec in schema.items():
        if name not in values or values[name] is None:
            if spec.required and not partial:
                errs.append(FieldError(name, "required"))
            elif spec.required and name in values:
                errs.append(FieldError(name, "required"))
            continue
        v = values[name]
        reason: str | None = None
        if spec.kind in ("int", "float"):
            reason = validate_range(v, spec.lo if spec.lo is not None else float("-inf"),
                                    spec.hi if spec.hi is not None else float("inf"))
            if reason is None and spec.kind == "int" and (isinstance(v, float) and not v.is_integer()):
                reason = "not_an_integer"
        elif spec.kind == "bool":
            reason = None if isinstance(v, bool) else "not_a_bool"
        elif spec.kind in ("str", "secret"):
            reason = None if isinstance(v, str) and (v or not spec.required) else "invalid_string"
            if reason is None and spec.max_len is not None and len(v) > spec.max_len:
                reason = "too_long"
        elif spec.kind == "schedule":
            reason = validate_schedule(v)
        elif spec.kind == "patterns":
            reason = validate_pattern_list(v, spec.max_items)
        else:
            reason = "unknown_kind"
        if reason:
            errs.append(FieldError(name, reason))
    return errs
