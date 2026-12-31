"""FTP and FTPS servers. Prefers MLSD and falls back to parsing LIST output."""
import ftplib
import posixpath
import re
import ssl
import tempfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import BinaryIO, cast

from enterprise_search.common.ports.types import SourceObject
from enterprise_search.common.secret import Secret
from enterprise_search.connectors.base import BaseConnector, ConnectorAuthError, ConnectorPathError

_UNIX = re.compile(r"^([\-dl])\S{9,10}\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(\w{3})\s+(\d{1,2})\s+(\d{4}|\d{1,2}:\d{2})\s(.+)$")
_DOS = re.compile(r"^(\d{2})-(\d{2})-(\d{2,4})\s+(\d{1,2}):(\d{2})([AP]M)?\s+(<DIR>|\d+)\s+(.+)$", re.I)
_MONTHS = {n: i for i, n in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
MAX_DEPTH = 50


def parse_list_line(line: str, now: datetime | None = None) -> tuple[str, bool, int, datetime] | None:
    """(name, is_dir, size, modified) from one Unix or DOS style LIST line; None for links and anything unknown."""
    now = now or datetime.now(UTC)
    line = line.rstrip("\r\n")
    if m := _UNIX.match(line):
        kind, size, mon, day, when, name = m.groups()
        if kind == "l" or mon.lower() not in _MONTHS:
            return None
        month = _MONTHS[mon.lower()]
        try:
            if ":" in when:
                h, mi = map(int, when.split(":"))
                t = datetime(now.year, month, int(day), h, mi, tzinfo=UTC)
                if (t - now).days >= 1:  # no year shown: it is the most recent such date
                    t = t.replace(year=now.year - 1)
            else:
                t = datetime(int(when), month, int(day), tzinfo=UTC)
        except ValueError:
            return None
        return name, kind == "d", int(size), t
    if m := _DOS.match(line):
        mo, d, y, h_, mi_, ap, size, name = m.groups()
        hour = int(h_) % 12 + (12 if ap.upper() == "PM" else 0) if ap else int(h_)
        year = int(y) + (2000 if len(y) == 2 else 0)
        try:
            t = datetime(year, int(mo), int(d), hour, int(mi_), tzinfo=UTC)
        except ValueError:
            return None
        is_dir = size.upper() == "<DIR>"
        return name, is_dir, 0 if is_dir else int(size), t
    return None


class FtpConnector(BaseConnector):
    def __init__(self, host: str, port: int = 21, path: str = "/", username: str = "", password: Secret | None = None,
                 tls: bool = False, host_check: Callable[[str], None] | None = None) -> None:
        self.host, self.port, self.tls, self.username, self.password = host, port, tls, username, password
        self.root = posixpath.normpath("/" + path.strip("/"))
        self._check = host_check

    def _open(self) -> ftplib.FTP:
        if self._check:
            self._check(self.host)
        ftp = ftplib.FTP_TLS(context=ssl.create_default_context()) if self.tls else ftplib.FTP()
        ftp.connect(self.host, self.port, timeout=20)
        try:
            if self.username:
                ftp.login(self.username, self.password.reveal() if self.password else "")
            else:
                ftp.login()
            if isinstance(ftp, ftplib.FTP_TLS):
                ftp.prot_p()
        except ftplib.error_perm as e:
            ftp.close()
            raise ConnectorAuthError(str(e)[:200]) from None
        except BaseException:
            ftp.close()
            raise
        return ftp

    def _full(self, object_id: str) -> str:
        if any(ch in object_id for ch in "\r\n\0") or ".." in object_id.split("/"):
            raise ConnectorPathError("invalid path")
        return posixpath.join(self.root, object_id.lstrip("/")).rstrip("/") or "/"

    def _connect_and_check(self) -> None:
        with self._open() as ftp:
            ftp.cwd(self.root)

    def _entries(self, ftp: ftplib.FTP, folder: str) -> list[tuple[str, bool, int, datetime]]:
        try:
            out = []
            for name, f in ftp.mlsd(folder, ["type", "size", "modify"]):
                kind = f.get("type", "").lower()
                if kind in ("file", "dir") and "modify" in f:
                    t = datetime.strptime(f["modify"][:14], "%Y%m%d%H%M%S").replace(tzinfo=UTC)
                    out.append((name, kind == "dir", int(f.get("size", 0)), t))
            return out
        except ftplib.error_perm as e:
            if not str(e).startswith(("500", "501", "502", "504")):
                raise
        lines: list[str] = []
        ftp.cwd(folder)  # LIST with a path is not portable when names contain spaces
        ftp.retrlines("LIST", lines.append)
        return [p for p in map(parse_list_line, lines) if p]

    def list(self, prefix: str | None = None) -> Iterator[SourceObject]:
        with self._open() as ftp:
            stack = [("/" + (prefix or "").strip("/"), 0)]
            while stack:
                rel, depth = stack.pop()
                rel = rel.rstrip("/")
                for name, is_dir, size, t in self._entries(ftp, self._full(rel)):
                    if name.startswith(".") or "/" in name:
                        continue
                    oid = f"{rel}/{name}"
                    if not is_dir:
                        yield SourceObject(oid, oid, size, t)
                    elif depth < MAX_DEPTH:
                        stack.append((oid, depth + 1))

    def read(self, object_id: str) -> BinaryIO:
        f = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
        try:
            with self._open() as ftp:
                ftp.retrbinary(f"RETR {self._full(object_id)}", f.write)
            f.seek(0)
            return cast(BinaryIO, f)
        except BaseException:
            f.close()
            raise

    def stat(self, object_id: str) -> SourceObject:
        folder, _, name = object_id.rpartition("/")
        with self._open() as ftp:
            for n, is_dir, size, t in self._entries(ftp, self._full(folder)):
                if n == name and not is_dir:
                    return SourceObject(object_id, object_id, size, t)
        raise FileNotFoundError(object_id)
