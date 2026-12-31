"""One regression test for each finding of docs/security-review.md that lives in the backend."""
import json
import os
import stat
import subprocess
from pathlib import Path

import psycopg
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import text

from enterprise_search.common.aio import run_sync
from enterprise_search.common.errors import AppError, Conflict, Forbidden, ValidationFailed
from enterprise_search.secrets.store import PostgresSecretStore, load_kek_from_file
from tests.conftest import DB_URL, PW, sse, valkey_url

A = "/api/v1"


@pytest.fixture
def roles(db):
    """Log in as the two limited database roles."""
    base = DB_URL.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(base, autocommit=True) as c:
        for r in ("es_app", "es_maintenance"):
            c.execute(f"ALTER ROLE {r} LOGIN PASSWORD 'test-only'")
    host = base.split("@")[1]
    yield {r: f"postgresql://{r}:test-only@{host}" for r in ("es_app", "es_maintenance")}
    with psycopg.connect(base, autocommit=True) as c:
        for r in ("es_app", "es_maintenance"):
            c.execute(f"ALTER ROLE {r} NOLOGIN PASSWORD NULL")


def test_h1_audit_log_cannot_be_rewritten(w, roles):
    w.c.audit.record(w.ids["admin"], "test.entry")
    with psycopg.connect(roles["es_app"], autocommit=True) as c:
        c.execute("SELECT count(*) FROM audit_log")
        for sql in ("DELETE FROM audit_log", "UPDATE audit_log SET action='x'", "TRUNCATE audit_log", "DROP TABLE audit_log",
                    "SELECT maintain_audit_log(1)", "CREATE TABLE x (a int)"):
            with pytest.raises(psycopg.Error):
                c.execute(sql)
    with psycopg.connect(roles["es_maintenance"], autocommit=True) as c:
        c.execute("SELECT maintain_audit_log(365)")
        for sql in ("SELECT * FROM audit_log", "SELECT * FROM account", "DELETE FROM audit_log"):
            with pytest.raises(psycopg.Error):
                c.execute(sql)
    assert w.c.audit.verify_chain() is None


def test_h1_tampering_by_the_owner_is_detected(w):
    for i in range(3):
        w.c.audit.record(w.ids["admin"], f"test.{i}")
    with w.c.db.transaction() as c:
        c.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        c.execute(text("UPDATE audit_log SET action = 'forged' WHERE action = 'test.1'"))
        c.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))
    try:
        assert w.c.audit.verify_chain() is not None
    finally:
        with w.c.db.transaction() as c:
            c.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
            c.execute(text("UPDATE audit_log SET action = 'test.1' WHERE action = 'forged'"))
            c.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))


@pytest.mark.parametrize("path", ["/etc", "/", "../../etc", "/proc/self", "relative"])
def test_h4_folders_outside_the_data_root(w, path):
    r = w.client("admin").post(f"{A}/admin/sources", json={"name": "x", "type": "local_folder", "config": {"path": path}})
    assert r.status_code == 400


def test_h4_links_do_not_lead_out(w, tmp_path):
    (tmp_path / "outside.md").write_text("zebra secret outside")
    w.write("hr/ok.md", "fine")
    (w.data / "hr/link.md").symlink_to(tmp_path / "outside.md")
    (w.data / "hr/dir").symlink_to(tmp_path)
    w.sync(w.source())
    assert set(w.docs()) == {"/ok.md"}


def test_h5_admin_cannot_reach_restricted_documents(w, travel):
    adm, sec = w.client("admin"), w.client("sec")
    me, ann = w.ids["admin"], w.ids["ann"]
    everyone = next(g["id"] for g in adm.get(f"{A}/admin/acl-groups").json() if g["name"] == "everyone")
    r = adm.put(f"{A}/admin/users/{me}/groups", json={"group_ids": [everyone, travel.staff]})
    assert r.json() == {"pending": ["Staff"]} and w.find("admin", "premium economy") == []
    # nor by taking over the account of somebody who may read them
    assert adm.post(f"{A}/admin/users/{ann}/password", json={"password": "taken over by admin"}).json() == {"pending": True}
    assert w.client("ann").get(f"{A}/me").status_code == 200
    # nor by becoming or creating a data security officer, nor by touching the existing one
    assert adm.put(f"{A}/admin/users/{w.ids['bob']}/roles", json={"role": "data_security"}).json() == {"pending": ["data_security"]}
    assert w.c.auth.load_roles(w.ids["bob"]) == ["user"]
    assert adm.post(f"{A}/admin/users/{w.ids['sec']}/password", json={"password": "x" * 14}).status_code == 403
    assert adm.delete(f"{A}/admin/users/{w.ids['sec']}").status_code == 403
    reqs = sec.get(f"{A}/security/approvals").json()
    assert len(reqs) == 3 and "password_hash" not in json.dumps(reqs)
    g = next(x for x in reqs if x["kind"] == "group")
    assert sec.post(f"{A}/security/approvals/{g['id']}/approve").status_code == 204
    assert sec.post(f"{A}/security/approvals/{g['id']}/approve").status_code == 404
    assert "/travel.md" in w.find("admin", "premium economy")
    p = next(x for x in reqs if x["kind"] == "password_reset")
    assert sec.post(f"{A}/security/approvals/{p['id']}/reject").status_code == 204 and w.client("ann")


