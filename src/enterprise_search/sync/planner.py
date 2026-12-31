"""Pure sync planning (R14.1-14.3) and event decisions (R14.10)."""
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from enterprise_search.common.ports.types import SourceObject


@dataclass(frozen=True)
class IndexedDoc:
    path: str
    modified_at: datetime | None
    size: int | None
    content_hash: str | None = None
    document_id: str | None = None


@dataclass(frozen=True)
class SyncPlan:
    new: tuple[str, ...] = ()
    modified: tuple[str, ...] = ()
    deleted: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = field(default=())


def differs(src: SourceObject, doc: IndexedDoc) -> bool:
    """Modified when modification time or size differ. When both sides carry a hash, equal hashes win:
    a touched file with identical content is not re-ingested."""
    if src.content_hash and doc.content_hash:
        return src.content_hash != doc.content_hash
    return src.modified_at != doc.modified_at or src.size != doc.size


def plan_sync(listing: list[SourceObject], indexed: Mapping[str, IndexedDoc]) -> SyncPlan:
    """`listing` must come from a successful, complete listing. Never call this with a partial one."""
    by_path = {o.path: o for o in listing}
    new = sorted(p for p in by_path if p not in indexed)
    modified = sorted(p for p, o in by_path.items() if p in indexed and differs(o, indexed[p]))
    deleted = sorted(p for p in indexed if p not in by_path)
    unchanged = sorted(p for p in by_path if p in indexed and p not in set(modified))
    return SyncPlan(tuple(new), tuple(modified), tuple(deleted), tuple(unchanged))


def decide_event(current: SourceObject | None, indexed: IndexedDoc | None) -> str:
    """What one event should cause, given only the *current* source state (events carry no authority).

    Because the decision ignores the event's own kind and order, any sequence of duplicate or out-of-order
    events converges on the latest source version.
    """
    if current is None:
        return "delete" if indexed is not None else "none"
    if indexed is None or differs(current, indexed):
        return "ingest"
    return "none"
