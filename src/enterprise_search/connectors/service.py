"""Data sources: validation, storage, connection tests (R7). New sources are private until Data security shares them."""
import json
import os
import re
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text

from enterprise_search.audit.service import AuditService
from enterprise_search.authz.policy_service import PolicyService, as_uuid
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import Conflict, NotFound, ValidationFailed
from enterprise_search.common.netguard import check_source_host
from enterprise_search.common.ports.types import AccessResult, ConnectionResult
from enterprise_search.common.secret import Secret
from enterprise_search.connectors.base import BaseConnector, ConnectorPathError
from enterprise_search.connectors.factory import CONFIG_FIELDS, ConnectorFactory
from enterprise_search.connectors.local import check_root
from enterprise_search.secrets.store import MASK, PostgresSecretStore
from enterprise_search.settings.validators import FieldError, Spec, validate_values

FIELDS: dict[str, Spec] = {
    "scan_schedule": Spec("schedule"),
    "reconcile_interval": Spec("int", lo=300, hi=86400),
    "include_patterns": Spec("patterns"), "exclude_patterns": Spec("patterns"),
    "extension_allowlist": Spec("patterns"), "tags": Spec("patterns", max_items=50),
    "chunk_target_tokens": Spec("int", lo=100, hi=8000), "chunk_overlap_pct": Spec("int", lo=0, hi=50),
    "max_file_mb": Spec("int", lo=1, hi=500), "event_enabled": Spec("bool"),
}
_ARRAYS = ("include_patterns", "exclude_patterns", "extension_allowlist", "tags")
_COLS = ("id::text, name, type, config, secret_ref, scan_schedule, reconcile_interval, include_patterns, exclude_patterns, "
         "extension_allowlist, tags, chunk_target_tokens, chunk_overlap_pct, max_file_mb, status, last_success_scan_at, "
         "last_scan_at, last_error, event_enabled")


