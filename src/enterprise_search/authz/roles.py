"""Role permission matrix (R16). Anything not listed here is denied."""
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum

from enterprise_search.common.errors import Conflict, Forbidden


class Role(StrEnum):
    USER = "user"
    POWER_USER = "power_user"
    ADMIN = "admin"
    DATA_SECURITY = "data_security"


_USER = frozenset({
    "search", "chat", "citation.view", "document.view", "document.download", "conversation.manage",
    "feedback.create", "export.create", "models.list",
})
_POWER = _USER | {"search.diagnostics", "saved_search.manage"}
_ADMIN = _USER | {
    "source.manage", "model.manage", "model.upload", "settings.manage", "role.assign", "user.manage", "job.manage",
    "user.password_reset",
    "index_version.manage", "evaluation.run", "dashboard.view",
}
_SECURITY = _USER | {
    "acl_policy.manage", "audit.read", "audit.export", "dsr.process", "retention.manage",
    "exclusion.manage", "sensitive_pattern.manage",
}

PERMISSIONS: dict[Role, frozenset[str]] = {
    Role.USER: _USER,
    Role.POWER_USER: frozenset(_POWER),
    Role.ADMIN: frozenset(_ADMIN),
    Role.DATA_SECURITY: frozenset(_SECURITY),
}
ALL_ACTIONS = frozenset().union(*PERMISSIONS.values())
EXCLUSIVE = frozenset({Role.ADMIN, Role.DATA_SECURITY})


@dataclass(frozen=True)
class Decision:
    allow: bool
    reason: str


def decide(roles: Iterable[str] | None, action: str) -> Decision:
    """Allow iff some assigned role explicitly grants `action`. Unknown or missing roles grant nothing."""
    if roles is None:
        return Decision(False, "roles could not be determined")
    granted = False
    seen = False
    for r in roles:
        try:
            role = Role(r)
        except ValueError:
            continue
        seen = True
        if action in PERMISSIONS[role]:
            granted = True
    if granted:
        return Decision(True, "granted")
    return Decision(False, "no role grants the action" if seen else "no assigned role")


def validate_role_assignment(existing: Iterable[str], new: Iterable[str]) -> None:
    """Reject an assignment that would leave one account with both Admin and Data_Security (R16.9)."""
    final = {Role(r) for r in (*existing, *new)}
    if EXCLUSIVE <= final:
        raise Conflict("The Admin and Data_Security roles are mutually exclusive",
                       details=[{"field": "role", "reason": "mutually_exclusive"}])


class PolicyCache:
    """In-memory cache of account roles with explicit invalidation and a TTL backstop."""

    def __init__(self, loader: Callable[[str], list[str]], ttl_seconds: float = 30.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._loader, self._ttl, self._clock = loader, ttl_seconds, clock
        self._items: dict[str, tuple[float, list[str]]] = {}

    def roles(self, account_id: str) -> list[str]:
        hit = self._items.get(account_id)
        if hit and self._clock() - hit[0] < self._ttl:
            return hit[1]
        roles = self._loader(account_id)
        self._items[account_id] = (self._clock(), roles)
        return roles

    def invalidate(self, account_id: str | None = None) -> None:
        if account_id is None:
            self._items.clear()
        else:
            self._items.pop(account_id, None)


class AuthorizationService:
    """`audit_denial(account_id, action, time_utc_ms)` is called for every denial and must not be skippable."""

    def __init__(self, cache: PolicyCache, audit_denial: Callable[[str, str, float], None]) -> None:
        self.cache, self._audit_denial = cache, audit_denial

    def decide(self, account_id: str, action: str) -> Decision:
        try:
            roles: list[str] | None = self.cache.roles(account_id)
        except Exception:  # cannot determine roles: deny (R16.8)
            roles = None
        return decide(roles, action)

    def authorize(self, account_id: str, action: str) -> None:
        d = self.decide(account_id, action)
        if not d.allow:
            self._audit_denial(account_id, action, time.time())
            raise Forbidden(f"Not permitted: {action}", details=[{"field": "action", "reason": d.reason}])
