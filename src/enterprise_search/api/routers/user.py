"""Routes for everyone who can sign in."""
import asyncio
import json
from typing import Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.responses import StreamingResponse

from enterprise_search.api.deps import COOKIE, C, Id, Ip, Me, Principal, allow, limit_login
from enterprise_search.api.exports import conversation_csv, conversation_pdf
from enterprise_search.api.settings_schema import BRANDING_KEYS
from enterprise_search.api.sse import sse_response
from enterprise_search.auth.service import LoginResult
from enterprise_search.authz.roles import PERMISSIONS, Role
from enterprise_search.common.errors import Conflict, NotFound, ValidationFailed
from enterprise_search.common.tracing import current_trace_id
from enterprise_search.search.query import filters_from_dict

router = APIRouter()


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)
    code: str | None = Field(default=None, max_length=16)


class MfaSetup(BaseModel):
    setup_token: str = Field(max_length=128)
    code: str = Field(max_length=16)


def _session(response: Response, request: Request, c: C, r: LoginResult) -> dict[str, Any]:
    if r.token is None:
        return {"status": "mfa_setup", "setup_token": r.setup_token, "secret": r.mfa_secret, "otpauth_uri": r.otpauth_uri}
    if old := request.cookies.get(COOKIE):
        c.sessions.revoke(old)
    response.set_cookie(COOKIE, r.token, max_age=c.sessions.ttl, httponly=True, secure=c.config.secure_cookies, samesite="strict", path="/")
    return {"status": "ok"}


@router.post("/auth/local")
def login(body: Login, request: Request, response: Response, c: C, ip: Ip) -> dict[str, Any]:
    limit_login(c, ip, body.username)
    return _session(response, request, c, c.auth.login(body.username, body.password, body.code or None, ip))


@router.post("/auth/mfa/setup")
def mfa_setup(body: MfaSetup, request: Request, response: Response, c: C, ip: Ip) -> dict[str, Any]:
    limit_login(c, ip, body.setup_token)
    return _session(response, request, c, c.auth.complete_setup(body.setup_token, body.code, ip))


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, c: C) -> None:
    if token := request.cookies.get(COOKIE):
        c.sessions.revoke(token)
    response.delete_cookie(COOKIE, path="/", secure=c.config.secure_cookies, httponly=True, samesite="strict")


@router.get("/branding")
def branding(c: C) -> dict[str, Any]:
    return {k: c.settings.get(f"branding.{k}") for k in BRANDING_KEYS}


@router.get("/me")
def me(who: Me, c: C) -> dict[str, Any]:
    with c.db.transaction() as conn:
        name = conn.execute(text("SELECT username FROM account WHERE id = CAST(:a AS uuid)"), {"a": who.id}).scalar_one_or_none()
        groups = [r[0] for r in conn.execute(text("SELECT g.name FROM group_membership m JOIN acl_group g ON g.id = m.group_id "
                                                  "WHERE m.account_id = CAST(:a AS uuid) ORDER BY 1"), {"a": who.id})]
    return {"id": who.id, "username": name, "roles": who.roles, "groups": groups,
            "permissions": sorted(frozenset().union(*(PERMISSIONS[Role(r)] for r in who.roles)))}


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


@router.post("/me/password", status_code=204)
def change_password(body: PasswordChange, who: Me, c: C, ip: Ip) -> None:
    """Ends every session of this account, this one included."""
    limit_login(c, ip, who.id)
    c.auth.change_password(who.id, body.current_password, body.new_password, ip)


# --- search ---------------------------------------------------------------------------------------
class Filters(BaseModel):
    data_source_ids: list[Id] = Field(default=[], max_length=50)
    file_types: list[str] = Field(default=[], max_length=20)
    modified_from: str | None = None
    modified_to: str | None = None
    owners: list[str] = Field(default=[], max_length=20)
    tags: list[str] = Field(default=[], max_length=20)

    def parsed(self) -> Any:
        try:
            return filters_from_dict(self.model_dump())
        except ValueError:
            raise ValidationFailed("A date is not valid", details=[{"field": "modified_from", "reason": "invalid_date"}]) from None


class SearchBody(BaseModel):
    query: str
    filters: Filters = Filters()
    limit: int = Field(default=10, ge=1, le=50)


