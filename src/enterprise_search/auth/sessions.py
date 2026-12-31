"""Opaque session tokens (R15.4, R15.7). Only a SHA-256 of the token is stored server-side."""
import hashlib
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass

from enterprise_search.auth.kv import KeyValueStore
from enterprise_search.common.errors import Unauthenticated, ValidationFailed

MIN_TTL, MAX_TTL, DEFAULT_TTL = 300, 86400, 8 * 3600


def validate_lifetime(seconds: int) -> int:
    if isinstance(seconds, bool) or not MIN_TTL <= seconds <= MAX_TTL:
        raise ValidationFailed("Session lifetime must be 5 minutes to 24 hours",
                               details=[{"field": "session_ttl_seconds", "reason": "out_of_range"}])
    return seconds


@dataclass(frozen=True)
class Session:
    account_id: str
    roles: list[str]
    group_ids: list[str]
    issued_at: float


def _key(token: str) -> str:
    return "session:" + hashlib.sha256(token.encode()).hexdigest()


def _cutoff_key(account_id: str) -> str:
    return "session_cutoff:" + account_id


class SessionService:
    def __init__(self, kv: KeyValueStore, ttl_seconds: int = DEFAULT_TTL,
                 clock: Callable[[], float] = time.time) -> None:
        self.kv, self.ttl, self._clock = kv, validate_lifetime(ttl_seconds), clock

    def issue(self, account_id: str, roles: list[str], group_ids: list[str]) -> str:
        token = secrets.token_urlsafe(32)
        s = Session(account_id, sorted(roles), sorted(group_ids), self._clock())
        self.kv.set(_key(token), json.dumps(asdict(s)), self.ttl)
        return token

    def validate(self, token: str | None) -> Session:
        raw = self.kv.get(_key(token)) if token else None
        if raw is None:
            raise Unauthenticated("Session is missing, expired or revoked")
        s = Session(**json.loads(raw))
        cutoff = self.kv.get(_cutoff_key(s.account_id))
        if cutoff is not None and s.issued_at <= float(cutoff):
            raise Unauthenticated("Session is missing, expired or revoked")
        return s

    def revoke(self, token: str) -> None:
        self.kv.delete(_key(token))

    def revoke_account(self, account_id: str) -> None:
        """End every session of an account issued until now. Sessions are found by token hash only, so a cutoff
        time is stored instead; it lives as long as the longest possible session."""
        self.kv.set(_cutoff_key(account_id), repr(self._clock()), MAX_TTL)
