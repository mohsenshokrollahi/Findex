"""Routes for administrators."""
import asyncio
import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from enterprise_search.api.container import Container
from enterprise_search.api.deps import C, Id, Ip, Principal, allow
from enterprise_search.common.errors import AppError, NotFound, ValidationFailed
from enterprise_search.llm.adapters import OllamaAdmin

log = logging.getLogger(__name__)
router = APIRouter(prefix="/admin")


# --- models ---------------------------------------------------------------------------------------
class ModelIn(BaseModel):
    provider: str
    endpoint: str = Field(max_length=1024)
    identifier: str
    type: str
    display_name: str | None = Field(default=None, max_length=128)
    config: dict[str, Any] = {}
    concurrency_limit: int = 4


class ModelUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=128)
    config: dict[str, Any] = {}
    fallback_model_id: Id | None = None
    concurrency_limit: int | None = None


@router.get("/models")
def list_models(c: C, who: Principal = allow("model.manage")) -> list[dict[str, Any]]:
    return [{**m.__dict__, "name": m.label} for m in c.llm.registry.repo.all()]


@router.post("/models", status_code=201)
async def add_model(body: ModelIn, c: C, ip: Ip, who: Principal = allow("model.manage")) -> dict[str, Any]:
    m = await c.llm.registry.register(**body.model_dump(), actor=who.id, ip=ip)
    return {**m.__dict__, "name": m.label}


@router.put("/models/{mid}")
def update_model(mid: Id, body: ModelUpdate, c: C, ip: Ip, who: Principal = allow("model.manage")) -> dict[str, Any]:
    m = c.llm.registry.update(who.id, str(mid), ip=ip, **body.model_dump())
    return {**m.__dict__, "name": m.label}


@router.delete("/models/{mid}", status_code=204)
async def delete_model(mid: Id, c: C, ip: Ip, who: Principal = allow("model.manage")) -> None:
    m = await asyncio.to_thread(c.llm.registry.delete, who.id, str(mid), ip)
    if m.provider == "ollama" and m.identifier.startswith("upload-"):
        try:
            await OllamaAdmin(m.endpoint, c.llm.http()).delete(m.identifier)
        except AppError:
            log.warning("model %s is unregistered but its file could not be removed", m.identifier)


@router.post("/models/{mid}/enable", status_code=204)
def enable_model(mid: Id, c: C, ip: Ip, who: Principal = allow("model.manage")) -> None:
    c.llm.registry.set_enabled(who.id, str(mid), True, ip)


@router.post("/models/{mid}/disable", status_code=204)
def disable_model(mid: Id, c: C, ip: Ip, who: Principal = allow("model.manage")) -> None:
    c.llm.registry.set_enabled(who.id, str(mid), False, ip)


class UploadIn(BaseModel):
    filename: str
    display_name: str
    licence: str
    size_bytes: int


@router.get("/model-uploads/limits")
def upload_limits(c: C, who: Principal = allow("model.upload")) -> dict[str, int]:
    return c.uploads.limits()


@router.get("/model-uploads")
def list_uploads(c: C, who: Principal = allow("model.upload")) -> list[dict[str, Any]]:
    return c.uploads.list_uploads()


@router.post("/model-uploads", status_code=201)
def start_upload(body: UploadIn, c: C, ip: Ip, who: Principal = allow("model.upload")) -> dict[str, Any]:
    return c.uploads.create(who.id, **body.model_dump(), ip=ip)


@router.get("/model-uploads/{uid}")
def get_upload(uid: Id, c: C, who: Principal = allow("model.upload")) -> dict[str, Any]:
    return c.uploads.get(str(uid))


@router.delete("/model-uploads/{uid}", status_code=204)
def cancel_upload(uid: Id, c: C, ip: Ip, who: Principal = allow("model.upload")) -> None:
    c.uploads.cancel(who.id, str(uid), ip)


@router.put("/model-uploads/{uid}/chunk")
async def upload_chunk(uid: Id, request: Request, c: C, upload_offset: int = Header(ge=0),
                       who: Principal = allow("model.upload")) -> dict[str, Any]:
    return await c.uploads.append(str(uid), upload_offset, await request.body())


@router.post("/model-uploads/{uid}/complete", status_code=202)
async def complete_upload(uid: Id, c: C, who: Principal = allow("model.upload")) -> dict[str, Any]:
    return c.uploads.complete(who.id, str(uid))


# --- sources --------------------------------------------------------------------------------------
class SourceIn(BaseModel):
    name: str
    type: str
    config: dict[str, Any]
    password: str | None = Field(default=None, max_length=1024)
    options: dict[str, Any] = {}


