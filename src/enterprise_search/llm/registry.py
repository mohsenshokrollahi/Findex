"""Registered models (R3). Endpoints are limited to configured hosts because they receive document text."""
import json
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from enterprise_search.audit.service import AuditService
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import Conflict, DependencyUnavailable, NotFound, ValidationFailed
from enterprise_search.common.netguard import check_model_endpoint
from enterprise_search.common.ports.types import HealthResult
from enterprise_search.llm.config import ConfigSnapshot, ModelConfig, validate_model_config, validate_registration

PROVIDERS = {"ollama": ("generation",), "vllm": ("generation",), "tei": ("embedding", "rerank")}
_COLS = ("id::text, provider, endpoint, identifier, type, enabled, health_state, config, fallback_model_id::text, "
         "concurrency_limit, queue_max, queue_timeout_s, config_version")


@dataclass(frozen=True)
class ModelRecord:
    id: str
    provider: str
    endpoint: str
    identifier: str
    type: str
    enabled: bool
    health_state: str
    config: dict[str, Any]
    fallback_model_id: str | None
    concurrency_limit: int
    queue_max: int
    queue_timeout_s: int
    config_version: int

    @property
    def label(self) -> str:
        return str(self.config.get("display_name") or self.identifier)

    def snapshot(self) -> ConfigSnapshot:
        cfg = {k: v for k, v in self.config.items() if k in ModelConfig.__dataclass_fields__}
        return ConfigSnapshot(self.id, self.config_version, ModelConfig.from_dict(cfg), self.enabled, self.fallback_model_id)


class ModelRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    def _rows(self, where: str = "true", params: dict[str, Any] | None = None) -> list[ModelRecord]:
        with self.db.transaction() as c:
            return [ModelRecord(*r) for r in c.execute(text(f"SELECT {_COLS} FROM model WHERE {where} ORDER BY identifier"),  # noqa: S608
                                                       params or {})]

    def all(self, type_: str | None = None) -> list[ModelRecord]:
        return self._rows("CAST(:t AS text) IS NULL OR type = :t", {"t": type_})

    def find(self, provider: str, identifier: str) -> ModelRecord | None:
        return next(iter(self._rows("provider = :p AND identifier = :i", {"p": provider, "i": identifier})), None)

    def get(self, model_id: str) -> ModelRecord:
        rows = self._rows("id::text = :i", {"i": model_id})
        if not rows:
            raise NotFound("Model not found")
        return rows[0]

    def set_health(self, model_id: str, h: HealthResult) -> None:
        state = "healthy" if h.healthy else "unhealthy"
        with self.db.transaction() as c:
            c.execute(text("UPDATE model SET health_state = :s WHERE id = CAST(:i AS uuid)"), {"s": state, "i": model_id})
            c.execute(text("INSERT INTO model_health (model_id, result, latency_ms) VALUES (CAST(:i AS uuid), :s, :l)"),
                      {"i": model_id, "s": state, "l": h.latency_ms})


Probe = Callable[[str, str, str], Awaitable[HealthResult]]  # provider, endpoint, identifier


