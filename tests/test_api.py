"""Every route, role by role, and the journeys people take through the API."""
import re
import time
import uuid

import pytest
from sqlalchemy import text

from enterprise_search.api.app import create_app
from enterprise_search.auth.passwords import totp
from enterprise_search.authz.roles import ALL_ACTIONS, PERMISSIONS, Role
from enterprise_search.common.aio import run_sync
from tests.conftest import PW, World, sse

A = "/api/v1"
NO_ROLE_NEEDED = {("GET", "/health"), ("GET", "/ready"), ("GET", "/metrics"), ("POST", f"{A}/auth/local"), ("POST", f"{A}/auth/mfa/setup"),
                  ("POST", f"{A}/auth/logout"), ("GET", f"{A}/branding")}
SIGNED_IN = {("GET", f"{A}/me"), ("POST", f"{A}/me/password")}


def collect(routes, prefix=""):
    """All API routes with the action each one demands, however FastAPI nests its routers."""
    for r in routes:
        if hasattr(r, "dependant"):
            acts = []

            def walk(d, acts=acts):
                acts += [x.call.action for x in d.dependencies if hasattr(x.call, "action")]
                for x in d.dependencies:
                    walk(x)

            walk(r.dependant)
            for m in r.methods:
                yield m, prefix + r.path, sorted(set(acts))
        elif hasattr(r, "original_router"):
            ctx = r.include_context
            yield from collect(r.original_router.routes, prefix + ctx.prefix)


def all_routes():
    from types import SimpleNamespace

    return list(collect(create_app(SimpleNamespace()).routes))


def test_every_route_declares_who_may_use_it():
    routes = all_routes()
    paths = {(m, p) for m, p, _ in routes}
    assert len(routes) > 80 and NO_ROLE_NEEDED | SIGNED_IN <= paths
    for m, p, acts in routes:
        if (m, p) in NO_ROLE_NEEDED | SIGNED_IN:
            assert not acts
        else:
            assert len(acts) == 1 and acts[0] in ALL_ACTIONS, (m, p, acts)
        if p.startswith(f"{A}/admin"):
            assert acts[0] in PERMISSIONS[Role.ADMIN] - PERMISSIONS[Role.USER]
        if p.startswith(f"{A}/security"):
            assert acts[0] in PERMISSIONS[Role.DATA_SECURITY] - PERMISSIONS[Role.ADMIN]


def test_role_matrix_over_http(w: World):
    """No session: 401. A role without the action: 403, and the refusal is audited."""
    routes = [(m, re.sub(r"\{\w+\}", str(uuid.uuid4()), p), acts) for m, p, acts in all_routes() if acts]
    anon = w.client()
    for m, p, _ in routes:
        assert anon.request(m, p, json={}).status_code == 401, (m, p)
    w.c.settings.save(w.ids["admin"], "limits", {"rate_limit_per_minute": 10000}, None)
    denied = 0
    for name, role in (("ann", Role.USER), ("pow", Role.POWER_USER), ("admin", Role.ADMIN), ("sec", Role.DATA_SECURITY)):
        cl = w.client(name)
        for m, p, acts in routes:
            if acts[0] not in PERMISSIONS[role]:
                r = cl.request(m, p, json={})
                assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN", (role, m, p, r.text)
                denied += 1
    assert len([1 for _ in w.c.audit.query(action="authz.denied", limit=500)]) == min(denied, 500)