def test_h5_moving_a_source_removes_its_sharing(w, travel):
    w.write("other/secret.md", "zebra plans")
    adm = w.client("admin")
    r = adm.put(f"{A}/admin/sources/{travel.src}", json={"name": "Handbook", "config": {"path": str(w.data / "other")}})
    assert r.json()["sharing_removed"] is True
    w.sync(travel.src)
    assert w.find("ann", "zebra") == []


def test_last_admin_stays(w):
    with pytest.raises(Conflict):
        w.c.accounts.set_role(w.ids["sec"], w.ids["admin"], "user")


def test_m2_login_limits_and_lockout(w):
    cl = w.client()
    codes = [cl.post(f"{A}/auth/local", json={"username": "ann", "password": "wrong password"}).status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[-1] == 429
    with pytest.raises(AppError):  # locked: even the right password is refused, with the same message
        w.c.auth.login("ann", PW)
    a = cl.post(f"{A}/auth/local", json={"username": "bob", "password": "wrong password"}).json()["error"]["message"]
    b = cl.post(f"{A}/auth/local", json={"username": "nobody", "password": "wrong password"}).json()["error"]["message"]
    assert a == b


def test_m4_cross_site_requests(w):
    ann = w.client("ann")
    for h in ({"Origin": "https://evil.test"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "null"}):
        assert ann.post(f"{A}/conversations", json={}, headers=h).status_code == 403
    assert ann.post(f"{A}/conversations", json={}, headers={"Origin": "https://findex.test", "Sec-Fetch-Site": "same-origin"}).status_code == 201


def test_m4_cookie_and_headers(w):
    r = w.client().post(f"{A}/auth/local", json={"username": "ann", "password": PW})
    ck = r.headers["set-cookie"].lower()
    assert "httponly" in ck and "secure" in ck and "samesite=strict" in ck
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store" and "strict-transport-security" in r.headers


def test_m5_no_public_description_or_metrics(w):
    cl = w.client("admin")
    for p in ("/docs", "/redoc", "/openapi.json", f"{A}/metrics"):
        assert cl.get(p).status_code == 404


def test_large_bodies_are_refused(w):
    ann = w.client("ann")
    assert ann.post(f"{A}/search", content=b"x" * (1024 * 1024 + 1)).status_code == 413

    def stream():
        for _ in range(20):
            yield b"x" * 100_000

    assert ann.post(f"{A}/search", content=stream()).status_code == 413


def test_m7_lost_access_hides_old_answers(w, travel):
    ann = w.client("ann")
    cid = ann.post(f"{A}/conversations", json={}).json()["id"]
    ann.post(f"{A}/conversations/{cid}/messages", json={"question": "premium economy?"})
    w.c.policies.set_assignment(w.ids["sec"], "source", travel.src, [])  # no worker has run yet
    m = ann.get(f"{A}/conversations/{cid}").json()["messages"][1]
    assert m["withheld"] and "premium" not in m["content"] and m["citations"] == []
    x = ann.post(f"{A}/exports", json={"conversation_id": cid, "format": "csv"})
    assert b"You may book" not in x.content
    assert w.find("ann", "premium economy") == []
    ev = sse(ann.post(f"{A}/conversations/{cid}/messages", json={"question": "Repeat that"}).text)
    assert ev[-1][1]["citations"] == []


def test_restricted_passages(w, travel):
    w.write("hr/pay.md", "# Pay\nThe salary band zebra is confidential and long enough to matter.\n")
    w.sync(travel.src)
    assert "/pay.md" in w.find("ann", "salary zebra")
    payroll = w.group("Payroll")
    w.c.policies.set_sensitive_patterns(w.ids["sec"], [("salary", payroll)])
    assert "/pay.md" not in w.find("ann", "salary zebra")  # at once
    w.work()
    assert "/pay.md" not in w.find("ann", "salary zebra")
    pv = w.client("ann").get(f"{A}/documents/{w.docs()['/pay.md'].id}/preview").json()
    assert "salary" not in pv["text"] and "restricted" in pv["text"]
    w.group("Payroll", "ann")
    assert "/pay.md" in w.find("ann", "salary zebra")


subsets = st.sets(st.sampled_from(["G1", "G2", "G3"]))


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(doc_a=subsets, doc_b=subsets, mine=subsets, run_worker=st.booleans())
def test_results_never_exceed_access(w, travel, doc_a, doc_b, mine, run_worker):
    """The rule everything else depends on: a person only ever finds documents shared with one of their groups."""
    g = {n: w.group(n) for n in ("G1", "G2", "G3")}
    docs = {p: d.id for p, d in w.docs().items()}
    for path, want in (("/travel.md", doc_a), ("/leave.md", doc_b)):
        w.c.policies.set_assignment(w.ids["sec"], "document", docs[path], [g[x] for x in want] or [travel.staff])
    with w.c.db.transaction() as c:
        c.execute(text("DELETE FROM group_membership WHERE account_id = CAST(:a AS uuid)"), {"a": w.ids["bob"]})
    for x in mine:
        w.group(x, "bob")
    if run_worker:
        w.work()
    found = set(w.find("bob", "travel leave premium parental"))
    allowed = {p for p, want in (("/travel.md", doc_a), ("/leave.md", doc_b)) if want & mine}
    assert found <= allowed
    if run_worker:
        assert found == allowed


def test_secrets_are_encrypted_and_bound(w, tmp_path):
    s = PostgresSecretStore(w.c.db, load_kek_from_file(w.c.config.kek_file))
    s.put("a", "topsecret")
    s.put("b", "other")
    with w.c.db.transaction() as c:
        assert "topsecret" not in str(c.execute(text("SELECT * FROM secret")).all())
        cols = [r[0] for r in c.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='secret' AND column_name <> 'ref' "
                                             "AND column_name NOT LIKE '%_at'"))]
        sets = ", ".join(f"{x} = (SELECT {x} FROM secret WHERE ref='a')" for x in cols)
        c.execute(text(f"UPDATE secret SET {sets} WHERE ref='b'"))
    with pytest.raises(Exception):  # noqa: B017 (a swapped value must not decrypt, whatever the error)
        PostgresSecretStore(w.c.db, load_kek_from_file(w.c.config.kek_file)).get("b")