@router.post("/search")
async def search(body: SearchBody, c: C, ip: Ip, who: Principal = allow("search")) -> dict[str, Any]:
    r = await c.search.search(who.id, body.query, body.filters.parsed(), limit=body.limit)
    await asyncio.to_thread(_audit_question, c, who.id, "search", body.query, ip, len(r.hits))
    results, trace = [h.public() for h in r.hits], current_trace_id()
    diag = {"owner": who.id, "took_ms": r.took_ms, "reranked": r.reranked,
            "hits": [{k: h[k] for k in ("chunk_id", "document_id", "title", "score", "relevance")} for h in results]}
    await asyncio.to_thread(c.sessions.kv.set, f"diag:{trace}", json.dumps(diag), 3600)
    return {"results": results, "reranked": r.reranked, "took_ms": r.took_ms, "trace_id": trace}


def _audit_question(c: C, uid: str, action: str, query: str, ip: str, hits: int | None = None) -> None:
    details: dict[str, Any] = {"length": len(query)}
    if hits is not None:
        details["hits"] = hits
    if c.settings.get("security.record_query_text"):
        details["query"] = query[:2000]
    c.audit.record(uid, action, client_ip=ip, details=details)


@router.get("/search/diagnostics/{trace_id}")
def diagnostics(trace_id: str, c: C, who: Principal = allow("search.diagnostics")) -> dict[str, Any]:
    d = json.loads(c.sessions.kv.get(f"diag:{trace_id[:64]}") or "{}")
    if d.get("owner") != who.id:
        raise NotFound("No details are kept for that search")
    return dict(d)


# --- conversations --------------------------------------------------------------------------------
class NewConversation(BaseModel):
    model_id: Id | None = None


class Ask(BaseModel):
    question: str
    model_id: Id | None = None


@router.get("/conversations")
def conversations(c: C, who: Principal = allow("conversation.manage")) -> list[dict[str, Any]]:
    return c.conversations.list_all(who.id)


@router.post("/conversations", status_code=201)
def new_conversation(body: NewConversation, c: C, who: Principal = allow("conversation.manage")) -> dict[str, Any]:
    if body.model_id:
        _choosable(c, str(body.model_id))
    return c.conversations.create(who.id, str(body.model_id) if body.model_id else None)


def _choosable(c: C, model_id: str) -> None:
    if not any(m.id == model_id and m.enabled for m in c.llm.registry.repo.all("generation")):
        raise ValidationFailed("That model is not available", details=[{"field": "model_id", "reason": "not_available"}])


@router.delete("/conversations")
def delete_all(c: C, ip: Ip, who: Principal = allow("conversation.manage")) -> dict[str, int]:
    n = c.conversations.delete(who.id)
    c.audit.record(who.id, "conversation.delete_all", client_ip=ip, details={"count": n})
    return {"deleted": n}


@router.get("/conversations/{cid}")
def conversation(cid: Id, c: C, who: Principal = allow("conversation.manage")) -> dict[str, Any]:
    return {**c.conversations.owned(who.id, str(cid)), "messages": c.conversations.messages(who.id, str(cid), c.search.user_groups(who.id))}


@router.delete("/conversations/{cid}", status_code=204)
def delete_conversation(cid: Id, c: C, ip: Ip, who: Principal = allow("conversation.manage")) -> None:
    c.conversations.delete(who.id, str(cid))
    c.audit.record(who.id, "conversation.delete", str(cid), client_ip=ip)


@router.post("/conversations/{cid}/messages", response_class=StreamingResponse)
async def ask(cid: Id, body: Ask, c: C, ip: Ip, who: Principal = allow("chat")) -> StreamingResponse:
    await asyncio.to_thread(c.conversations.owned, who.id, str(cid))
    await asyncio.to_thread(_audit_question, c, who.id, "chat.ask", body.question, ip)
    return sse_response(c.rag.ask(who.id, str(cid), body.question, str(body.model_id) if body.model_id else None))


class Feedback(BaseModel):
    rating: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/messages/{mid}/feedback", status_code=201)
def feedback(mid: Id, body: Feedback, c: C, ip: Ip, who: Principal = allow("feedback.create")) -> dict[str, str]:
    c.conversations.feedback(who.id, str(mid), body.rating, body.comment)
    c.audit.record(who.id, "feedback.create", str(mid), client_ip=ip, details={"rating": body.rating})
    return {"status": "saved"}


