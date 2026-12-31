"""Per-source scan lock: one scan at a time (R14.13)."""
import threading
import time
import uuid
from collections.abc import Callable
from typing import Protocol


class LockStore(Protocol):
    def acquire(self, key: str, ttl_seconds: int) -> str | None: ...
    def release(self, key: str, token: str) -> None: ...
    def held(self, key: str) -> bool: ...


class InMemoryLocks:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._d: dict[str, tuple[str, float]] = {}
        self._mu = threading.Lock()
        self._clock = clock

    def acquire(self, key: str, ttl_seconds: int) -> str | None:
        with self._mu:
            cur = self._d.get(key)
            if cur and cur[1] > self._clock():
                return None
            token = uuid.uuid4().hex
            self._d[key] = (token, self._clock() + ttl_seconds)
            return token

    def release(self, key: str, token: str) -> None:
        with self._mu:
            if self._d.get(key, ("", 0))[0] == token:
                del self._d[key]

    def held(self, key: str) -> bool:
        cur = self._d.get(key)
        return bool(cur and cur[1] > self._clock())


_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


class ValkeyLocks:
    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(url, decode_responses=True)

    def acquire(self, key: str, ttl_seconds: int) -> str | None:
        token = uuid.uuid4().hex
        return token if self._r.set(key, token, nx=True, ex=ttl_seconds) else None

    def release(self, key: str, token: str) -> None:
        self._r.eval(_RELEASE, 1, key, token)

    def held(self, key: str) -> bool:
        return bool(self._r.exists(key))
