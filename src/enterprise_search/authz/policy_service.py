"""Access policies, groups, exclusions, sensitive patterns and redaction rules, managed by Data security (R17, R18)."""
import re
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection, text

from enterprise_search.audit.service import AuditService
from enterprise_search.authz.acl import materialize_document_acl, validate_group_count
from enterprise_search.authz.defaults import EVERYONE
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import Conflict, NotFound, ValidationFailed
from enterprise_search.ingestion.ledger import JobLedger
from enterprise_search.settings.validators import validate_path_pattern

MAX_REGEX = 500


def _bad(field: str, reason: str, message: str = "Some values are not valid") -> ValidationFailed:
    return ValidationFailed(message, details=[{"field": field, "reason": reason}])


def as_uuid(value: object, field: str = "id") -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise _bad(field, "invalid_id") from None


def _has_repeat(node: Any) -> bool:
    """Whether a parsed pattern contains a variable-length repeat anywhere."""
    if isinstance(node, tuple) and len(node) == 2 and str(node[0]) in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
        lo, hi, _ = node[1]
        if lo != hi:
            return True
    if isinstance(node, tuple | list) or type(node).__name__ == "SubPattern":
        return any(_has_repeat(n) for n in node)
    return False


def _risky(node: Any, state: dict[str, int]) -> bool:
    if isinstance(node, tuple) and len(node) == 2:
        op = str(node[0])
        if op in ("GROUPREF", "GROUPREF_EXISTS"):
            return True
        if op in ("MAX_REPEAT", "MIN_REPEAT"):
            lo, hi, body = node[1]
            if lo != hi:
                state["repeats"] += int(int(hi) > 50)
                if _has_repeat(body) or (int(hi) > 10 and "BRANCH" in repr(body)):
                    return True
    if isinstance(node, tuple | list) or type(node).__name__ == "SubPattern":
        return any(_risky(n, state) for n in node)
    return False


def validate_regex(pattern: object) -> str:
    """Refuse patterns that can take exponential or high polynomial time on hostile text."""
    from re import _parser  # type: ignore[attr-defined]

    if not isinstance(pattern, str) or not pattern.strip():
        raise _bad("regex", "empty")
    if len(pattern) > MAX_REGEX:
        raise _bad("regex", "too_long")
    try:
        tree = _parser.parse(pattern)
        compiled = re.compile(pattern)
    except (re.error, OverflowError, RecursionError):
        raise _bad("regex", "invalid_regex") from None
    if compiled.match(""):
        raise _bad("regex", "matches_empty_text")
    state = {"repeats": 0}
    if _risky(tree, state) or state["repeats"] > 2:
        raise _bad("regex", "too_slow", "This pattern could be very slow on some documents. Use fixed-length repeats")
    return pattern


def mask_pattern(p: str) -> str:
    return p[:2] + "*" * 6 if len(p) > 4 else "*" * 6