def test_ask_and_reopen(w, travel, models):
    ann = w.client("ann")
    cid = ann.post(f"{A}/conversations", json={}).json()["id"]
    r = ann.post(f"{A}/conversations/{cid}/messages", json={"question": "May I book premium economy?"})
    ev = sse(r.text)
    names = [n for n, _ in ev]
    assert names[0] == "results" and names[-1] == "done" and "token" in names, r.text
    done = ev[-1][1]
    assert done["citations"][0]["title"] == "travel.md" and done["confidence"] > 0 and done["usage"]["prompt_tokens"] == 11
    assert "premium economy for flights" in str(models.prompts[-1])
    # a follow-up is rewritten with the conversation, and the question stays in it
    ann.post(f"{A}/conversations/{cid}/messages", json={"question": "And who approves it?"})
    assert any("Rewrite the user's last message" in p["messages"][0]["content"] for p in models.prompts)
    got = ann.get(f"{A}/conversations/{cid}").json()
    assert [m["role"] for m in got["messages"]] == ["user", "assistant"] * 2 and got["title"] == "May I book premium economy?"
    assert ann.post(f"{A}/messages/{done['message_id']}/feedback", json={"rating": 1}).status_code == 201
    pv = ann.get(f"{A}/documents/{done['citations'][0]['document_id']}/preview", params={"chunk": done["citations"][0]["chunk_id"]}).json()
    h = pv["highlight"]
    assert "premium economy" in pv["text"][h["start"]:h["end"]]
    for f, magic in (("csv", b"\xef\xbb\xbf"), ("pdf", b"%PDF")):
        x = ann.post(f"{A}/exports", json={"conversation_id": cid, "format": f})
        assert x.status_code == 200 and x.content.startswith(magic) and "attachment" in x.headers["content-disposition"]
    assert ann.delete(f"{A}/conversations").json() == {"deleted": 1} and ann.get(f"{A}/conversations").json() == []


def test_conversations_belong_to_one_person(w, travel):
    ann, bob = w.client("ann"), w.client("bob")
    cid = ann.post(f"{A}/conversations", json={}).json()["id"]
    done = sse(ann.post(f"{A}/conversations/{cid}/messages", json={"question": "premium economy?"}).text)[-1][1]
    mid = done["message_id"]
    assert bob.get(f"{A}/conversations/{cid}").status_code == 404
    assert bob.delete(f"{A}/conversations/{cid}").status_code == 404
    assert bob.post(f"{A}/conversations/{cid}/messages", json={"question": "hi"}).status_code == 404
    assert bob.post(f"{A}/messages/{mid}/feedback", json={"rating": 1}).status_code == 404
    assert bob.post(f"{A}/exports", json={"conversation_id": cid, "format": "csv"}).status_code == 404
    assert bob.get(f"{A}/documents/{done['citations'][0]['document_id']}/preview").status_code == 404


def test_no_match_never_asks_the_model(w, models):
    ann = w.client("ann")
    cid = ann.post(f"{A}/conversations", json={}).json()["id"]
    ev = sse(ann.post(f"{A}/conversations/{cid}/messages", json={"question": "anything there?"}).text)
    assert ev[-1][1]["confidence"] == 0 and not ev[-1][1]["citations"] and models.prompts == []


def test_model_down_gives_a_clear_error(w, travel, models):
    models.down.add("ollama")
    ann = w.client("ann")
    cid = ann.post(f"{A}/conversations", json={}).json()["id"]
    ev = sse(ann.post(f"{A}/conversations/{cid}/messages", json={"question": "premium economy?"}).text)
    assert ev[-1][0] == "error" and "ollama" not in str(ev[-1][1]).lower()


def test_stopping_keeps_what_was_shown(w, travel):
    async def go():
        cid = w.c.conversations.create(w.ids["ann"])["id"]
        gen = w.c.rag.ask(w.ids["ann"], cid, "premium economy?", None)
        async for name, _ in gen:
            if name == "token":
                break
        await gen.aclose()
        return cid

    m = w.c.conversations.messages(w.ids["ann"], run_sync(go()), w.c.search.user_groups(w.ids["ann"]))
    assert m[1]["incomplete"] and m[1]["content"]


