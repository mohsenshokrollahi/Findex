"""Folders on this server (or mounted into it). Links that lead out of the source are ignored."""
import os
import queue
import stat as st
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from typing import Any, BinaryIO

from enterprise_search.common.ports.types import SourceEvent, SourceObject
from enterprise_search.connectors.base import BaseConnector, ConnectorPathError, safe_join


def check_root(path: str, roots: Sequence[str]) -> str:
    """The real folder behind `path`, which must lie inside one of the allowed roots after resolving links."""
    real = os.path.realpath(path)
    for r in roots:
        base = os.path.realpath(r)
        if real == base or real.startswith(base.rstrip(os.sep) + os.sep):
            return real
    raise ConnectorPathError("this folder is outside the folders shared with Findex")


class LocalConnector(BaseConnector):
    def __init__(self, path: str, roots: Sequence[str] = ("/data",)) -> None:
        self.path, self.roots = path, tuple(roots)

    def _root(self) -> str:
        root = check_root(self.path, self.roots)
        if not os.path.isdir(root):
            raise ConnectorPathError(f"folder not found: {self.path}")
        return root

    def _connect_and_check(self) -> None:
        with os.scandir(self._root()) as it:
            next(it, None)

    def _object(self, root: str, full: str, info: os.stat_result) -> SourceObject:
        oid = "/" + os.path.relpath(full, root).replace(os.sep, "/")
        return SourceObject(oid, oid, info.st_size, datetime.fromtimestamp(info.st_mtime, UTC))

    def list(self, prefix: str | None = None) -> Iterator[SourceObject]:
        root = self._root()

        def fail(e: OSError) -> None:  # an unreadable folder makes the listing incomplete, so it must not be used
            raise e

        for folder, dirs, files in os.walk(safe_join(root, prefix or ""), onerror=fail):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in sorted(files):
                full = os.path.join(folder, name)
                try:
                    info = os.lstat(full)
                except FileNotFoundError:
                    continue  # removed while listing
                if name.startswith(".") or not st.S_ISREG(info.st_mode):
                    continue
                try:
                    full.encode()
                except UnicodeEncodeError:
                    continue
                yield self._object(root, full, info)

    def read(self, object_id: str) -> BinaryIO:
        full = safe_join(self._root(), object_id)
        fd = os.open(full, os.O_RDONLY | os.O_NOFOLLOW)
        if not st.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise ConnectorPathError("not a regular file")
        return os.fdopen(fd, "rb")

    def stat(self, object_id: str) -> SourceObject:
        root = self._root()
        full = safe_join(root, object_id)
        info = os.lstat(full)
        if not st.S_ISREG(info.st_mode):
            raise FileNotFoundError(object_id)
        return self._object(root, full, info)

    def subscribe(self) -> "FolderEvents":
        return FolderEvents(self._root())


class FolderEvents:
    """File notifications from watchdog, as object ids relative to the source folder."""

    def __init__(self, root: str) -> None:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer

        q: queue.Queue[SourceEvent] = queue.Queue(maxsize=10_000)

        class Handler(FileSystemEventHandler):
            def on_any_event(self, event: Any) -> None:
                if event.is_directory or event.event_type not in ("created", "modified", "deleted", "moved"):
                    return
                for p in filter(None, (event.src_path, getattr(event, "dest_path", ""))):
                    rel = os.path.relpath(os.fsdecode(p), root)
                    if rel.startswith("..") or any(x.startswith(".") for x in rel.split(os.sep)):
                        continue
                    try:
                        q.put_nowait(SourceEvent(event.event_type, "/" + rel.replace(os.sep, "/"), datetime.now(UTC)))
                    except queue.Full:  # the next scan repairs anything missed
                        return

        self._q = q
        self._obs = Observer()
        self._obs.schedule(Handler(), root, recursive=True)
        self._obs.start()

    def poll(self, timeout: float) -> SourceEvent | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def events(self) -> Iterator[SourceEvent]:
        while (e := self.poll(0.2)) is not None:
            yield e

    def close(self) -> None:
        self._obs.stop()
        self._obs.join(timeout=5)