class PolicyService:
    def __init__(self, db: Database, ledger: JobLedger, audit: AuditService) -> None:
        self.db, self.ledger, self.audit = db, ledger, audit

    # --- groups ---------------------------------------------------------------------------------
    def groups(self) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            return [dict(r) for r in c.execute(text(
                "SELECT g.id::text, g.name, g.restricted, count(a.id) AS members FROM acl_group g "
                "LEFT JOIN group_membership m ON m.group_id = g.id LEFT JOIN account a ON a.id = m.account_id "
                "GROUP BY g.id ORDER BY g.name")).mappings()]

    def create_group(self, actor: str, name: str, ip: str | None = None) -> dict[str, Any]:
        name = name.strip()
        if not 1 <= len(name) <= 255:
            raise _bad("name", "length_1_to_255")
        with self.db.transaction() as c:
            gid = c.execute(text("INSERT INTO acl_group (name) VALUES (:n) ON CONFLICT (name) DO NOTHING RETURNING id::text"),
                            {"n": name}).scalar_one_or_none()
            if gid is None:
                raise Conflict("A group with that name exists", details=[{"field": "name", "reason": "taken"}])
            self.audit.record(actor, "group.create", gid, client_ip=ip, details={"name": name}, conn=c)
        return {"id": gid, "name": name, "restricted": True, "members": 0}

    def set_restricted(self, actor: str, group_id: str, restricted: bool, ip: str | None = None) -> None:
        with self.db.transaction() as c:
            r = c.execute(text("UPDATE acl_group SET restricted = :r WHERE id = CAST(:g AS uuid) AND name <> :e RETURNING name"),
                          {"r": restricted, "g": as_uuid(group_id), "e": EVERYONE}).scalar_one_or_none()
            if r is None:
                raise NotFound("Group not found, or it cannot be changed")
            self.audit.record(actor, "group.restricted", group_id, client_ip=ip, details={"restricted": restricted}, conn=c)

    # --- access policies ------------------------------------------------------------------------
    def assignments(self) -> list[dict[str, Any]]:
        """Every source, plus folders and documents that have their own rule."""
        with self.db.transaction() as c:
            names = {r[0]: r[1] for r in c.execute(text("SELECT id::text, name FROM data_source"))}
            rows = c.execute(text("SELECT x.scope_type, x.scope_ref, g.id::text AS gid, g.name FROM acl_assignment x "
                                  "JOIN acl_group g ON g.id = x.group_id ORDER BY g.name")).all()
            docs = {r[0]: (r[1], r[2]) for r in c.execute(text(
                "SELECT d.id::text, d.data_source_id::text, d.path FROM document d WHERE d.id::text IN "
                "(SELECT scope_ref FROM acl_assignment WHERE scope_type = 'document')"))}
            people = {(r[0], r[1]) for r in c.execute(text("SELECT group_id::text, account_id::text FROM group_membership"))}
        out: dict[tuple[str, str], dict[str, Any]] = {
            ("source", sid): {"scope_type": "source", "scope_ref": sid, "label": n, "groups": []} for sid, n in names.items()}
        for r in rows:
            if r.scope_type == "folder":
                sid, _, path = r.scope_ref.partition(":")
                label = f"{names.get(sid, 'Deleted source')} {path}"
            elif r.scope_type == "document":
                sid, path = docs.get(r.scope_ref, ("", "deleted document"))
                label = f"{names.get(sid, 'Deleted source')} {path}"
            else:
                label = names.get(r.scope_ref, "Deleted source")
            e = out.setdefault((r.scope_type, r.scope_ref),
                               {"scope_type": r.scope_type, "scope_ref": r.scope_ref, "label": label, "groups": []})
            e["groups"].append({"id": r.gid, "name": r.name})
        for e in out.values():
            ids = {g["id"] for g in e["groups"]}
            e["people"] = len({a for g, a in people if g in ids})
        return sorted(out.values(), key=lambda e: e["label"].lower())

    def set_assignment(self, actor: str, scope_type: str, scope_ref: str, group_ids: Sequence[str],
                       ip: str | None = None) -> int:
        """Replace the groups of one source, folder or document. Returns how many documents are affected."""
        gids = sorted({as_uuid(g, "group_ids") for g in group_ids})
        validate_group_count(gids)
        with self.db.transaction() as c:
            c.execute(text("SELECT pg_advisory_xact_lock(7316202)"))  # policy changes apply one at a time
            if scope_type == "source":
                scope_ref = as_uuid(scope_ref, "scope_ref")
                where, params = "data_source_id = CAST(:s AS uuid)", {"s": scope_ref}
                found = c.execute(text("SELECT 1 FROM data_source WHERE id = CAST(:s AS uuid)"), params).first()
            elif scope_type == "folder":
                sid, _, path = scope_ref.partition(":")
                path = "/" + path.strip("/")
                sid = as_uuid(sid, "scope_ref")
                if path == "/" or "/../" in path + "/" or len(path) > 900:
                    raise _bad("scope_ref", "invalid_folder")
                scope_ref = f"{sid}:{path}"
                where, params = "data_source_id = CAST(:s AS uuid) AND starts_with(path, :p)", {"s": sid, "p": path + "/"}
                found = c.execute(text("SELECT 1 FROM data_source WHERE id = CAST(:s AS uuid)"), {"s": sid}).first()
            elif scope_type == "document":
                scope_ref = as_uuid(scope_ref, "scope_ref")
                where, params = "id = CAST(:d AS uuid)", {"d": scope_ref}
                found = c.execute(text("SELECT 1 FROM document WHERE id = CAST(:d AS uuid)"), params).first()
            else:
                raise _bad("scope_type", "unknown_scope")
            if found is None:
                raise NotFound("Source or document not found")
            n = c.execute(text("SELECT count(*) FROM acl_group WHERE id = ANY(CAST(:g AS uuid[]))"), {"g": gids}).scalar_one()
            if n != len(gids):
                raise _bad("group_ids", "unknown_group")
            c.execute(text("DELETE FROM acl_assignment WHERE scope_type = :t AND scope_ref = :r"), {"t": scope_type, "r": scope_ref})
            for g in gids:
                c.execute(text("INSERT INTO acl_assignment (scope_type, scope_ref, group_id) VALUES (:t, :r, CAST(:g AS uuid))"),
                          {"t": scope_type, "r": scope_ref, "g": g})
            count = self.refresh_documents(c, where, params)
            self.audit.record(actor, "acl.update", f"{scope_type}:{scope_ref}", client_ip=ip,
                              details={"group_ids": gids, "documents": count}, conn=c)
        return count

    def refresh_documents(self, c: Connection, where: str = "true", params: dict[str, Any] | None = None) -> int:
        """Recompute stored ACLs now (search re-checks them at once) and queue the update of the search index."""
        rows = c.execute(text("SELECT id::text AS id, data_source_id::text AS sid FROM document "  # noqa: S608 (fixed text)
                              f"WHERE deleted_at IS NULL AND {where}"), params or {}).all()
        for r in rows:
            materialize_document_acl(c, r.id)
            self.ledger.enqueue(c, "acl_update", r.sid, r.id)
        return len(rows)

    def make_private(self, c: Connection, source_id: str) -> None:
        """Remove all sharing of a source, for example when it is pointed at a different location."""
        c.execute(text("DELETE FROM acl_assignment WHERE (scope_type = 'source' AND scope_ref = :s) OR (scope_type = 'folder' "
                       "AND starts_with(scope_ref, :s || ':')) OR (scope_type = 'document' AND scope_ref IN "
                       "(SELECT id::text FROM document WHERE data_source_id = CAST(:s AS uuid)))"), {"s": source_id})
        self.refresh_documents(c, "data_source_id = CAST(:s AS uuid)", {"s": source_id})

    # --- exclusions -----------------------------------------------------------------------------
    def exclusions(self) -> list[str]:
        with self.db.transaction() as c:
            return [r[0] for r in c.execute(text("SELECT path_pattern FROM exclusion_policy ORDER BY 1"))]

    def set_exclusions(self, actor: str, patterns: Sequence[str], ip: str | None = None) -> int:
        """Matching documents leave the index; documents that no longer match are read again."""
        from enterprise_search.connectors.filters import matches_any

        pats = sorted({p.strip() for p in patterns})
        if len(pats) > 500:
            raise _bad("patterns", "too_many")
        for p in pats:
            if reason := validate_path_pattern(p):
                raise _bad("patterns", reason)
        changed = 0
        with self.db.transaction() as c:
            c.execute(text("DELETE FROM exclusion_policy"))
            for p in pats:
                c.execute(text("INSERT INTO exclusion_policy (path_pattern) VALUES (:p)"), {"p": p})
            for r in c.execute(text("SELECT id::text AS id, data_source_id::text AS sid, path, status FROM document "
                                    "WHERE deleted_at IS NULL")).all():
                hit = matches_any(r.path, pats)
                if hit and r.status != "excluded":
                    c.execute(text("UPDATE document SET status = 'excluded', status_reason = 'matches an exclusion' "
                                   "WHERE id = CAST(:i AS uuid)"), {"i": r.id})
                    self.ledger.enqueue(c, "delete", r.sid, r.id)
                    changed += 1
                elif not hit and r.status == "excluded":
                    c.execute(text("UPDATE document SET status = 'pending', status_reason = NULL, content_hash = NULL "
                                   "WHERE id = CAST(:i AS uuid)"), {"i": r.id})
                    self.ledger.enqueue(c, "ingest", r.sid, r.id)
                    changed += 1
            self.audit.record(actor, "exclusion.update", client_ip=ip, details={"patterns": pats, "documents": changed}, conn=c)
        return changed

    # --- sensitive patterns ---------------------------------------------------------------------
    def sensitive_patterns(self) -> list[dict[str, str]]:
        with self.db.transaction() as c:
            return [dict(r) for r in c.execute(text(
                "SELECT s.id::text, s.regex, s.group_id::text, g.name AS group_name FROM sensitive_pattern s "
                "JOIN acl_group g ON g.id = s.group_id ORDER BY g.name, s.regex")).mappings()]

    def set_sensitive_patterns(self, actor: str, items: Sequence[tuple[str, str]], ip: str | None = None) -> int:
        clean = [(validate_regex(rx), as_uuid(g, "group_id")) for rx, g in items]
        if len(clean) > 100:
            raise _bad("patterns", "too_many")
        with self.db.transaction() as c:
            known = {r[0] for r in c.execute(text("SELECT id::text FROM acl_group"))}
            if any(g not in known for _, g in clean):
                raise _bad("group_id", "unknown_group")
            c.execute(text("DELETE FROM sensitive_pattern"))
            for rx, g in clean:
                c.execute(text("INSERT INTO sensitive_pattern (regex, group_id) VALUES (:r, CAST(:g AS uuid))"), {"r": rx, "g": g})
            n = self.refresh_documents(c)
            self.audit.record(actor, "sensitive_pattern.update", client_ip=ip,
                              details={"count": len(clean), "patterns": [mask_pattern(r) for r, _ in clean]}, conn=c)
        return n

    # --- redaction ------------------------------------------------------------------------------
    def redactions(self) -> list[dict[str, str]]:
        with self.db.transaction() as c:
            rows = c.execute(text("SELECT id::text, pattern, replacement FROM redaction_rule ORDER BY created_at")).all()
        return [{"id": r[0], "pattern": mask_pattern(r[1]), "replacement": r[2]} for r in rows]

    def add_redaction(self, actor: str, pattern: str, replacement: str = "[REDACTED]", ip: str | None = None) -> str:
        validate_regex(pattern)
        if len(replacement) > 64:
            raise _bad("replacement", "too_long")
        with self.db.transaction() as c:
            rid = c.execute(text("INSERT INTO redaction_rule (pattern, replacement) VALUES (:p, :r) ON CONFLICT DO NOTHING "
                                 "RETURNING id::text"), {"p": pattern, "r": replacement}).scalar_one_or_none()
            if rid is None:
                raise Conflict("That rule exists already")
            self._reingest(c)
            self.audit.record(actor, "redaction.create", rid, client_ip=ip, details={"pattern": mask_pattern(pattern)}, conn=c)
        return str(rid)

    def delete_redaction(self, actor: str, rule_id: str, ip: str | None = None) -> None:
        with self.db.transaction() as c:
            if c.execute(text("DELETE FROM redaction_rule WHERE id = CAST(:i AS uuid)"), {"i": as_uuid(rule_id)}).rowcount != 1:
                raise NotFound("Rule not found")
            self._reingest(c)
            self.audit.record(actor, "redaction.delete", rule_id, client_ip=ip, conn=c)

    def _reingest(self, c: Connection) -> None:
        for r in c.execute(text("UPDATE document SET content_hash = NULL WHERE deleted_at IS NULL AND status IN ('indexed','failed') "
                                "RETURNING id::text AS id, data_source_id::text AS sid")).all():
            self.ledger.enqueue(c, "ingest", r.sid, r.id)
