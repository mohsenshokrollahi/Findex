"""Routes for data security officers."""
from datetime import date
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from enterprise_search.api.deps import C, Id, Ip, Principal, allow
from enterprise_search.api.exports import to_csv

router = APIRouter(prefix="/security")


class AclIn(BaseModel):
    scope_type: str
    scope_ref: str = Field(max_length=1024)
    group_ids: list[Id] = Field(max_length=100)


@router.get("/acl")
def acl(c: C, who: Principal = allow("acl_policy.manage")) -> dict[str, Any]:
    return {"policies": c.policies.assignments(), "groups": c.policies.groups()}


@router.put("/acl")
def set_acl(body: AclIn, c: C, ip: Ip, who: Principal = allow("acl_policy.manage")) -> dict[str, int]:
    return {"documents": c.policies.set_assignment(who.id, body.scope_type, body.scope_ref, [str(g) for g in body.group_ids], ip)}


class RestrictedIn(BaseModel):
    restricted: bool


@router.put("/groups/{gid}/restricted", status_code=204)
def set_restricted(gid: Id, body: RestrictedIn, c: C, ip: Ip, who: Principal = allow("acl_policy.manage")) -> None:
    c.policies.set_restricted(who.id, str(gid), body.restricted, ip)


@router.get("/approvals")
def approvals(c: C, who: Principal = allow("acl_policy.manage")) -> list[dict[str, Any]]:
    return c.accounts.requests()


@router.post("/approvals/{rid}/approve", status_code=204)
def approve(rid: Id, c: C, ip: Ip, who: Principal = allow("acl_policy.manage")) -> None:
    c.accounts.decide(who.id, str(rid), True, ip)


@router.post("/approvals/{rid}/reject", status_code=204)
def reject(rid: Id, c: C, ip: Ip, who: Principal = allow("acl_policy.manage")) -> None:
    c.accounts.decide(who.id, str(rid), False, ip)


@router.get("/audit")
def audit(c: C, user_id: Id | None = None, action: str | None = None, outcome: str | None = None, date_from: date | None = None,
          date_to: date | None = None, before_id: int | None = None, limit: int = 100,
          who: Principal = allow("audit.read")) -> list[dict[str, Any]]:
    return c.audit.query(user_id=str(user_id) if user_id else None, action=action or None, outcome=outcome or None, date_from=date_from,
                         date_to=date_to, before_id=before_id, limit=min(max(limit, 1), 500))


class AuditExport(BaseModel):
    action: str | None = None
    outcome: str | None = None
    date_from: date | None = None
    date_to: date | None = None


@router.post("/audit/export")
def audit_export(body: AuditExport, c: C, ip: Ip, who: Principal = allow("audit.export")) -> Response:
    rows = c.audit.query(**body.model_dump(), limit=50_000)
    c.audit.record(who.id, "audit.export", client_ip=ip, details={"rows": len(rows)})
    cols = ("id", "ts_utc", "username", "action", "target", "outcome", "client_ip", "details")
    return Response(to_csv(cols, ([r[k] for k in cols] for r in rows)), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="findex-audit.csv"'})


class Subject(BaseModel):
    username: str


@router.post("/dsr/access")
def dsr_access(body: Subject, c: C, ip: Ip, who: Principal = allow("dsr.process")) -> dict[str, Any]:
    return c.privacy.export(who.id, body.username, ip)


@router.post("/dsr/deletion", status_code=202)
def dsr_deletion(body: Subject, c: C, ip: Ip, who: Principal = allow("dsr.process")) -> dict[str, int]:
    return c.privacy.erase(who.id, body.username, ip)


@router.get("/retention")
def get_retention(c: C, who: Principal = allow("retention.manage")) -> dict[str, Any]:
    return c.settings.section("security")


@router.put("/retention")
def retention(body: dict[str, Any], c: C, ip: Ip, who: Principal = allow("retention.manage")) -> dict[str, Any]:
    return c.settings.save(who.id, "security", body, ip)


class Patterns(BaseModel):
    patterns: list[str]


@router.get("/exclusions")
def exclusions(c: C, who: Principal = allow("exclusion.manage")) -> dict[str, list[str]]:
    return {"patterns": c.policies.exclusions()}


@router.put("/exclusions")
def set_exclusions(body: Patterns, c: C, ip: Ip, who: Principal = allow("exclusion.manage")) -> dict[str, int]:
    return {"documents": c.policies.set_exclusions(who.id, body.patterns, ip)}


class SensitiveItem(BaseModel):
    regex: str
    group_id: Id


class SensitiveIn(BaseModel):
    patterns: list[SensitiveItem]


@router.get("/sensitive-patterns")
def sensitive(c: C, who: Principal = allow("sensitive_pattern.manage")) -> list[dict[str, str]]:
    return c.policies.sensitive_patterns()


@router.put("/sensitive-patterns")
def set_sensitive(body: SensitiveIn, c: C, ip: Ip, who: Principal = allow("sensitive_pattern.manage")) -> dict[str, int]:
    return {"documents": c.policies.set_sensitive_patterns(who.id, [(p.regex, str(p.group_id)) for p in body.patterns], ip)}


class RedactionIn(BaseModel):
    pattern: str
    replacement: str = "[REDACTED]"


@router.get("/redactions")
def redactions(c: C, who: Principal = allow("sensitive_pattern.manage")) -> list[dict[str, str]]:
    return c.policies.redactions()


@router.post("/redactions", status_code=201)
def add_redaction(body: RedactionIn, c: C, ip: Ip, who: Principal = allow("sensitive_pattern.manage")) -> dict[str, str]:
    return {"id": c.policies.add_redaction(who.id, body.pattern, body.replacement, ip)}


@router.delete("/redactions/{rid}", status_code=204)
def delete_redaction(rid: Id, c: C, ip: Ip, who: Principal = allow("sensitive_pattern.manage")) -> None:
    c.policies.delete_redaction(who.id, str(rid), ip)
