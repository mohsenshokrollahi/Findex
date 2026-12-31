"""Everything the API, worker and scheduler share."""
from collections.abc import Callable
from dataclasses import dataclass, field

from enterprise_search.api.ratelimit import WindowStore
from enterprise_search.audit.privacy import PrivacyService
from enterprise_search.audit.service import AuditService
from enterprise_search.auth.service import AuthService
from enterprise_search.auth.sessions import SessionService
from enterprise_search.authz.accounts import AccountService
from enterprise_search.authz.policy_service import PolicyService
from enterprise_search.authz.roles import AuthorizationService
from enterprise_search.common.db.session import Database
from enterprise_search.common.ports.protocols import ObjectStore, VectorStoreAdapter
from enterprise_search.connectors.service import ConnectorService
from enterprise_search.ingestion.handlers import JobRunner
from enterprise_search.ingestion.ledger import JobLedger
from enterprise_search.llm.manager import LlmManager
from enterprise_search.llm.uploads import UploadService
from enterprise_search.rag.conversations import ConversationService
from enterprise_search.rag.service import RagService
from enterprise_search.search.evaluation import EvaluationService
from enterprise_search.search.preview import PreviewService
from enterprise_search.search.service import SearchService
from enterprise_search.settings.config import Settings
from enterprise_search.settings.service import SettingsService
from enterprise_search.sync.service import SyncService
from enterprise_search.vectorstore.index_versions import IndexVersionService


@dataclass
class Container:
    config: Settings
    db: Database
    audit: AuditService
    settings: SettingsService
    sessions: SessionService
    auth: AuthService
    authz: AuthorizationService
    accounts: AccountService
    policies: PolicyService
    privacy: PrivacyService
    connectors: ConnectorService
    ledger: JobLedger
    sync: SyncService
    runner: JobRunner
    store: VectorStoreAdapter
    objects: ObjectStore
    versions: IndexVersionService
    llm: LlmManager
    uploads: UploadService
    search: SearchService
    preview: PreviewService
    evaluation: EvaluationService
    conversations: ConversationService
    rag: RagService
    windows: WindowStore
    publish: Callable[..., None]
    readiness: dict[str, Callable[[], None]] = field(default_factory=dict)