def test_source_password_never_comes_back(w, monkeypatch):
    monkeypatch.setattr("enterprise_search.common.netguard.socket.getaddrinfo", lambda h, *a, **k: [(2, 1, 6, "", ("192.168.5.5" if h == "nas.lan" else "10.0.0.9", 0))])
    adm = w.client("admin")
    r = adm.post(f"{A}/admin/sources", json={"name": "nas", "type": "ftp", "config": {"host": "nas.lan", "username": "u", "path": "/"},
                                             "password": "hunter2hunter2"})
    assert r.status_code == 201, r.text
    assert "hunter2" not in r.text + adm.get(f"{A}/admin/sources").text + json.dumps(w.c.audit.query(limit=100), default=str)


@pytest.mark.parametrize("ep", ["http://169.254.169.254", "http://postgres:5432", "http://localhost:8000"])
def test_m6_model_endpoints(w, ep):
    r = w.client("admin").post(f"{A}/admin/models", json={"provider": "vllm", "endpoint": ep, "identifier": "m", "type": "generation"})
    assert r.status_code == 400


def test_questions_are_not_logged_by_default(w, travel):
    w.client("ann").post(f"{A}/search", json={"query": "very private question"})
    assert "very private" not in json.dumps(w.c.audit.query(limit=100), default=str)


def test_valkey_backends():
    from enterprise_search.api.ratelimit import ValkeyWindows
    from enterprise_search.auth.kv import ValkeyKV
    from enterprise_search.auth.sessions import SessionService
    from enterprise_search.sync.locks import ValkeyLocks

    url = valkey_url()
    s = SessionService(ValkeyKV(url), 300)
    t = s.issue("acc", ["user"], [])
    assert s.validate(t).account_id == "acc"
    s.revoke_account("acc")
    with pytest.raises(AppError):
        s.validate(t)
    key = os.urandom(6).hex()
    win = ValkeyWindows(url)
    assert [win.hit(key, 2, 1000.0 + i, 60.0).allowed for i in range(3)] == [True, True, False]
    assert ValkeyLocks(url)


def test_no_secrets_in_the_repository():
    root = Path(__file__).parent.parent
    for f in ("deploy/.env", "deploy/secrets/kek.key"):
        p = root / f
        assert not p.exists() or stat.S_IMODE(p.stat().st_mode) & 0o077 == 0
    assert subprocess.run(["grep", "-rIlE", "BEGIN (RSA |EC )?PRIVATE KEY", "src", "deploy", "scripts", "docs", "alembic"], cwd=root,
                          capture_output=True, text=True).stdout == ""


def test_forbidden_is_an_app_error():
    assert issubclass(Forbidden, AppError) and issubclass(ValidationFailed, AppError)
    assert run_sync is not None
