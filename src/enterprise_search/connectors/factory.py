"""Builds a connector from a stored source and applies the location rules every time, not only when it is saved."""
from collections.abc import Mapping, Sequence
from typing import Any

from enterprise_search.common.errors import ValidationFailed
from enterprise_search.common.netguard import check_source_host
from enterprise_search.common.secret import Secret
from enterprise_search.connectors.base import BaseConnector
from enterprise_search.connectors.ftp import FtpConnector
from enterprise_search.connectors.local import LocalConnector
from enterprise_search.connectors.nfs import NfsConnector
from enterprise_search.connectors.smb import SmbConnector

CONFIG_FIELDS: dict[str, tuple[set[str], set[str]]] = {  # type: (required, optional)
    "local_folder": ({"path"}, set()),
    "nfs": ({"path"}, set()),
    "smb": ({"host", "share"}, {"path", "username", "port"}),
    "ftp": ({"host"}, {"path", "username", "port", "tls"}),
}


class ConnectorFactory:
    def __init__(self, roots: Sequence[str], platform_hosts: Sequence[str] = (), host_allowlist: Sequence[str] = ()) -> None:
        self.roots, self.platform_hosts, self.host_allowlist = tuple(roots), tuple(platform_hosts), tuple(host_allowlist)

    def check_host(self, host: str) -> None:
        try:
            check_source_host(host, platform_hosts=self.platform_hosts, allow=self.host_allowlist)
        except ValidationFailed as e:
            raise PermissionError(f"this address is not allowed ({e.details[0]['reason']})") from None

    def build(self, type_: str, config: Mapping[str, Any], password: Secret | None = None) -> BaseConnector:
        c = dict(config)
        if type_ == "local_folder":
            return LocalConnector(c["path"], self.roots)
        if type_ == "nfs":
            return NfsConnector(c["path"], self.roots)
        if type_ == "smb":
            return SmbConnector(c["host"], c["share"], c.get("path") or "", c.get("username") or "", password,
                                int(c.get("port") or 445), self.check_host)
        if type_ == "ftp":
            return FtpConnector(c["host"], int(c.get("port") or 21), c.get("path") or "/", c.get("username") or "", password,
                                bool(c.get("tls")), self.check_host)
        raise ValidationFailed("Unknown source type", details=[{"field": "type", "reason": "unknown_type"}])
