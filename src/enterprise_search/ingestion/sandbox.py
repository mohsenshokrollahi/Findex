"""Extract text from untrusted files away from the worker (R8.1, R31.4).

Each file is parsed in a throwaway child process with an empty environment, memory, CPU and output limits, and no
sockets. The child answers with size-limited JSON, never pickle, so a compromised parser cannot run code in its parent.
In the Compose deployment the children run in a separate container that has no network, no secrets and no data
(`ES_EXTRACTOR_SOCKET`), and the worker talks to it over a unix socket.
"""
import json
import os
import re
import resource
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from enterprise_search.common.ports.types import ExtractedText, ExtractionError

DEFAULT_TIMEOUT_S = 300.0
DEFAULT_MEM_MB = 2048
MAX_OUTPUT = 256 * 1024 * 1024
MAX_TEXT = 50_000_000
MAX_INPUT = 500 * 1024 * 1024
_META = ("page", "sheet", "heading_path")
_BAD_CHARS = re.compile("[\x00\ud800-\udfff]")


# --- child ------------------------------------------------------------------------------------------
def child_main() -> None:
    name, content_type, mem_mb, cpu_s = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT, MAX_OUTPUT))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        resource.setrlimit(resource.RLIMIT_AS, (mem_mb * 1024 * 1024, mem_mb * 1024 * 1024))
    except ValueError:
        if sys.platform != "darwin":  # macOS (development only) does not support this limit
            raise
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)  # anything a library prints must not end up in the result

    def _no_net(*_a: Any, **_k: Any) -> Any:
        raise PermissionError("network access is disabled for extractors")

    class _NoSocket(socket.socket):  # still a class: libraries derive from it when they are imported
        def __init__(self, *_a: Any, **_k: Any) -> None:
            _no_net()

    from enterprise_search.common.ports.registry import Registry
    from enterprise_search.ingestion.extractors import register_default_extractors

    socket.socket = _NoSocket  # type: ignore[misc]
    socket.create_connection = _no_net
    try:
        reg = Registry()
        register_default_extractors(reg)
        r = reg.create("extractor", name).extract(sys.stdin.buffer.read(), content_type)
        if isinstance(r, ExtractedText):
            if len(r.text) > MAX_TEXT:
                d: dict[str, Any] = {"error": "the document contains too much text"}
            else:
                d = {"text": _BAD_CHARS.sub("\ufffd", r.text), "locations": [dict(x) for x in r.locations]}
        else:
            d = {"error": r.reason}
    except MemoryError:
        d = {"error": "extractor exceeded the memory limit"}
    except Exception as e:
        d = {"error": f"could not read this file ({type(e).__name__})"}
    json.dump(d, out)
    out.flush()


# --- parent -----------------------------------------------------------------------------------------
def parse_result(raw: bytes) -> ExtractedText | ExtractionError:
    """Check everything the child says; it may be under a hostile document's control."""
    try:
        d = json.loads(raw)
        if "error" in d:
            return ExtractionError(str(d["error"])[:500])
        text, locs = d["text"], d["locations"]
        if not isinstance(text, str) or len(text) > MAX_TEXT or not isinstance(locs, list):
            raise ValueError
        clean = []
        for x in locs:
            a, b = x["char_start"], x["char_end"]
            if type(a) is not int or type(b) is not int or not 0 <= a <= b <= len(text):
                raise ValueError
            seg: dict[str, Any] = {"char_start": a, "char_end": b, "kind": "table" if x.get("kind") == "table" else "text"}
            for k in _META:
                if isinstance(v := x.get(k), int if k == "page" else str):
                    seg[k] = v if isinstance(v, int) else _BAD_CHARS.sub("\ufffd", v)[:500]
            clean.append(seg)
        return ExtractedText(_BAD_CHARS.sub("\ufffd", text), clean)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return ExtractionError("the extractor returned an invalid result")


def _run_child(name: str, data: bytes, content_type: str, timeout_s: float, mem_mb: int) -> bytes:
    def err(msg: str) -> bytes:
        return json.dumps({"error": msg}).encode()

    with tempfile.TemporaryFile() as fin, tempfile.TemporaryFile() as fout:
        fin.write(data)
        fin.seek(0)
        proc = subprocess.Popen(  # noqa: S603 (fixed command)
            [sys.executable, "-I", "-c", "from enterprise_search.ingestion.sandbox import child_main; child_main()",
             name, content_type, str(mem_mb), str(int(timeout_s))],
            stdin=fin, stdout=fout, stderr=subprocess.DEVNULL, env={"LANG": "C.UTF-8"}, cwd="/", close_fds=True,
            start_new_session=True)
        try:
            code = proc.wait(timeout_s)
        except subprocess.TimeoutExpired:
            return err(f"extractor timed out after {int(timeout_s)} seconds")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if code != 0:
            return err("extractor process died (out of memory or crashed)")
        if fout.seek(0, os.SEEK_END) > MAX_OUTPUT:
            return err("the document contains too much text")
        fout.seek(0)
        return fout.read()


def _recv(s: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        part = s.recv(min(1 << 20, n - len(buf)))
        if not part:
            raise ConnectionError("extractor closed the connection")
        buf += part
    return bytes(buf)


def run_extractor(name: str, data: bytes, content_type: str, *, timeout_s: float = DEFAULT_TIMEOUT_S,
                  mem_mb: int = DEFAULT_MEM_MB, socket_path: str | None = None) -> ExtractedText | ExtractionError:
    """Raises OSError when the extractor container cannot be reached; the job is then tried again later."""
    if socket_path is None:
        return parse_result(_run_child(name, data, content_type, timeout_s, mem_mb))
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout_s * 2 + 30)  # it may first finish another file
        s.connect(socket_path)
        head = json.dumps({"name": name, "ct": content_type, "size": len(data), "timeout": timeout_s, "mem": mem_mb}).encode()
        s.sendall(struct.pack("!I", len(head)) + head)
        s.sendall(data)
        (n,) = struct.unpack("!Q", _recv(s, 8))
        if n > MAX_OUTPUT:
            return ExtractionError("the document contains too much text")
        return parse_result(_recv(s, n))


# --- extractor container ----------------------------------------------------------------------------
class _Handler(socketserver.BaseRequestHandler):
    slots = threading.BoundedSemaphore(1)

    def handle(self) -> None:
        self.request.settimeout(120)
        (n,) = struct.unpack("!I", _recv(self.request, 4))
        if n > 4096:
            return
        h = json.loads(_recv(self.request, n))
        size = int(h["size"])
        if not 0 <= size <= MAX_INPUT:
            return
        data = _recv(self.request, size)
        with self.slots:
            out = _run_child(str(h["name"]), data, str(h["ct"]), min(float(h["timeout"]), DEFAULT_TIMEOUT_S), int(h["mem"]))
        self.request.sendall(struct.pack("!Q", len(out)) + out)


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def make_server(socket_path: str) -> _Server:
    Path(socket_path).unlink(missing_ok=True)
    srv = _Server(socket_path, _Handler)
    os.chmod(socket_path, 0o660)
    return srv