class Export(BaseModel):
    conversation_id: Id
    format: Literal["csv", "pdf"]
    message_id: Id | None = None  # one answer (with its question) instead of the whole conversation


@router.post("/exports")
def export(body: Export, c: C, ip: Ip, who: Principal = allow("export.create")) -> Response:
    cid = str(body.conversation_id)
    conv = c.conversations.owned(who.id, cid)
    msgs = c.conversations.messages(who.id, cid, c.search.user_groups(who.id))
    if body.message_id:
        i = next((i for i, m in enumerate(msgs) if m["id"] == str(body.message_id)), None)
        if i is None:
            raise NotFound("Answer not found")
        msgs = msgs[max(0, i - 1):i + 1]
    c.audit.record(who.id, "export.create", cid, client_ip=ip, details={"format": body.format})
    data, mime = ((conversation_csv(msgs), "text/csv; charset=utf-8") if body.format == "csv"
                  else (conversation_pdf(conv["title"] or "", msgs), "application/pdf"))
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="findex-answer.{body.format}"'})


@router.get("/documents/{did}/preview")
async def preview(did: Id, c: C, ip: Ip, chunk: Id | None = None, who: Principal = allow("document.view")) -> dict[str, Any]:
    r = await c.preview.preview(who.id, str(did), str(chunk) if chunk else None)
    await asyncio.to_thread(c.audit.record, who.id, "document.view", str(did), client_ip=ip)
    return r


# --- saved searches and models --------------------------------------------------------------------
class SavedSearch(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    query: str = Field(min_length=1, max_length=1000)
    filters: Filters = Filters()


@router.get("/saved-searches")
def saved(c: C, who: Principal = allow("saved_search.manage")) -> list[dict[str, Any]]:
    with c.db.transaction() as conn:
        return [dict(r) for r in conn.execute(text("SELECT id::text, name, query, filters FROM saved_search WHERE account_id = "
                                                   "CAST(:a AS uuid) ORDER BY name"), {"a": who.id}).mappings()]


def _save(c: C, uid: str, body: SavedSearch, sid: str | None) -> dict[str, Any]:
    p = {"a": uid, "n": body.name, "q": body.query, "f": body.filters.model_dump_json(), "i": sid}
    with c.db.transaction() as conn:
        if conn.execute(text("SELECT 1 FROM saved_search WHERE account_id = CAST(:a AS uuid) AND name = :n AND id IS DISTINCT FROM "
                             "CAST(:i AS uuid)"), p).first():
            raise Conflict("You already have a saved search with that name")
        sql = ("UPDATE saved_search SET name = :n, query = :q, filters = CAST(:f AS jsonb) WHERE id = CAST(:i AS uuid) AND account_id = "
               "CAST(:a AS uuid) RETURNING id::text" if sid else
               "INSERT INTO saved_search (account_id, name, query, filters) VALUES (CAST(:a AS uuid), :n, :q, CAST(:f AS jsonb)) RETURNING id::text")
        new = conn.execute(text(sql), p).scalar_one_or_none()
    if new is None:
        raise NotFound("Saved search not found")
    return {"id": new, **body.model_dump()}


@router.post("/saved-searches", status_code=201)
def create_saved(body: SavedSearch, c: C, who: Principal = allow("saved_search.manage")) -> dict[str, Any]:
    return _save(c, who.id, body, None)


@router.put("/saved-searches/{sid}")
def update_saved(sid: Id, body: SavedSearch, c: C, who: Principal = allow("saved_search.manage")) -> dict[str, Any]:
    return _save(c, who.id, body, str(sid))


@router.delete("/saved-searches/{sid}", status_code=204)
def delete_saved(sid: Id, c: C, who: Principal = allow("saved_search.manage")) -> None:
    with c.db.transaction() as conn:
        if conn.execute(text("DELETE FROM saved_search WHERE id = CAST(:i AS uuid) AND account_id = CAST(:a AS uuid)"),
                        {"i": str(sid), "a": who.id}).rowcount != 1:
            raise NotFound("Saved search not found")


@router.get("/models")
def models(c: C, who: Principal = allow("models.list")) -> list[dict[str, Any]]:
    default = c.settings.get("generation.default_model_id")
    return [{"id": m.id, "name": m.label, "healthy": m.health_state != "unhealthy", "default": m.id == default}
            for m in c.llm.registry.repo.all("generation") if m.enabled]
