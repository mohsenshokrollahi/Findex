"""Builds the container from settings. Tests pass in-memory parts instead."""
import socket
import ssl
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import text

from enterprise_search.api.container import Container
from enterprise_search.api.ratelimit import ValkeyWindows, WindowStore
from enterprise_search.api.settings_schema import SECTIONS
from enterprise_search.audit.privacy import PrivacyService
from enterprise_search.audit.service import AuditService
from enterprise_search.auth.kv import KeyValueStore, ValkeyKV
from enterprise_search.auth.service import AuthService
from enterprise_search.auth.sessions import SessionService
from enterprise_search.authz.accounts import AccountService
from enterprise_search.authz.policy_service import PolicyService
from enterprise_search.authz.roles import AuthorizationService, PolicyCache
from enterprise_search.common.db.session import Database
from enterprise_search.common.objectstore import FileObjectStore
from enterprise_search.common.ports.protocols import VectorStoreAdapter
from enterprise_search.connectors.factory import ConnectorFactory
from enterprise_search.connectors.service import ConnectorService
from enterprise_search.ingestion.admission import ClamdScanner, NullScanner
from enterprise_search.ingestion.handlers import JobRunner
from enterprise_search.ingestion.ledger import JobLedger
from enterprise_search.ingestion.pipeline import IngestPipeline
from enterprise_search.llm.manager import LlmManager
from enterprise_search.llm.registry import ModelRegistry, ModelRepo
from enterprise_search.llm.uploads import UploadService
from enterprise_search.rag.conversations import ConversationService
from enterprise_search.rag.service import RagService
from enterprise_search.search.evaluation import EvaluationService
from enterprise_search.search.preview import PreviewService
from enterprise_search.search.service import SearchService
from enterprise_search.secrets.store import PostgresSecretStore, load_kek_from_file
from enterprise_search.settings.config import Settings
from enterprise_search.settings.service import SettingsService
from enterprise_search.sync.locks import LockStore, ValkeyLocks
from enterprise_search.sync.service import SyncService
from enterprise_search.vectorstore.index_versions import IndexVersionService
from enterprise_search.vectorstore.qdrant import QdrantVectorStore


def build_container(s: Settings, *, kv: KeyValueStore | None = None, windows: WindowStore | None = None, locks: LockStore | None = None,
                    store: VectorStoreAdapter | None = None, publish: Callable[..., None] | None = None,
                    http: httpx.AsyncClient | None = None, db: Database | None = None) -> Container:
    db = db or Database(s.database_url.reveal())
    valkey = s.valkey_url.reveal()
    kv = kv or ValkeyKV(valkey)
    windows = windows or ValkeyWindows(valkey)
    locks = locks or ValkeyLocks(valkey)
    store = store or QdrantVectorStore(s.qdrant_url, s.qdrant_api_key.reveal() if s.qdrant_api_key else None, s.tls_ca_file)
    if publish is None:
        from enterprise_search.ingestion.tasks import make_celery, publisher

        publish = publisher(make_celery(s))
    audit = AuditService(db)
    settings = SettingsService(db, audit, SECTIONS)
    secrets = PostgresSecretStore(db, load_kek_from_file(s.kek_file))
    sessions = SessionService(kv, s.session_ttl_seconds)
    auth = AuthService(db, sessions, audit, secrets, require_mfa=s.require_mfa, ttl=lambda: int(settings.get("limits.session_ttl_seconds")))
    cache = PolicyCache(auth.load_roles)
    authz = AuthorizationService(cache, lambda uid, action, _t: audit.record(uid, "authz.denied", action, "denied"))
    ledger = JobLedger(db)
    policies = PolicyService(db, ledger, audit)
    factory = ConnectorFactory(s.items(s.data_roots), sorted(s.platform_hosts()), s.items(s.source_host_allowlist))
    connectors = ConnectorService(db, factory, secrets, policies, audit, s.data_host_dir)
    llm = LlmManager(http)
    llm.registry = ModelRegistry(ModelRepo(db), audit, llm.probe, s.model_hosts())
    objects = FileObjectStore(s.object_store_path)
    versions = IndexVersionService(db, store, ledger, audit)
    scanner = ClamdScanner(s.clamav_host) if s.clamav_host else NullScanner()
    pipeline = IngestPipeline(db, connectors, store, objects, versions, llm, scanner, s.extractor_socket)
    search = SearchService(db, store, versions, llm, settings)
    conversations = ConversationService(db)

    def ping_db() -> None:
        with db.transaction() as c:
            c.execute(text("SELECT 1"))

    readiness: dict[str, Callable[[], None]] = {"postgres": ping_db}
    if isinstance(kv, ValkeyKV):
        readiness["valkey"] = kv.ping
    if isinstance(store, QdrantVectorStore):
        def ping_qdrant() -> None:
            tls: Any = ssl.create_default_context(cafile=s.tls_ca_file) if s.tls_ca_file else True
            httpx.get(f"{s.qdrant_url}/readyz", timeout=3, verify=tls, trust_env=False).raise_for_status()

        readiness["qdrant"] = ping_qdrant
    if s.rabbitmq_url:
        u: Any = urlsplit(s.rabbitmq_url.reveal())

        def ping_rabbit() -> None:
            socket.create_connection((u.hostname, u.port or (5671 if u.scheme == "amqps" else 5672)), timeout=3).close()

        readiness["rabbitmq"] = ping_rabbit
    return Container(
        config=s, db=db, audit=audit, settings=settings, sessions=sessions, auth=auth, authz=authz,
        accounts=AccountService(db, auth, audit, cache), policies=policies, privacy=PrivacyService(db, audit), connectors=connectors,
        ledger=ledger, sync=SyncService(db, connectors, ledger, locks, audit, publish), runner=JobRunner(ledger, pipeline), store=store,
        objects=objects, versions=versions, llm=llm, uploads=UploadService(db, audit, llm, s.model_upload_dir, s.ollama_url, s.model_upload_max_gb),
        search=search, preview=PreviewService(search, objects), evaluation=EvaluationService(db, search), conversations=conversations,
        rag=RagService(search, llm, conversations, settings), windows=windows, publish=publish, readiness=readiness)
