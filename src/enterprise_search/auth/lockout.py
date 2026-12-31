"""Lockout: 5 consecutive failures within 15 minutes lock the account for 15 minutes (R15.5)."""
from dataclasses import dataclass
from datetime import datetime, timedelta

MAX_FAILURES = 5
WINDOW = timedelta(minutes=15)
LOCK_FOR = timedelta(minutes=15)


@dataclass(frozen=True)
class LoginState:
    failed_attempts: int = 0
    first_failure_at: datetime | None = None
    locked_until: datetime | None = None

    def is_locked(self, now: datetime) -> bool:
        return self.locked_until is not None and now < self.locked_until


def on_failure(state: LoginState, now: datetime) -> tuple[LoginState, bool]:
    """Return the new state and whether this failure triggered a lock. Caller rejects locked accounts first."""
    if state.first_failure_at is None or now - state.first_failure_at > WINDOW:
        count, first = 1, now
    else:
        count, first = state.failed_attempts + 1, state.first_failure_at
    if count >= MAX_FAILURES:
        return LoginState(0, None, now + LOCK_FOR), True
    return LoginState(count, first, state.locked_until), False


def on_success(_state: LoginState) -> LoginState:
    return LoginState()
