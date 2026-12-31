"""Shared fixtures. Tests use a real PostgreSQL; Qdrant and Valkey/Redis tests are skipped when those are not running.

ES_TEST_DATABASE_URL, ES_TEST_QDRANT_URL / ES_TEST_QDRANT_KEY and ES_TEST_VALKEY_URL point at the test services.
"""
import json
import os
import re
import zlib
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
from sqlalchemy import text
from starlette.testclient import TestClient

from enterprise_search.api.app import create_app
from enterprise_search.api.container import Container
from enterprise_search.api.ratelimit import InMemoryWindows
from enterprise_search.api.wiring import build_container
from enterprise_search.auth.kv import InMemoryKV
from enterprise_search.common.aio import run_sync
from enterprise_search.common.db.session import Database
from enterprise_search.settings.config import Settings
from enterprise_search.sync.locks import InMemoryLocks
from enterprise_search.vectorstore.memory import MemoryVectorStore

DB_URL = os.environ.get("ES_TEST_DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:55432/es_test")
DIM = 64
PW = "correct horse battery"


@pytest.fixture(scope="session")
def database() -> Iterator[Database]:
    from alembic import command
    from alembic.config import Config

    base, name = DB_URL.replace("postgresql+psycopg://", "postgresql://").rsplit("/", 1)
    with psycopg.connect(base + "/postgres", autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        c.execute(f'CREATE DATABASE "{name}"')
    os.environ["ES_MIGRATION_DATABASE_URL"] = DB_URL
    cfg = Config(str(Path(__file__).parent.parent / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).parent.parent / "alembic"))
    command.upgrade(cfg, "head")
    db = Database(DB_URL, pool_size=10)
    yield db
    db.dispose()


@pytest.fixture
def db(database: Database) -> Database:
    with database.transaction() as c:
        c.execute(text("TRUNCATE account, acl_group, data_source, model, setting, secret, exclusion_policy, redaction_rule, "
                       "eval_query_set, dsr_request, model_upload, index_version CASCADE"))
        c.execute(text("INSERT INTO acl_group (name, restricted) VALUES ('everyone', false)"))
    return database


def embed_text(t: str) -> list[float]:
    v = [0.01] * DIM
    for w in re.findall(r"\w+", t.lower()):
        v[zlib.crc32(w.encode()) % DIM] += 1.0
    return v


class FakeModels:
    """Stands in for the embedding server and Ollama over HTTP."""

    def __init__(self) -> None:
        self.answer = "You may book premium economy for long flights [1]. "
        self.down: set[str] = set()
        self.prompts: list[Any] = []
        self.models = {"small", "backup"}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.host in self.down:
            raise httpx.ConnectError("down", request=req)
        p = req.url.path
        if p == "/health":
            return httpx.Response(200)
        if p == "/embed":
            return httpx.Response(200, json=[embed_text(t) for t in json.loads(req.content)["inputs"]])
        if p == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        if p == "/v1/chat/completions":
            body = json.loads(req.content)
            self.prompts.append(body)
            if "Rewrite the user's last message" in body["messages"][0]["content"]:
                out = "premium economy flights approval"
            else:
                out = self.answer
            ev = [{"choices": [{"delta": {"content": w}}]} for w in re.findall(r"\S+\s*|\s+", out)]
            ev.append({"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 7}})
            return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in ev) + "data: [DONE]\n\n")
        if p.startswith("/api/blobs/"):
            return httpx.Response(201)
        if p == "/api/create":
            self.models.add(json.loads(req.content)["model"])
            return httpx.Response(200, json={"status": "success"})
        if p == "/api/delete":
            return httpx.Response(200)
        return httpx.Response(404)


@pytest.fixture
def models() -> FakeModels:
    return FakeModels()


@pytest.fixture
def config(tmp_path: Path) -> Settings:
    (tmp_path / "data").mkdir()
    (tmp_path / "kek").write_bytes(os.urandom(32))
    return Settings(database_url=DB_URL, kek_file=str(tmp_path / "kek"), object_store_path=str(tmp_path / "objects"),
                    model_upload_dir=str(tmp_path / "uploads"), data_roots=str(tmp_path / "data"), embedding_dimension=DIM,
                    tei_rerank_url="", vllm_url="", require_mfa=False)


@pytest.fixture
def c(db: Database, config: Settings, models: FakeModels) -> Container:
    return build_container(config, db=db, kv=InMemoryKV(), windows=InMemoryWindows(), locks=InMemoryLocks(), store=MemoryVectorStore(),
                           publish=lambda *a, **k: None, http=httpx.AsyncClient(transport=httpx.MockTransport(models)))


