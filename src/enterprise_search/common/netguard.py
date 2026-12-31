"""Where administrators may point Findex: blocks requests to this server's own services and to unknown model hosts."""
import ipaddress
import socket
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

from enterprise_search.common.errors import ValidationFailed

Resolver = Callable[[str], list[str]]


def resolve(host: str) -> list[str]:
    return sorted({str(r[4][0]).split("%")[0] for r in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})


def _reject(field: str, reason: str) -> ValidationFailed:
    return ValidationFailed("This address is not allowed", details=[{"field": field, "reason": reason}])


def _in_allowlist(host: str, ips: Iterable[str], allow: Iterable[str]) -> bool:
    for item in allow:
        if host.lower() == item.lower():
            return True
        try:
            net = ipaddress.ip_network(item, strict=False)
        except ValueError:
            continue
        if all(ipaddress.ip_address(i) in net for i in ips):
            return True
    return False


def check_source_host(host: str, *, platform_hosts: Iterable[str] = (), allow: Iterable[str] = (),
                      resolver: Resolver = resolve) -> None:
    """File servers: LAN addresses are fine; loopback, link-local (cloud metadata) and Findex's own services are not."""
    if not host or any(c in host for c in "/\\@?# \r\n\t"):
        raise _reject("host", "invalid_host")
    if host.lower().rstrip(".") in {h.lower() for h in platform_hosts}:
        raise _reject("host", "platform_service")
    ips = resolver(host)
    allow = list(allow)
    if allow:
        if not _in_allowlist(host, ips, allow):
            raise _reject("host", "not_in_allowlist")
        return
    own: set[str] = set()
    for p in platform_hosts:
        try:
            own.update(resolver(p))
        except OSError:
            continue
    for raw in ips:
        ip = ipaddress.ip_address(raw)
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise _reject("host", "blocked_address")
        if str(ip) in own:
            raise _reject("host", "platform_service")


def check_model_endpoint(url: str, allowed_hosts: Iterable[str]) -> None:
    """Model servers receive document text, so only configured hosts are accepted."""
    try:
        u = urlsplit(url)
        port_ok = u.port is None or 0 < u.port < 65536
    except ValueError:
        raise _reject("endpoint", "invalid_url") from None
    if u.scheme not in ("http", "https") or not u.hostname or not port_ok or u.username or u.query or u.fragment:
        raise _reject("endpoint", "invalid_url")
    if u.hostname.lower() not in {h.lower() for h in allowed_hosts}:
        raise _reject("endpoint", "not_in_allowlist")
