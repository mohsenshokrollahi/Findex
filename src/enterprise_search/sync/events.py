"""Pump file-system notifications into the Sync_Service (local folders only; others are scan-only)."""
import logging
import threading
import time
from typing import Any

from enterprise_search.sync.service import SyncService

log = logging.getLogger(__name__)
DEBOUNCE_S = 0.5


class EventPump:
    """Collects events, drops duplicates within a short window, and handles each object once per window."""

    def __init__(self, sync: SyncService, source_id: str, event_source: Any, debounce_s: float = DEBOUNCE_S) -> None:
        self.sync, self.source_id, self.es, self.debounce = sync, source_id, event_source, debounce_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"events-{source_id[:8]}")
        self.handled: list[tuple[str, str]] = []

    def start(self) -> "EventPump":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self.es.close()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        pending: dict[str, float] = {}
        while not self._stop.is_set():
            ev = self.es.poll(0.2)
            now = time.monotonic()
            if ev is not None:
                pending[ev.object_id] = now + self.debounce  # duplicates collapse into one handling
            for oid in [o for o, due in pending.items() if due <= now]:
                del pending[oid]
                try:
                    self.handled.append((oid, self.sync.handle_event(self.source_id, oid)))
                except Exception:  # a bad event must not stop the pump; the reconciliation scan repairs it
                    log.warning("event handling failed for %s", oid, exc_info=True)