class ModelRegistry:
    def __init__(self, repo: ModelRepo, audit: AuditService, probe: Probe, allowed_hosts: Iterable[str]) -> None:
        self.repo, self.audit, self.probe, self.allowed_hosts = repo, audit, probe, set(allowed_hosts)

    async def register(self, *, provider: str, endpoint: str, identifier: str, type: str,  # noqa: A002
                       config: Mapping[str, Any] | None = None, display_name: str | None = None, concurrency_limit: int = 4,
                       actor: str | None = "bootstrap", ip: str | None = None) -> ModelRecord:
        cfg = dict(config or {})
        errs = [e.as_detail() for e in validate_registration(identifier, type, cfg)]
        if type not in PROVIDERS.get(provider, ()):
            errs.append({"field": "provider", "reason": "does_not_offer_this_type"})
        if isinstance(concurrency_limit, bool) or not 1 <= concurrency_limit <= 1000:
            errs.append({"field": "concurrency_limit", "reason": "out_of_range"})
        if errs:
            raise ValidationFailed("Some fields are not valid", details=errs)
        check_model_endpoint(endpoint, self.allowed_hosts)
        health = await self.probe(provider, endpoint, identifier)
        if not health.healthy:
            raise DependencyUnavailable(f"The model server did not answer: {health.detail}")
        full = {**ModelConfig.from_dict(cfg).as_dict(), **({"display_name": display_name} if display_name else {})}
        with self.repo.db.transaction() as c:
            mid = c.execute(text("INSERT INTO model (provider, endpoint, identifier, type, enabled, health_state, config, "
                                 "concurrency_limit) VALUES (:p, :e, :i, :t, true, 'healthy', CAST(:c AS jsonb), :n) "
                                 "ON CONFLICT DO NOTHING RETURNING id::text"),
                            {"p": provider, "e": endpoint, "i": identifier, "t": type, "c": json.dumps(full),
                             "n": concurrency_limit}).scalar_one_or_none()
            if mid is None:
                raise Conflict("This model is already registered")
            self.audit.record(actor, "model.register", mid, client_ip=ip, details={"identifier": identifier, "endpoint": endpoint}, conn=c)
        return self.repo.get(str(mid))

    def update(self, actor: str, model_id: str, *, config: Mapping[str, Any], display_name: str | None = None,
               fallback_model_id: str | None = None, concurrency_limit: int | None = None, ip: str | None = None) -> ModelRecord:
        rec = self.repo.get(model_id)
        merged = {**{k: v for k, v in rec.config.items() if k in ModelConfig.__dataclass_fields__}, **config}
        errs = [e.as_detail() for e in validate_model_config(merged)]
        if concurrency_limit is not None and not 1 <= concurrency_limit <= 1000:
            errs.append({"field": "concurrency_limit", "reason": "out_of_range"})
        if fallback_model_id:
            fb = next((m for m in self.repo.all("generation") if m.id == fallback_model_id), None)
            if fb is None or fb.id == rec.id:
                errs.append({"field": "fallback_model_id", "reason": "not_a_valid_fallback"})
        if errs:
            raise ValidationFailed("Some fields are not valid", details=errs)
        name = display_name if display_name is not None else rec.config.get("display_name")
        full = {**merged, **({"display_name": str(name)[:128]} if name else {})}
        with self.repo.db.transaction() as c:
            c.execute(text("UPDATE model SET config = CAST(:c AS jsonb), fallback_model_id = CAST(:f AS uuid), "
                           "concurrency_limit = :n, config_version = config_version + 1 WHERE id = CAST(:i AS uuid)"),
                      {"c": json.dumps(full), "f": fallback_model_id or None, "n": concurrency_limit or rec.concurrency_limit, "i": rec.id})
            self.audit.record(actor, "model.update", rec.id, client_ip=ip, conn=c)
        return self.repo.get(rec.id)

    def set_enabled(self, actor: str, model_id: str, enabled: bool, ip: str | None = None) -> None:
        rec = self.repo.get(model_id)
        if not enabled:
            self._not_in_use(rec)
        with self.repo.db.transaction() as c:
            c.execute(text("UPDATE model SET enabled = :e WHERE id = CAST(:i AS uuid)"), {"e": enabled, "i": rec.id})
            self.audit.record(actor, "model.enable" if enabled else "model.disable", rec.id, client_ip=ip, conn=c)

    def _not_in_use(self, rec: ModelRecord) -> None:
        with self.repo.db.transaction() as c:
            if c.execute(text("SELECT 1 FROM index_version WHERE embedding_model_id = CAST(:i AS uuid)"), {"i": rec.id}).first():
                raise Conflict("The search index uses this model")

    def delete(self, actor: str, model_id: str, ip: str | None = None) -> ModelRecord:
        rec = self.repo.get(model_id)
        self._not_in_use(rec)
        with self.repo.db.transaction() as c:
            c.execute(text("DELETE FROM model WHERE id = CAST(:i AS uuid)"), {"i": rec.id})
            self.audit.record(actor, "model.delete", rec.id, client_ip=ip, details={"identifier": rec.identifier}, conn=c)
        return rec