class SourceUpdate(BaseModel):
    name: str
    config: dict[str, Any]
    password: str | None = Field(default=None, max_length=1024)
    options: dict[str, Any] = {}


@router.get("/sources")
def list_sources(c: C, who: Principal = allow("source.manage")) -> list[dict[str, Any]]:
    return c.connectors.list_sources()


@router.post("/sources", status_code=201)
def add_source(body: SourceIn, c: C, ip: Ip, tasks: BackgroundTasks, who: Principal = allow("source.manage")) -> dict[str, Any]:
    sid = c.connectors.create(who.id, body.name, body.type, body.config, body.password, body.options, ip)
    tasks.add_task(_scan, c, sid, who.id)
    return c.connectors.get(sid)


@router.put("/sources/{sid}")
def edit_source(sid: Id, body: SourceUpdate, c: C, ip: Ip, who: Principal = allow("source.manage")) -> dict[str, Any]:
    moved = c.connectors.update(who.id, str(sid), body.name, body.config, body.password, body.options, ip)
    return {**c.connectors.get(str(sid)), "sharing_removed": moved}


@router.delete("/sources/{sid}", status_code=204)
async def delete_source(sid: Id, c: C, ip: Ip, who: Principal = allow("source.manage")) -> None:
    keys = await asyncio.to_thread(c.connectors.delete_row, who.id, str(sid), ip)  # from here on nobody finds its documents
    for v in c.versions.existing():
        await c.store.delete(v.collection, {"data_source_id": str(sid)})
    for k in keys:
        await asyncio.to_thread(c.objects.delete, k)


@router.post("/sources/{sid}/enable", status_code=204)
def enable_source(sid: Id, c: C, ip: Ip, who: Principal = allow("source.manage")) -> None:
    c.connectors.set_enabled(who.id, str(sid), True, ip)


@router.post("/sources/{sid}/disable", status_code=204)
def disable_source(sid: Id, c: C, ip: Ip, who: Principal = allow("source.manage")) -> None:
    c.connectors.set_enabled(who.id, str(sid), False, ip)


@router.post("/sources/{sid}/test")
def test_source(sid: Id, c: C, who: Principal = allow("source.manage")) -> dict[str, Any]:
    r = c.connectors.test(str(sid))
    return {"ok": r.ok, "failure": r.failure, "detail": r.detail}


@router.post("/sources/{sid}/validate")
def validate_source(sid: Id, c: C, who: Principal = allow("source.manage")) -> dict[str, Any]:
    return dict(c.connectors.validate_access(str(sid)).__dict__)


def _scan(c: Container, sid: str, actor: str) -> None:
    try:
        c.sync.scan(sid, actor)
    except Exception as e:  # the reason is stored on the source and shown in the list
        log.warning("scan of %s failed: %s", sid, e)


@router.post("/sources/{sid}/sync", status_code=202)
def sync_source(sid: Id, c: C, tasks: BackgroundTasks, who: Principal = allow("source.manage")) -> dict[str, str]:
    c.connectors.row(str(sid))
    tasks.add_task(_scan, c, str(sid), who.id)
    return {"status": "started"}


@router.post("/sources/{sid}/consistency-check")
async def consistency(sid: Id, c: C, who: Principal = allow("source.manage")) -> dict[str, Any]:
    """Compare the passages the database expects with what the search index holds, and repair differences."""
    await asyncio.to_thread(c.connectors.row, str(sid))
    iv = c.versions.active()
    if iv is None:
        raise NotFound("There is no active index version")
    with c.db.transaction() as conn:
        want = {r[0]: r[1] for r in conn.execute(text(
            "SELECT d.id::text, count(r.chunk_id) FROM document d LEFT JOIN chunk_ref r ON r.document_id = d.id AND r.index_version_id = "
            "CAST(:v AS uuid) WHERE d.data_source_id = CAST(:s AS uuid) AND d.deleted_at IS NULL AND d.indexed_version IS NOT NULL "
            "GROUP BY d.id"), {"v": iv.id, "s": str(sid)})}
    have: dict[str, int] = {}
    for r in await c.store.query_by_filter(iv.collection, {"data_source_id": str(sid), "visible": True}, 1_000_000):
        have[r.document_id] = have.get(r.document_id, 0) + 1
    bad = sorted(d for d, n in want.items() if have.get(d, 0) != n)
    orphans = sorted(set(have) - set(want))
    for d in orphans:
        await c.store.delete(iv.collection, {"document_id": d})
    with c.db.transaction() as conn:
        for d in bad:
            conn.execute(text("UPDATE document SET content_hash = NULL WHERE id = CAST(:d AS uuid)"), {"d": d})
            c.ledger.enqueue(conn, "ingest", str(sid), d)
    return {"documents": len(want), "repaired": len(bad), "removed": len(orphans)}