class ConnectorService:
    def __init__(self, db: Database, factory: ConnectorFactory, secret_store: PostgresSecretStore, policies: PolicyService,
                 audit: AuditService, data_host_dir: str | None = None) -> None:
        self.db, self.factory, self.secrets, self.policies, self.audit = db, factory, secret_store, policies, audit
        self.data_host_dir = data_host_dir.rstrip("/") if data_host_dir else None

    def translate(self, path: str) -> str:
        """Paths as seen on the host become the paths this container sees."""
        p = path.strip()
        if self.data_host_dir and (p == self.data_host_dir or p.startswith(self.data_host_dir + "/")):
            return "/data" + p[len(self.data_host_dir):]
        m = re.search(r"/deploy/data(/.*)?$", p)
        return "/data" + (m.group(1) or "") if m else p

    def _validate(self, type_: str, config: Mapping[str, Any], options: Mapping[str, Any]) -> dict[str, Any]:
        errs: list[FieldError] = []
        if type_ not in CONFIG_FIELDS:
            raise ValidationFailed("Unknown source type", details=[{"field": "type", "reason": "unknown_type"}])
        required, optional = CONFIG_FIELDS[type_]
        cfg = {k: v for k, v in config.items() if v not in (None, "")}
        errs += [FieldError(f"config.{k}", "required") for k in sorted(required - set(cfg))]
        errs += [FieldError(f"config.{k}", "unknown_field") for k in sorted(set(cfg) - required - optional)]
        for k, v in cfg.items():
            ok = (isinstance(v, bool) if k == "tls" else isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 65535
                  if k == "port" else isinstance(v, str) and len(v) <= 1024 and not any(ord(ch) < 32 for ch in v))
            if not ok:
                errs.append(FieldError(f"config.{k}", "invalid"))
        errs += validate_values(FIELDS, options, partial=True)
        if not errs and type_ in ("local_folder", "nfs"):
            cfg["path"] = os.path.normpath(self.translate(cfg["path"]))
            try:
                check_root(cfg["path"], self.factory.roots)
                if type_ == "local_folder" and not os.path.isdir(cfg["path"]):
                    errs.append(FieldError("config.path", "folder_not_found"))
            except ConnectorPathError:
                errs.append(FieldError("config.path", "outside_allowed_folders"))
        elif not errs:
            try:
                check_source_host(cfg["host"], platform_hosts=self.factory.platform_hosts, allow=self.factory.host_allowlist)
            except ValidationFailed as e:
                errs.append(FieldError("config.host", e.details[0]["reason"]))
            except OSError:
                errs.append(FieldError("config.host", "host_not_found"))
        if errs:
            raise ValidationFailed("Some fields are not valid", details=[e.as_detail() for e in errs])
        return cfg

    @staticmethod
    def _name(name: str) -> str:
        n = name.strip()
        if not 1 <= len(n) <= 255:
            raise ValidationFailed("A name is required", details=[{"field": "name", "reason": "length_1_to_255"}])
        return n

    @staticmethod
    def _public(r: Mapping[str, Any]) -> dict[str, Any]:
        d = dict(r)
        d["password"] = MASK if d.pop("secret_ref") else None
        for k in ("last_success_scan_at", "last_scan_at"):
            d[k] = d[k] and d[k].isoformat()
        s = d["scan_schedule"]
        d["scan_schedule"] = json.loads(s) if s and s.startswith("{") else s
        return d

    def row(self, source_id: str) -> dict[str, Any]:
        with self.db.transaction() as c:
            r = c.execute(text(f"SELECT {_COLS} FROM data_source WHERE id = CAST(:i AS uuid)"),  # noqa: S608 (constant)
                          {"i": as_uuid(source_id)}).mappings().one_or_none()
        if r is None:
            raise NotFound("Data source not found")
        return dict(r)

    def get(self, source_id: str) -> dict[str, Any]:
        return self._public(self.row(source_id))

    def list_sources(self) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            rows = c.execute(text(f"SELECT {_COLS} FROM data_source ORDER BY name")).mappings().all()  # noqa: S608
            docs = {r[0]: (r[1], r[2]) for r in c.execute(text(
                "SELECT data_source_id::text, count(*) FILTER (WHERE status = 'indexed'), count(*) FROM document "
                "WHERE deleted_at IS NULL GROUP BY 1"))}
            busy = {r[0]: r[1] for r in c.execute(text("SELECT data_source_id::text, count(*) FROM ingestion_job "
                                                       "WHERE state IN ('queued','running') GROUP BY 1"))}
            shared: dict[str, list[str]] = {}
            for sid, name in c.execute(text("SELECT x.scope_ref, g.name FROM acl_assignment x JOIN acl_group g ON g.id = x.group_id "
                                            "WHERE x.scope_type = 'source' ORDER BY g.name")):
                shared.setdefault(sid, []).append(name)
        return [{**self._public(dict(r)), "documents_indexed": docs.get(r["id"], (0, 0))[0], "documents": docs.get(r["id"], (0, 0))[1],
                 "jobs_open": busy.get(r["id"], 0), "shared_with": shared.get(r["id"], [])} for r in rows]

    @staticmethod
    def _column(k: str, v: Any) -> Any:
        if k == "scan_schedule" and isinstance(v, Mapping):
            return json.dumps(dict(v))
        return list(v) if k in _ARRAYS else v

    def create(self, actor: str, name: str, type_: str, config: Mapping[str, Any], password: str | None = None,
               options: Mapping[str, Any] | None = None, ip: str | None = None) -> str:
        opts = {k: v for k, v in (options or {}).items() if v is not None}
        opts.setdefault("scan_schedule", {"interval_seconds": 900})
        name, cfg = self._name(name), self._validate(type_, config, opts)
        cols = "".join(f", {k}" for k in opts)  # keys were checked against FIELDS
        vals = "".join(f", :{k}" for k in opts)
        with self.db.transaction() as c:
            sid = c.execute(text(f"INSERT INTO data_source (name, type, config{cols}) VALUES (:n, :t, CAST(:cfg AS jsonb){vals}) "  # noqa: S608
                                 "ON CONFLICT (name) DO NOTHING RETURNING id::text"),
                            {"n": name, "t": type_, "cfg": json.dumps(cfg), **{k: self._column(k, v) for k, v in opts.items()}}
                            ).scalar_one_or_none()
            if sid is None:
                raise Conflict("A source with that name exists", details=[{"field": "name", "reason": "taken"}])
            if password:
                self._store_password(c, sid, password)
            self.audit.record(actor, "source.create", sid, client_ip=ip, details={"name": name, "type": type_, "config": cfg}, conn=c)
        return str(sid)

    def _store_password(self, c: Any, sid: str, password: str) -> None:
        self.secrets.put_in(c, f"source:{sid}", password)
        c.execute(text("UPDATE data_source SET secret_ref = :r WHERE id = CAST(:i AS uuid)"), {"r": f"source:{sid}", "i": sid})

    def update(self, actor: str, source_id: str, name: str, config: Mapping[str, Any], password: str | None = None,
               options: Mapping[str, Any] | None = None, ip: str | None = None) -> bool:
        """Returns True when the location changed, which removes all sharing: the new place needs its own decision."""
        old = self.row(source_id)
        opts = {k: v for k, v in (options or {}).items() if v is not None}
        name, cfg = self._name(name), self._validate(old["type"], config, opts)
        where = ("host", "share", "path")
        moved = any((cfg.get(k) or "") != (old["config"].get(k) or "") for k in where)
        login_changed = moved or cfg.get("username") != old["config"].get("username")
        if old["secret_ref"] and login_changed and password in (None, "", MASK):
            # otherwise a changed host would receive a password the administrator cannot see
            raise ValidationFailed("Enter the password again after changing the server or user name",
                                   details=[{"field": "password", "reason": "required"}])
        sets = "".join(f", {k} = :{k}" for k in opts)
        with self.db.transaction() as c:
            if c.execute(text("SELECT 1 FROM data_source WHERE name = :n AND id <> CAST(:i AS uuid)"),
                         {"n": name, "i": source_id}).first():
                raise Conflict("A source with that name exists", details=[{"field": "name", "reason": "taken"}])
            c.execute(text(f"UPDATE data_source SET name = :n, config = CAST(:cfg AS jsonb), last_error = NULL{sets} "  # noqa: S608
                           "WHERE id = CAST(:i AS uuid)"),
                      {"n": name, "cfg": json.dumps(cfg), "i": source_id, **{k: self._column(k, v) for k, v in opts.items()}})
            if password and password != MASK:
                self._store_password(c, source_id, password)
            if moved:
                self.policies.make_private(c, source_id)
            self.audit.record(actor, "source.update", source_id, client_ip=ip, details={"name": name, "config": cfg, "moved": moved}, conn=c)
        return moved

    def set_enabled(self, actor: str, source_id: str, enabled: bool, ip: str | None = None) -> None:
        self.row(source_id)
        with self.db.transaction() as c:
            c.execute(text("UPDATE data_source SET status = :s, last_error = NULL WHERE id = CAST(:i AS uuid)"),
                      {"s": "enabled" if enabled else "disabled", "i": source_id})
            self.audit.record(actor, "source.enable" if enabled else "source.disable", source_id, client_ip=ip, conn=c)

    def delete_row(self, actor: str, source_id: str, ip: str | None = None) -> list[str]:
        """Remove the source. Returns the stored-text keys and leaves the search index to the caller."""
        self.row(source_id)
        with self.db.transaction() as c:
            keys = [r[0] for r in c.execute(text("SELECT extracted_text_key FROM document WHERE data_source_id = CAST(:i AS uuid) "
                                                 "AND extracted_text_key IS NOT NULL"), {"i": source_id})]
            c.execute(text("DELETE FROM acl_assignment WHERE (scope_type = 'source' AND scope_ref = :s) OR (scope_type = 'folder' AND "
                           "starts_with(scope_ref, :s || ':')) OR (scope_type = 'document' AND scope_ref IN (SELECT id::text FROM "
                           "document WHERE data_source_id = CAST(:s AS uuid)))"), {"s": source_id})
            c.execute(text("DELETE FROM secret WHERE ref = :r"), {"r": f"source:{source_id}"})
            c.execute(text("DELETE FROM data_source WHERE id = CAST(:i AS uuid)"), {"i": source_id})
            self.audit.record(actor, "source.delete", source_id, client_ip=ip, details={"documents": len(keys)}, conn=c)
        return keys

    def connector(self, source: Mapping[str, Any]) -> BaseConnector:
        pw = Secret(self.secrets.get(source["secret_ref"])) if source.get("secret_ref") else None
        return self.factory.build(source["type"], source["config"], pw)

    def test(self, source_id: str) -> ConnectionResult:
        return self.connector(self.row(source_id)).test_connection()

    def validate_access(self, source_id: str) -> AccessResult:
        return self.connector(self.row(source_id)).validate_access()
