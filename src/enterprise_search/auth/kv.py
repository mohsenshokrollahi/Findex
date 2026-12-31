"""Small key-value port for sessions: Valkey in production, memory in tests."""
import time
from collections.abc import Callable
from typing import Protocol


class KeyValueStore(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ttl_seconds: int) -> None: ...
    def delete(self, key: str) -> None: ...


class InMemoryKV:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._d: dict[str, tuple[str, float]] = {}
        self._clock = clock

    def get(self, key: str) -> str | None:
        hit = self._d.get(key)
        return hit[0] if hit and hit[1] > self._clock() else None

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self._d[key] = (value, self._clock() + ttl_seconds)

    def delete(self, key: str) -> None:
        self._d.pop(key, None)


class ValkeyKV:
    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(url, decode_responses=True)

    def get(self, key: str) -> str | None:
        v = self._r.get(key)
        return str(v) if v is not None else None

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self._r.set(key, value, ex=ttl_seconds)

    def delete(self, key: str) -> None:
        self._r.delete(key)

    def ping(self) -> None:
        self._r.ping()
