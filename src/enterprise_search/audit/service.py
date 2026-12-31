"""Append-only, hash-chained audit log (R20). Each entry commits to the one before it."""
import hashlib
import json
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Connection, text

from enterprise_search.common.db.session import Database

_CHAIN_LOCK = 7_316_201


def _uuid(v: str | None) -> str | None:
    try:
        return str(uuid.UUID(str(v))) if v else None
    except ValueError:
        return None


def entry_hash(prev: str, ts: datetime, user_id: str | None, action: str, target: str | None, outcome: str,
               client_ip: str | None, details: dict[str, Any]) -> str:
    body = json.dumps([prev, ts.astimezone(UTC).isoformat(), user_id, action, target, outcome, client_ip, details],
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


class AuditService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def record(self, actor: str | None, action: str, target: str | None = None, outcome: str = "success",
               client_ip: str | None = None, details: dict[str, Any] | None = None, *,
               conn: Connection | None = None) -> None:
        """Pass `conn` to commit the entry together with the change it describes."""
        if conn is None:
            with self.db.transaction() as c:
                self._append(c, actor, action, target, outcome, client_ip, details)
        else:
            self._append(conn, actor, action, target, outcome, client_ip, details)

    @staticmethod
    def _append(c: Connection, actor: str | None, action: str, target: str | None, outcome: str,
                client_ip: str | None, details: dict[str, Any] | None) -> None:
        uid = _uuid(actor)
        d: dict[str, Any] = json.loads(json.dumps(details or {}, default=str))
        if actor and uid is None:
            d["actor"] = actor
        target = target[:1024] if target else None
        c.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CHAIN_LOCK})
        prev = c.execute(text("SELECT entry_hash FROM audit_log ORDER BY id DESC LIMIT 1")).scalar_one_or_none() or ""
        ts = datetime.now(UTC)
        h = entry_hash(prev, ts, uid, action, target, outcome, client_ip, d)
        c.execute(text("""INSERT INTO audit_log (ts_utc, user_id, action, target, outcome, client_ip, details, prev_hash,
                          entry_hash) VALUES (:ts, CAST(:u AS uuid), :a, :t, :o, :ip, CAST(:d AS jsonb), :p, :h)"""),
                  {"ts": ts, "u": uid, "a": action, "t": target, "o": outcome, "ip": client_ip, "d": json.dumps(d),
                   "p": prev, "h": h})

    def query(self, *, user_id: str | None = None, action: str | None = None, outcome: str | None = None,
              date_from: date | None = None, date_to: date | None = None, limit: int = 100,
              before_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            rows = c.execute(text("""
                SELECT l.id, l.ts_utc, l.user_id::text, a.username, l.action, l.target, l.outcome, l.client_ip, l.details
                FROM audit_log l LEFT JOIN account a ON a.id = l.user_id
                WHERE (CAST(:u AS uuid) IS NULL OR l.user_id = CAST(:u AS uuid))
                  AND (CAST(:a AS text) IS NULL OR l.action LIKE CAST(:a AS text) || '%')
                  AND (CAST(:o AS text) IS NULL OR l.outcome = :o)
                  AND (CAST(:f AS date) IS NULL OR l.ts_utc >= CAST(:f AS date))
                  AND (CAST(:t AS date) IS NULL OR l.ts_utc < CAST(:t AS date) + 1)
                  AND (CAST(:b AS bigint) IS NULL OR l.id < :b)
                ORDER BY l.id DESC LIMIT :n"""),
                {"u": user_id, "a": action, "o": outcome, "f": date_from, "t": date_to, "b": before_id,
                 "n": limit}).mappings().all()
        return [{**r, "ts_utc": r["ts_utc"].isoformat()} for r in rows]

    def verify_chain(self) -> int | None:
        """Id of the first altered entry, or None. The oldest kept entry is trusted: retention removes earlier ones."""
        prev: str | None = None
        with self.db.transaction() as c:
            for r in c.execution_options(yield_per=1000).execute(text(
                    "SELECT id, ts_utc, user_id::text AS uid, action, target, outcome, client_ip, details, prev_hash, "
                    "entry_hash FROM audit_log ORDER BY id")):
                if prev is not None and r.prev_hash != prev:
                    return int(r.id)
                if entry_hash(r.prev_hash, r.ts_utc, r.uid, r.action, r.target, r.outcome, r.client_ip,
                              r.details) != r.entry_hash:
                    return int(r.id)
                prev = r.entry_hash
        return None
