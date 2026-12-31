"""Windows and Samba shares through smbprotocol."""
import ntpath
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any, BinaryIO, cast

import smbclient

from enterprise_search.common.ports.types import SourceObject
from enterprise_search.common.secret import Secret
from enterprise_search.connectors.base import BaseConnector, ConnectorPathError


class SmbConnector(BaseConnector):
    def __init__(self, host: str, share: str, path: str = "", username: str = "", password: Secret | None = None,
                 port: int = 445, host_check: Callable[[str], None] | None = None) -> None:
        self.host, self.port, self.username, self.password = host, port, username, password
        self.base = "\\\\" + "\\".join([host, share.strip("\\/"), *[p for p in path.replace("\\", "/").split("/") if p]])
        self._check = host_check
        self._cache: dict[str, Any] = {}  # own connection pool, so sources never share credentials

    def _kw(self) -> dict[str, Any]:
        if self._check:
            self._check(self.host)
        return {"username": self.username or None, "password": self.password.reveal() if self.password else None, "port": self.port,
                "connection_timeout": 15, "connection_cache": self._cache}

    def _full(self, object_id: str) -> str:
        parts = [p for p in object_id.split("/") if p]
        if any(p in (".", "..") or "\\" in p for p in parts):
            raise ConnectorPathError("path escapes the data source")
        return ntpath.join(self.base, *parts)

    def _connect_and_check(self) -> None:
        next(iter(smbclient.scandir(self.base, **self._kw())), None)

    def list(self, prefix: str | None = None) -> Iterator[SourceObject]:
        kw = self._kw()
        stack = ["/" + (prefix or "").strip("/")]
        while stack:
            folder = stack.pop().rstrip("/")
            for e in smbclient.scandir(self._full(folder), **kw):
                if e.name.startswith((".", "~$")) or e.is_symlink():
                    continue
                oid = f"{folder}/{e.name}"
                if e.is_dir():
                    stack.append(oid)
                else:
                    i = e.stat()
                    yield SourceObject(oid, oid, i.st_size, datetime.fromtimestamp(i.st_mtime, UTC))

    def read(self, object_id: str) -> BinaryIO:
        return cast(BinaryIO, smbclient.open_file(self._full(object_id), mode="rb", share_access="r", **self._kw()))

    def stat(self, object_id: str) -> SourceObject:
        i = smbclient.stat(self._full(object_id), **self._kw())
        return SourceObject(object_id, object_id, i.st_size, datetime.fromtimestamp(i.st_mtime, UTC))
