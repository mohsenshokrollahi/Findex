"""Who is asking, may they do this, and how often."""
import ipaddress
import logging
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import BackgroundTasks, Depends, Request
from pydantic import AfterValidator

from enterprise_search.api.container import Container
from enterprise_search.api.ratelimit import RateLimiter
from enterprise_search.common.errors import RateLimited

log = logging.getLogger(__name__)
COOKIE = "findex_session"
LOGIN_PER_ADDRESS, LOGIN_PER_NAME = 30, 10  # per minute
Id = Annotated[UUID, AfterValidator(str)]


def container(request: Request) -> Container:
    c: Container = request.app.state.container
    return c


C = Annotated[Container, Depends(container)]


def client_ip(request: Request) -> str:
    """The proxy overwrites X-Real-Ip, and the API is reachable only through the proxy."""
    peer = request.client.host if request.client else ""
    raw = request.headers.get("x-real-ip") or peer
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return "unknown"


Ip = Annotated[str, Depends(client_ip)]


@dataclass(frozen=True)
class Principal:
    id: str
    roles: list[str]


def signed_in(request: Request, c: C) -> Principal:
    s = c.sessions.validate(request.cookies.get(COOKIE))
    roles = c.authz.cache.roles(s.account_id)
    RateLimiter(c.windows, int(c.settings.get("limits.rate_limit_per_minute"))).check(s.account_id, roles)
    return Principal(s.account_id, roles)


Me = Annotated[Principal, Depends(signed_in)]


def allow(action: str) -> Any:
    """Route dependency: signed in, within the rate limit, and holding a role that grants `action`."""
    def check(me: Me, c: C) -> Principal:
        c.authz.authorize(me.id, action)
        return me

    check.action = action  # type: ignore[attr-defined]  # read by the security matrix test
    return Depends(check)


def limit_login(c: Container, ip: str, username: str) -> None:
    from hashlib import sha256
    from time import time

    now = time()
    checks: list[tuple[str, int]] = [(f"login-ip:{ip}", LOGIN_PER_ADDRESS),
                                     (f"login-name:{ip}:{sha256(username.lower().encode()).hexdigest()[:32]}", LOGIN_PER_NAME)]
    for key, limit in checks:
        d = c.windows.hit(key, limit, now, 60.0)
        if not d.allowed:
            raise RateLimited("Too many sign-in attempts. Wait a moment", retry_after_seconds=d.retry_after_seconds)


def publish_after(request: Request, c: C, tasks: BackgroundTasks) -> None:
    """Changes to access or sources queue work in the database. Wake the workers at once instead of at the next round."""
    def publish() -> None:
        try:
            for job_id, kind in c.ledger.due_unpublished(older_than_s=0):
                c.publish(job_id, kind)
        except Exception:
            log.warning("could not wake the workers; the scheduler will do it")

    if request.method not in ("GET", "HEAD"):
        tasks.add_task(publish)
