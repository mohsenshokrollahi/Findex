"""Sliding-window rate limiting (R23.8). Per-user and per-Role counters are independent; the stricter limit applies."""
import math
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from enterprise_search.common.errors import RateLimited, ValidationFailed

DEFAULT_LIMIT, WINDOW_S = 60, 60.0


def validate_limit(v: object) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 10_000:
        raise ValidationFailed("Rate limit must be 1 to 10000 requests per window",
                               details=[{"field": "rate_limit", "reason": "out_of_range"}])
    return v


@dataclass(frozen=True)
class Decision:
    allowed: bool
    retry_after_seconds: int = 0


def rate_limit_decision(timestamps: list[float], limit: int, now: float, window: float = WINDOW_S) -> Decision:
    """`timestamps` are the accepted requests. Allowed when fewer than `limit` fall inside the window."""
    live = sorted(t for t in timestamps if now - window < t <= now)
    if len(live) < limit:
        return Decision(True)
    # the next slot opens when the oldest request that still counts leaves the window
    free_at = live[len(live) - limit] + window
    return Decision(False, max(1, math.ceil(free_at - now)))


class WindowStore(Protocol):
    def hit(self, key: str, limit: int, now: float, window: float) -> Decision: ...
    def peek(self, key: str, limit: int, now: float, window: float) -> Decision: ...


class InMemoryWindows:
    def __init__(self) -> None:
        self._d: dict[str, deque[float]] = defaultdict(deque)

    def peek(self, key: str, limit: int, now: float, window: float = WINDOW_S) -> Decision:
        return rate_limit_decision(list(self._d[key]), limit, now, window)

    def hit(self, key: str, limit: int, now: float, window: float = WINDOW_S) -> Decision:
        q = self._d[key]
        while q and q[0] <= now - window:
            q.popleft()
        d = rate_limit_decision(list(q), limit, now, window)
        if d.allowed:
            q.append(now)
        return d


_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[1] - ARGV[3])
local n = redis.call('ZCARD', KEYS[1])
if n < tonumber(ARGV[2]) then
  redis.call('ZADD', KEYS[1], ARGV[1], ARGV[4])
  redis.call('PEXPIRE', KEYS[1], math.ceil(ARGV[3] * 1000))
  return {1, 0}
end
local oldest = redis.call('ZRANGE', KEYS[1], n - tonumber(ARGV[2]), n - tonumber(ARGV[2]), 'WITHSCORES')
return {0, math.ceil(oldest[2] + ARGV[3] - ARGV[1])}
"""


class ValkeyWindows:
    """Atomic sliding window in a sorted set (works with Valkey or Redis)."""

    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(url)
        self._script = self._r.register_script(_LUA)

    def peek(self, key: str, limit: int, now: float, window: float = WINDOW_S) -> Decision:
        k = f"ratelimit:{key}"
        raw: Any = self._r.zrangebyscore(k, now - window, now, withscores=True)
        stamps = [float(sc) for _m, sc in raw]
        return rate_limit_decision(stamps, limit, now, window)

    def hit(self, key: str, limit: int, now: float, window: float = WINDOW_S) -> Decision:
        ok, retry = self._script(keys=[f"ratelimit:{key}"], args=[now, limit, window, uuid.uuid4().hex])
        return Decision(bool(ok), max(1, int(retry)) if not ok else 0)


class RateLimiter:
    def __init__(self, store: WindowStore, default_limit: int = DEFAULT_LIMIT,
                 role_limits: Mapping[str, int] | None = None, user_limits: Mapping[str, int] | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.store, self.default = store, validate_limit(default_limit)
        self.role_limits = {k: validate_limit(v) for k, v in (role_limits or {}).items()}
        self.user_limits = {k: validate_limit(v) for k, v in (user_limits or {}).items()}
        self._clock = clock

    def check(self, user_id: str, roles: list[str]) -> None:
        """Count the request against the user's own bucket and each of the user's Role buckets.

        The strictest bucket that is full rejects the request. Requests rejected anywhere are not counted
        in the other buckets, so one limit cannot starve another.
        """
        now = self._clock()
        scopes = [(f"user:{user_id}", self.user_limits.get(user_id, self.default))]
        scopes += [(f"role:{r}", self.role_limits[r]) for r in roles if r in self.role_limits]
        peeked = [self.store.peek(k, lim, now, WINDOW_S) for k, lim in scopes]
        blocked = [d for d in peeked if not d.allowed]
        if blocked:  # rejected requests are not counted in any bucket
            raise RateLimited("Too many requests", retry_after_seconds=max(d.retry_after_seconds for d in blocked))
        for (k, lim), _ in zip(scopes, peeked, strict=True):
            d = self.store.hit(k, lim, now, WINDOW_S)
            if not d.allowed:  # lost a race with another request
                raise RateLimited("Too many requests", retry_after_seconds=d.retry_after_seconds)