def test_sources_end_to_end(w):
    w.write("ops/run.md", "Restart the zebra service at night.")
    adm, sec, ann = w.client("admin"), w.client("sec"), w.client("ann")
    body = {"name": "Ops", "type": "local_folder", "config": {"path": str(w.data / "ops")}}
    sid = adm.post(f"{A}/admin/sources", json=body).json()["id"]
    w.work()
    assert adm.post(f"{A}/admin/sources/{sid}/test").json()["ok"]
    find = lambda c: [h["path"] for h in c.post(f"{A}/search", json={"query": "zebra service"}).json()["results"]]  # noqa: E731
    assert find(ann) == [] and find(adm) == []  # private until data security shares it
    everyone = next(g["id"] for g in sec.get(f"{A}/security/acl").json()["groups"] if g["name"] == "everyone")
    r = sec.put(f"{A}/security/acl", json={"scope_type": "source", "scope_ref": sid, "group_ids": [everyone]})
    assert r.status_code == 200, r.text
    w.work()
    assert find(ann) == ["/run.md"]
    assert adm.post(f"{A}/admin/sources/{sid}/consistency-check").json() == {"documents": 1, "repaired": 0, "removed": 0}
    run_sync(w.c.store.delete(w.c.versions.active().collection, {"data_source_id": sid}))
    assert adm.post(f"{A}/admin/sources/{sid}/consistency-check").json()["repaired"] == 1
    w.work()
    assert find(ann) == ["/run.md"]
    d = adm.get(f"{A}/admin/dashboard").json()
    assert d["documents"] == {"indexed": 1} and adm.get(f"{A}/admin/usage").json()["days"] == 30
    assert adm.delete(f"{A}/admin/sources/{sid}").status_code == 204 and find(ann) == []


def test_admin_pages(w, travel):
    adm = w.client("admin")
    for p in ("models", "model-uploads", "model-uploads/limits", "sources", "jobs", "index-versions", "users", "acl-groups"):
        assert adm.get(f"{A}/admin/{p}").status_code == 200, p
    for s in ("branding", "limits", "search", "generation"):
        cur = adm.get(f"{A}/admin/settings/{s}")
        assert cur.status_code == 200 and adm.put(f"{A}/admin/settings/{s}", json=cur.json()).status_code == 200, (s, cur.text)
    doc = w.docs()["/travel.md"].id
    ann = w.client("ann")
    assert ann.get(f"{A}/models").json()[0]["name"]
    rid = adm.post(f"{A}/admin/evaluations", json={"name": "t", "queries": [{"query": "premium economy", "relevant_document_ids": [doc]}]}).json()["id"]
    assert adm.get(f"{A}/admin/evaluations/{rid}").json()["overall"]["mrr"] == 0.0  # the admin cannot see the document


def test_security_pages(w, travel):
    sec = w.client("sec")
    for p in ("acl", "approvals", "audit", "retention", "exclusions", "sensitive-patterns", "redactions"):
        assert sec.get(f"{A}/security/{p}").status_code == 200, p
    assert sec.post(f"{A}/security/audit/export", json={}).content.startswith(b"\xef\xbb\xbf")
    got = sec.get(f"{A}/security/retention").json()
    assert sec.put(f"{A}/security/retention", json=got).status_code == 200
    cid = w.c.conversations.create(w.ids["ann"])["id"]
    x = sec.post(f"{A}/security/dsr/access", json={"username": "ann"}).json()
    assert x["account"][0]["username"] == "ann" and "password" not in str(x)
    assert sec.post(f"{A}/security/dsr/deletion", json={"username": "ann"}).json()["conversation"] == 1
    assert w.client("ann").get(f"{A}/conversations/{cid}").status_code == 404


def test_saved_searches_and_diagnostics(w, travel):
    p = w.client("pow")
    s = p.post(f"{A}/saved-searches", json={"name": "Mine", "query": "travel"}).json()
    assert p.post(f"{A}/saved-searches", json={"name": "Mine", "query": "x"}).status_code == 409
    assert p.put(f"{A}/saved-searches/{s['id']}", json={"name": "Two", "query": "x"}).status_code == 200
    assert [x["name"] for x in p.get(f"{A}/saved-searches").json()] == ["Two"]
    assert p.delete(f"{A}/saved-searches/{s['id']}").status_code == 204
    t = p.post(f"{A}/search", json={"query": "travel"}).json()["trace_id"]
    assert p.get(f"{A}/search/diagnostics/{t}").json()["took_ms"] >= 0
    t2 = w.client("ann").post(f"{A}/search", json={"query": "travel"}).json()["trace_id"]
    assert p.get(f"{A}/search/diagnostics/{t2}").status_code == 404


