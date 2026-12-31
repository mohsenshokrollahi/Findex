"""Admission checks before extraction: size limit, content type, malware scan (R8.9, R8.13)."""
import io
import socket
import struct
import zipfile
from dataclasses import dataclass
from enum import StrEnum
from typing import BinaryIO, Protocol

from enterprise_search.common.errors import ValidationFailed
from enterprise_search.ingestion.extractors import ExtractorDispatcher, sniff_content_type

SCAN_TIMEOUT_S = 60.0
SIZE_LIMIT_REASON = "size limit exceeded"
MB = 1024 * 1024


class Verdict(StrEnum):
    OK = "ok"
    SKIPPED = "skipped"
    QUARANTINED = "quarantined"


@dataclass(frozen=True)
class Admission:
    verdict: Verdict
    reason: str | None = None
    content_type: str | None = None
    size: int | None = None


def validate_max_file_mb(v: object) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 500:
        raise ValidationFailed("Maximum file size must be 1 to 500 MB",
                               details=[{"field": "max_file_mb", "reason": "out_of_range"}])
    return v


def exceeds_size_limit(size: int, max_mb: int) -> bool:
    return size > validate_max_file_mb(max_mb) * MB


class Scanner(Protocol):
    def scan(self, data: bytes) -> str | None:
        """Return a threat name, or None when clean. May raise TimeoutError or OSError."""


class ClamdScanner:
    """Minimal clamd INSTREAM client (TCP)."""

    def __init__(self, host: str = "localhost", port: int = 3310, timeout_s: float = SCAN_TIMEOUT_S) -> None:
        self.host, self.port, self.timeout_s = host, port, timeout_s

    def scan(self, data: bytes) -> str | None:
        with socket.create_connection((self.host, self.port), timeout=self.timeout_s) as s:
            s.settimeout(self.timeout_s)
            s.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 8192):
                chunk = data[i:i + 8192]
                s.sendall(struct.pack("!I", len(chunk)) + chunk)
            s.sendall(struct.pack("!I", 0))
            resp = b""
            while not resp.endswith(b"\0") and (part := s.recv(4096)):
                resp += part
        text = resp.rstrip(b"\0").decode(errors="replace").strip()
        if text.endswith("OK"):
            return None
        if text.endswith("FOUND"):
            return text.removeprefix("stream:").removesuffix("FOUND").strip()
        raise OSError(f"clamd error: {text}")


class NullScanner:
    """For deployments without ClamAV. The deployment guide says to enable ClamAV; this logs nothing."""

    def scan(self, data: bytes) -> str | None:
        return None


MAX_UNPACKED = 1024 * MB
MAX_ENTRIES = 20_000


def read_limited(f: BinaryIO, max_mb: int) -> bytes | None:
    """The whole file, or None as soon as it proves larger than the limit."""
    limit = validate_max_file_mb(max_mb) * MB
    out = bytearray()
    while part := f.read(min(MB, limit + 1 - len(out))):
        out += part
        if len(out) > limit:
            return None
    return bytes(out)


def archive_problem(data: bytes) -> str | None:
    """Office files are zip archives: refuse ones that would unpack to an unreasonable size."""
    try:
        infos = zipfile.ZipFile(io.BytesIO(data)).infolist()
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        return "damaged Office file"
    total = sum(i.file_size for i in infos)
    if len(infos) > MAX_ENTRIES or total > MAX_UNPACKED or total > 200 * len(data) + 50 * MB:
        return "the file unpacks to an unreasonable size"
    return None


def admit(name: str, data: bytes, *, max_mb: int, scanner: Scanner, dispatcher: ExtractorDispatcher) -> Admission:
    """Decide whether a file goes on to extraction. Never raises for per-file problems."""
    size = len(data)
    if exceeds_size_limit(size, max_mb):
        return Admission(Verdict.SKIPPED, SIZE_LIMIT_REASON, None, size)
    ct = sniff_content_type(name, data[:16])
    if not dispatcher.supports(ct):
        # Unsupported types, executables included, are skipped and listed as unsupported (R8.13, R31.3).
        return Admission(Verdict.SKIPPED, f"unsupported content type {ct}", ct, size)
    if data[:4] == b"PK\x03\x04" and (problem := archive_problem(data)):
        return Admission(Verdict.SKIPPED, problem, ct, size)
    try:
        threat = scanner.scan(data)
    except (TimeoutError, OSError) as e:  # scan incomplete: do not index unscanned content
        return Admission(Verdict.QUARANTINED, f"malware scan could not complete: {type(e).__name__}", ct, size)
    if threat:
        return Admission(Verdict.QUARANTINED, f"malware detected: {threat}", ct, size)
    return Admission(Verdict.OK, None, ct, size)
