"""Stored settings: validated as a whole, saved as a whole, cached briefly."""
import json
import time
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text

from enterprise_search.audit.service import AuditService
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import NotFound, ValidationFailed
from enterprise_search.settings.validators import Spec, validate_values

CACHE_S = 10.0
DEFAULTS: dict[str, Any] = {
    "search.rerank_top_n": 50, "search.relevance_threshold": 0.0, "search.rerank_timeout_seconds": 2.0,
    "limits.rate_limit_per_minute": 60, "limits.session_ttl_seconds": 28800,
    "generation.default_model_id": "", "generation.generation_timeout_seconds": 300,
    "security.record_query_text": False, "security.conversation_retention_days": 365,
    "security.audit_retention_days": 365,
    "branding.company_name": "", "branding.login_title": "", "branding.login_message": "",
    "branding.login_notice": "", "branding.support_contact": "",
}


class SettingsService:
    def __init__(self, db: Database, audit: AuditService, sections: Mapping[str, Mapping[str, Spec]]) -> None:
        self.db, self.audit, self.sections = db, audit, sections
        self._cache: tuple[float, dict[str, Any]] | None = None

    def _all(self) -> dict[str, Any]:
        if self._cache is None or time.monotonic() - self._cache[0] > CACHE_S:
            with self.db.transaction() as c:
                rows = c.execute(text("SELECT key, value FROM setting")).all()
            self._cache = (time.monotonic(), {**DEFAULTS, **{r[0]: r[1] for r in rows}})
        return self._cache[1]

    def get(self, key: str) -> Any:
        return self._all()[key]

    def section(self, name: str) -> dict[str, Any]:
        if name not in self.sections:
            raise NotFound("Unknown settings section")
        return {k: self.get(f"{name}.{k}") for k in self.sections[name]}

    def save(self, actor: str, name: str, values: Mapping[str, Any], client_ip: str | None = None) -> dict[str, Any]:
        if name not in self.sections:
            raise NotFound("Unknown settings section")
        errs = validate_values(self.sections[name], values, partial=True)
        if errs:
            raise ValidationFailed("Some settings are not valid", details=[e.as_detail() for e in errs])
        with self.db.transaction() as c:
            for k, v in values.items():
                c.execute(text("""INSERT INTO setting (key, value, updated_by) VALUES (:k, CAST(:v AS jsonb),
                                  CAST(:u AS uuid)) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
                                  updated_at = now(), updated_by = EXCLUDED.updated_by"""),
                          {"k": f"{name}.{k}", "v": json.dumps(v), "u": actor})
            self.audit.record(actor, "settings.update", name, client_ip=client_ip,
                              details={"fields": sorted(values)}, conn=c)
        self._cache = None
        return self.section(name)