def test_second_factor_setup_over_http(w):
    w.c.auth.require_mfa = True
    cl = w.client()
    r = cl.post(f"{A}/auth/local", json={"username": "admin", "password": PW}).json()
    assert r["status"] == "mfa_setup" and "findex_session" not in cl.cookies and cl.get(f"{A}/me").status_code == 401
    assert cl.post(f"{A}/auth/mfa/setup", json={"setup_token": r["setup_token"], "code": "000000"}).status_code == 401
    code = totp(r["secret"], time.time())
    assert cl.post(f"{A}/auth/mfa/setup", json={"setup_token": r["setup_token"], "code": code}).status_code == 200
    assert cl.get(f"{A}/me").json()["roles"] == ["admin"]
    fresh = w.client()
    need = fresh.post(f"{A}/auth/local", json={"username": "admin", "password": PW})
    assert need.status_code == 401 and need.json()["error"]["details"][0]["reason"] == "required"
    again = fresh.post(f"{A}/auth/local", json={"username": "admin", "password": PW, "code": code})
    assert again.status_code == 401  # a used code never works twice


def test_password_change_ends_sessions(w):
    ann, other = w.client("ann"), w.client("ann")
    assert ann.post(f"{A}/me/password", json={"current_password": "wrong password!", "new_password": "a new long password"}).status_code == 400
    assert ann.post(f"{A}/me/password", json={"current_password": PW, "new_password": "a new long password"}).status_code == 204
    assert ann.get(f"{A}/me").status_code == other.get(f"{A}/me").status_code == 401


def test_health(w):
    cl = w.client()
    assert cl.get("/health").status_code == 200 and cl.get("/ready").json() == {"status": "ready"}
    assert b"es_" in cl.get("/metrics").content or cl.get("/metrics").status_code == 200

    def boom():
        raise RuntimeError("postgres password=hunter2")

    w.c.readiness["postgres"] = boom
    r = cl.get("/ready")
    assert r.status_code == 503 and r.json() == {"status": "not ready"}


@pytest.mark.parametrize("body", [{}, {"query": 5}, {"query": "x", "limit": 0}, {"query": "x", "filters": {"modified_from": "soon"}}])
def test_bad_input_is_explained(w, body):
    r = w.client("ann").post(f"{A}/search", json=body)
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR" and r.json()["error"]["trace_id"]


def test_model_upload(w, tmp_path):
    adm = w.client("admin")
    data = b"GGUF" + (3).to_bytes(4, "little") + bytes(2000) + b"<|im_start|>"
    r = adm.post(f"{A}/admin/model-uploads", json={"filename": "m.gguf", "display_name": "Mine", "licence": "Apache-2.0", "size_bytes": len(data)})
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    assert adm.put(f"{A}/admin/model-uploads/{uid}/chunk", content=data[:1000], headers={"Upload-Offset": "0"}).status_code == 200
    assert adm.put(f"{A}/admin/model-uploads/{uid}/chunk", content=data[1000:], headers={"Upload-Offset": "5"}).status_code == 409
    assert adm.put(f"{A}/admin/model-uploads/{uid}/chunk", content=data[1000:], headers={"Upload-Offset": "1000"}).status_code == 200
    assert adm.delete(f"{A}/admin/model-uploads/{uid}").status_code == 204
    assert not [f for f in (tmp_path / "uploads").rglob("*") if f.is_file()]
    with w.c.db.transaction() as c:
        assert c.execute(text("SELECT count(*) FROM model WHERE type='generation'")).scalar_one() == 1