# --- jobs, dashboard, usage -----------------------------------------------------------------------
@router.get("/jobs")
def jobs(c: C, state: str = "failed", who: Principal = allow("job.manage")) -> list[dict[str, Any]]:
    with c.db.transaction() as conn:
        return [dict(r) for r in conn.execute(text(
            "SELECT j.id::text, j.kind, j.state, j.attempt, j.error_reason, j.updated_at::text, s.name AS source, d.path FROM ingestion_job j "
            "JOIN data_source s ON s.id = j.data_source_id LEFT JOIN document d ON d.id = j.document_id WHERE j.state = :s "
            "ORDER BY j.updated_at DESC LIMIT 100"), {"s": state}).mappings()]


@router.post("/jobs/{jid}/retry")
def retry_job(jid: Id, c: C, ip: Ip, who: Principal = allow("job.manage")) -> dict[str, str]:
    j = c.ledger.manual_retry(str(jid))
    c.audit.record(who.id, "job.retry", j.id, client_ip=ip)
    try:
        c.publish(j.id, j.kind)
    except Exception:
        log.warning("broker unavailable; the scheduler will publish job %s", j.id)
    return {"state": j.state}


@router.get("/dashboard")
def dashboard(c: C, who: Principal = allow("dashboard.view")) -> dict[str, Any]:
    with c.db.transaction() as conn:
        def count(sql: str) -> dict[str, int]:
            return {r[0]: r[1] for r in conn.execute(text(sql))}

        docs = count("SELECT status, count(*) FROM document WHERE deleted_at IS NULL GROUP BY 1")
        job = count("SELECT state, count(*) FROM ingestion_job GROUP BY 1")
        problems = [dict(r) for r in conn.execute(text(
            "SELECT d.path, d.status, d.status_reason, s.name AS source FROM document d JOIN data_source s ON s.id = d.data_source_id WHERE "
            "d.deleted_at IS NULL AND d.status IN ('failed','quarantined','skipped') ORDER BY d.path LIMIT 100")).mappings()]
        failed = [dict(r) for r in conn.execute(text(
            "SELECT j.id::text, j.kind, j.error_reason, j.updated_at::text, s.name AS source, d.path FROM ingestion_job j JOIN data_source s "
            "ON s.id = j.data_source_id LEFT JOIN document d ON d.id = j.document_id WHERE j.state = 'failed' "
            "ORDER BY j.updated_at DESC LIMIT 100")).mappings()]
        fb = count("SELECT CASE WHEN rating > 0 THEN 'helpful' ELSE 'not_helpful' END, count(*) FROM feedback GROUP BY 1")
    return {"sources": c.connectors.list_sources(), "documents": docs, "jobs": job, "failed_jobs": failed, "problem_documents": problems,
            "feedback": fb, "models": [{"id": m.id, "name": m.label, "type": m.type, "enabled": m.enabled, "health": m.health_state}
                                       for m in c.llm.registry.repo.all()]}


@router.get("/usage")
def usage(c: C, days: int = 30, who: Principal = allow("dashboard.view")) -> dict[str, Any]:
    days = min(max(days, 1), 365)
    total = "sum(t.prompt_tokens + t.completion_tokens)::bigint AS tokens, count(*) AS answers, bool_or(t.estimated) AS estimated"
    since = "t.created_at > now() - make_interval(days => :d)"
    with c.db.transaction() as conn:
        def q(sql: str) -> list[dict[str, Any]]:
            return [dict(r) for r in conn.execute(text(sql), {"d": days}).mappings()]

        return {"days": days,
                "per_day": q(f"SELECT (t.created_at AT TIME ZONE 'UTC')::date::text AS day, {total} FROM token_usage t WHERE {since} GROUP BY 1 ORDER BY 1"),  # noqa: S608
                "per_user": q(f"SELECT a.username, {total} FROM token_usage t JOIN account a ON a.id = t.account_id WHERE {since} "  # noqa: S608
                              "GROUP BY 1 ORDER BY 2 DESC LIMIT 20"),
                "per_model": q(f"SELECT COALESCE(m.config->>'display_name', m.identifier, 'Removed model') AS model, {total} FROM token_usage t "  # noqa: S608
                               f"LEFT JOIN model m ON m.id = t.model_id WHERE {since} GROUP BY 1 ORDER BY 2 DESC")}


# --- index versions and evaluation ----------------------------------------------------------------
class VersionIn(BaseModel):
    model_id: Id


@router.get("/index-versions")
def index_versions(c: C, who: Principal = allow("index_version.manage")) -> list[dict[str, Any]]:
    c.versions.refresh_building()
    return c.versions.list()