class World:
    """An installation with accounts, models and an index, plus shortcuts to act as each person."""

    def __init__(self, c: Container, data: Path) -> None:
        self.c, self.data = c, data
        self.app = create_app(c)
        self.ids: dict[str, str] = {}
        for name, role in (("admin", "admin"), ("sec", "data_security"), ("ann", "user"), ("bob", "user"), ("pow", "power_user")):
            self.ids[name] = c.auth.create_local_account(name, PW, [role])
        emb = run_sync(c.llm.registry.register(provider="tei", endpoint="http://tei-embed:80", identifier="bge", type="embedding"))
        self.model = run_sync(c.llm.registry.register(provider="ollama", endpoint="http://ollama:11434", identifier="small", type="generation",
                                                      config={"context_window": 4096, "max_output_tokens": 512})).id
        self.iv = run_sync(c.versions.create(self.ids["admin"], emb.id, DIM))
        run_sync(c.versions.activate(self.ids["admin"], self.iv))

    def client(self, name: str | None = None) -> TestClient:
        t = TestClient(self.app, base_url="https://findex.test", raise_server_exceptions=False)
        if name:
            r = t.post("/api/v1/auth/local", json={"username": name, "password": PW})
            assert r.status_code == 200, r.text
        return t

    def write(self, rel: str, content: str | bytes) -> None:
        p = self.data / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode() if isinstance(content, str) else content)

    def source(self, name: str = "Handbook", folder: str = "hr") -> str:
        (self.data / folder).mkdir(exist_ok=True)
        return self.c.connectors.create(self.ids["admin"], name, "local_folder", {"path": str(self.data / folder)})

    def group(self, name: str, *members: str) -> str:
        with self.c.db.transaction() as conn:
            gid = conn.execute(text("INSERT INTO acl_group (name) VALUES (:n) ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name "
                                    "RETURNING id::text"), {"n": name}).scalar_one()
            for m in members:
                conn.execute(text("INSERT INTO group_membership (account_id, group_id) VALUES (CAST(:a AS uuid), CAST(:g AS uuid))"),
                             {"a": self.ids[m], "g": gid})
        return str(gid)

    def share(self, source: str, *groups: str) -> None:
        self.c.policies.set_assignment(self.ids["sec"], "source", source, groups)

    def work(self) -> dict[str, int]:
        """Run every queued job, like a worker would."""
        out: dict[str, int] = {}
        while True:
            with self.c.db.transaction() as conn:
                job = conn.execute(text("SELECT id::text FROM ingestion_job WHERE state='queued' AND available_at <= clock_timestamp() "
                                        "ORDER BY created_at LIMIT 1")).scalar_one_or_none()
            if job is None:
                return out
            state, _ = self.c.runner.run(job, "test")
            out[state] = out.get(state, 0) + 1

    def sync(self, source: str) -> dict[str, int]:
        r = self.c.sync.scan(source, self.ids["admin"])
        self.work()
        return r

    def docs(self) -> dict[str, Any]:
        with self.c.db.transaction() as conn:
            return {r.path: r for r in conn.execute(text("SELECT id::text, path, status, status_reason, indexed_version, deleted_at FROM document"))}

    def find(self, who: str, q: str) -> list[str]:
        return [h.path for h in run_sync(self.c.search.search(self.ids[who], q)).hits]


@pytest.fixture
def w(c: Container, tmp_path: Path) -> World:
    return World(c, tmp_path / "data")


@pytest.fixture
def travel(w: World) -> SimpleNamespace:
    """Ann (group Staff) can read the travel policy; Bob cannot."""
    w.write("hr/travel.md", "# Travel\nEmployees may book premium economy for flights longer than six hours when a manager approves.\n")
    w.write("hr/leave.md", "# Leave\nParental leave requests go to the people team at least eight weeks before.\n")
    src = w.source()
    staff = w.group("Staff", "ann")
    w.sync(src)
    w.share(src, staff)
    w.work()
    return SimpleNamespace(src=src, staff=staff)


def sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for block in body.split("\n\n"):
        if block.startswith("event: "):
            name, data = block.split("\n", 1)
            out.append((name[7:], json.loads(data[6:])))
    return out


def valkey_url() -> str:
    url = os.environ.get("ES_TEST_VALKEY_URL", "redis://:testpw@127.0.0.1:56379/0")
    import redis

    try:
        redis.Redis.from_url(url).ping()
    except redis.RedisError:
        pytest.skip("no Valkey or Redis is running")
    return url
