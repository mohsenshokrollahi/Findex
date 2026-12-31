"""Shared connector behavior: 30 second connection tests and failure classification (R7.4, R7.5, R7.12)."""
import concurrent.futures
import ftplib
import socket
from collections.abc import Callable, Iterator
from typing import BinaryIO

from enterprise_search.common.ports.protocols import EventSource
from enterprise_search.common.ports.types import AccessResult, ConnectionFailure, ConnectionResult, SourceObject

TEST_TIMEOUT_S = 30.0


class ConnectorAuthError(Exception):
    pass


class ConnectorPathError(Exception):
    pass


def classify(exc: BaseException) -> ConnectionFailure:
    """Map any exception to one of the four reportable failure reasons."""
    if isinstance(exc, TimeoutError | socket.timeout):
        return ConnectionFailure.TIMEOUT
    if isinstance(exc, ConnectorAuthError | PermissionError | ftplib.error_perm):
        msg = str(exc).lower()
        if isinstance(exc, ftplib.error_perm) and not msg.startswith("530"):
            return ConnectionFailure.PATH_NOT_FOUND
        return ConnectionFailure.AUTH_REJECTED
    if isinstance(exc, ConnectorPathError | FileNotFoundError | NotADirectoryError):
        return ConnectionFailure.PATH_NOT_FOUND
    if isinstance(exc, ConnectionError | socket.gaierror | OSError):
        name = type(exc).__module__ + type(exc).__name__
        text = str(exc).lower()
        if "logon" in text or "authentication" in text or "access_denied" in text or "access denied" in text:
            return ConnectionFailure.AUTH_REJECTED
        if "no such file" in text or "not found" in text or "object_name_not_found" in text or "path" in name.lower():
            return ConnectionFailure.PATH_NOT_FOUND
        return ConnectionFailure.HOST_UNREACHABLE
    text = f"{type(exc).__name__} {exc}".lower()
    if "auth" in text or "logon" in text or "credential" in text or "password" in text:
        return ConnectionFailure.AUTH_REJECTED
    if "not found" in text or "no such" in text or "bad_network_name" in text or "object_name" in text:
        return ConnectionFailure.PATH_NOT_FOUND
    return ConnectionFailure.HOST_UNREACHABLE


def run_with_timeout[T](fn: Callable[[], T], timeout_s: float) -> T:
    """Run `fn` in a worker thread; raise TimeoutError after `timeout_s` without waiting for the thread."""
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="connector-probe")
    fut = ex.submit(fn)
    try:
        return fut.result(timeout=timeout_s)
    except concurrent.futures.TimeoutError:
        raise TimeoutError(f"no response within {timeout_s:g} seconds") from None
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


class BaseConnector:
    """Subclasses implement `_connect_and_check`, `list`, `read`, `stat`; scan-only connectors keep subscribe()=None."""

    timeout_s: float = TEST_TIMEOUT_S

    def _connect_and_check(self) -> None:
        raise NotImplementedError

    def list(self, prefix: str | None = None) -> Iterator[SourceObject]:
        raise NotImplementedError

    def read(self, object_id: str) -> BinaryIO:
        raise NotImplementedError

    def stat(self, object_id: str) -> SourceObject:
        raise NotImplementedError

    def subscribe(self) -> EventSource | None:
        return None

    def test_connection(self) -> ConnectionResult:
        try:
            run_with_timeout(self._connect_and_check, self.timeout_s)
            return ConnectionResult(True)
        except Exception as e:
            return ConnectionResult(False, classify(e), f"{type(e).__name__}: {e}"[:300])

    def validate_access(self) -> AccessResult:
        """List and read are tested and reported separately (R7.5)."""
        def try_list() -> SourceObject | None:
            first: SourceObject | None = None
            for obj in self.list(None):
                first = first or obj
                break
            return first

        list_ok, list_err, first = True, None, None
        try:
            first = run_with_timeout(try_list, self.timeout_s)
        except Exception as e:
            list_ok, list_err = False, f"{classify(e).value}: {e}"[:300]
        read_ok, read_err = False, None
        if list_ok and first is None:
            read_err = "no files to read"
        elif first is not None:
            def try_read() -> None:
                f = self.read(first.object_id)
                try:
                    f.read(1)
                finally:
                    f.close()

            try:
                run_with_timeout(try_read, self.timeout_s)
                read_ok = True
            except Exception as e:
                read_err = f"{classify(e).value}: {e}"[:300]
        else:
            read_err = "list failed"
        return AccessResult(list_ok, read_ok, list_err, read_err)


def safe_join(root: str, object_id: str) -> str:
    """Resolve an object id under `root`, refusing '..' and symlink escapes."""
    import os

    root_real = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root_real, object_id.lstrip("/")))
    if full != root_real and not full.startswith(root_real + os.sep):
        raise ConnectorPathError(f"path escapes the data source root: {object_id!r}")
    return full


__all__ = ["BaseConnector", "ConnectorAuthError", "ConnectorPathError", "classify", "run_with_timeout", "safe_join"]