@router.post("/index-versions", status_code=201)
async def build_version(body: VersionIn, c: C, who: Principal = allow("index_version.manage")) -> dict[str, str]:
    m = c.llm.registry.repo.get(str(body.model_id))
    if m.type != "embedding":
        raise ValidationFailed("Choose an embedding model", details=[{"field": "model_id", "reason": "not_an_embedding_model"}])
    dim = len((await c.llm.embed(m.id, ["dimension check"]))[0])
    return {"id": await c.versions.create(who.id, m.id, dim, model_identifier=m.identifier)}


@router.post("/index-versions/{vid}/activate", status_code=204)
async def activate(vid: Id, c: C, who: Principal = allow("index_version.manage")) -> None:
    await c.versions.activate(who.id, str(vid))


@router.post("/index-versions/{vid}/rollback", status_code=204)
async def rollback(vid: Id, c: C, who: Principal = allow("index_version.manage")) -> None:
    await c.versions.rollback(who.id, str(vid))


class EvalQuery(BaseModel):
    query: str
    relevant_document_ids: list[Id] = Field(max_length=100)


class EvalIn(BaseModel):
    name: str
    queries: list[EvalQuery] = Field(max_length=500)


@router.post("/evaluations", status_code=201)
async def evaluate(body: EvalIn, c: C, who: Principal = allow("evaluation.run")) -> dict[str, str]:
    return {"id": await c.evaluation.run(who.id, body.name, [(q.query, [str(d) for d in q.relevant_document_ids]) for q in body.queries])}


@router.get("/evaluations/{rid}")
def evaluation(rid: Id, c: C, who: Principal = allow("evaluation.run")) -> dict[str, Any]:
    return c.evaluation.get(str(rid))


# --- people ---------------------------------------------------------------------------------------
class UserIn(BaseModel):
    username: str
    password: str
    role: str = "user"
    group_ids: list[Id] = Field(default=[], max_length=100)


class RoleIn(BaseModel):
    role: str


class GroupsIn(BaseModel):
    group_ids: list[Id] = Field(max_length=100)


class PasswordIn(BaseModel):
    password: str


class GroupIn(BaseModel):
    name: str


@router.get("/users")
def users(c: C, who: Principal = allow("user.manage")) -> list[dict[str, Any]]:
    return c.accounts.list_accounts()


@router.post("/users", status_code=201)
def add_user(body: UserIn, c: C, ip: Ip, who: Principal = allow("user.manage")) -> dict[str, Any]:
    return c.accounts.create(who.id, body.username, body.password, body.role, [str(g) for g in body.group_ids], ip)


@router.put("/users/{uid}/roles")
def set_role(uid: Id, body: RoleIn, c: C, ip: Ip, who: Principal = allow("role.assign")) -> dict[str, Any]:
    return {"pending": c.accounts.set_role(who.id, str(uid), body.role, ip)}


@router.put("/users/{uid}/groups")
def set_groups(uid: Id, body: GroupsIn, c: C, ip: Ip, who: Principal = allow("user.manage")) -> dict[str, Any]:
    return {"pending": c.accounts.set_groups(who.id, str(uid), [str(g) for g in body.group_ids], ip)}


@router.post("/users/{uid}/password")
def reset_password(uid: Id, body: PasswordIn, c: C, ip: Ip, who: Principal = allow("user.password_reset")) -> dict[str, bool]:
    return {"pending": not c.accounts.reset_password(who.id, str(uid), body.password, ip)}


@router.delete("/users/{uid}", status_code=204)
def delete_user(uid: Id, c: C, ip: Ip, who: Principal = allow("user.manage")) -> None:
    c.accounts.delete(who.id, str(uid), ip)


@router.get("/acl-groups")
def groups(c: C, who: Principal = allow("user.manage")) -> list[dict[str, Any]]:
    return c.policies.groups()


@router.post("/acl-groups", status_code=201)
def add_group(body: GroupIn, c: C, ip: Ip, who: Principal = allow("user.manage")) -> dict[str, Any]:
    return c.policies.create_group(who.id, body.name, ip)


# --- settings -------------------------------------------------------------------------------------
@router.get("/settings/{section}")
def get_settings(section: str, c: C, who: Principal = allow("settings.manage")) -> dict[str, Any]:
    return c.settings.section(section)


@router.put("/settings/{section}")
def put_settings(section: str, body: dict[str, Any], c: C, ip: Ip, who: Principal = allow("settings.manage")) -> dict[str, Any]:
    if section == "security":  # recording questions and how long the audit log lives are Data_Security decisions
        raise ValidationFailed("Data security manages these settings under Retention")
    return c.settings.save(who.id, section, body, ip)
