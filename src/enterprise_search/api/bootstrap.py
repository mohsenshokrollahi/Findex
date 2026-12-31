"""First-run seeding (R25.2): an initial Admin through a local account, the default models, the first Index_Version."""
import logging
from dataclasses import dataclass

from sqlalchemy import text

from enterprise_search.api.container import Container
from enterprise_search.settings.config import Settings

log = logging.getLogger(__name__)


@dataclass
class SeedResult:
    admin_created: bool
    models_registered: list[str]
    index_version: str | None


async def seed(c: Container, s: Settings) -> SeedResult:
    """Idempotent: anything that already exists is left alone."""
    created = False
    first = [(s.bootstrap_admin_username, s.bootstrap_admin_password, "admin"),
             (s.bootstrap_security_username, s.bootstrap_security_password, "data_security")]
    for username, password, role in first:
        if password is None or not password:
            continue
        with c.db.transaction() as conn:
            exists = conn.execute(text("SELECT 1 FROM account a JOIN role_assignment r ON r.account_id = a.id "
                                       "WHERE a.username = :u OR r.role = :r"), {"u": username, "r": role}).first()
        if not exists:
            c.auth.create_local_account(username, password.reveal(), [role])
            created = True
    registered: list[str] = []
    wanted = [("tei", s.tei_embed_url, s.embedding_model, "embedding"),
              ("tei", s.tei_rerank_url, s.reranker_model, "rerank"),
              ("vllm", s.vllm_url, s.generation_model, "generation")]
    for provider, endpoint, ident, type_ in wanted:
        if endpoint and c.llm.registry.repo.find(provider, ident) is None:
            try:
                rec = await c.llm.registry.register(provider=provider, endpoint=endpoint, identifier=ident, type=type_)
                registered.append(rec.identifier)
            except Exception as e:  # an inference container that is still starting: retried on the next start
                log.warning("could not register %s yet: %s", ident, e)
    iv: str | None = None
    emb = c.llm.registry.repo.find("tei", s.embedding_model)
    if emb is not None and c.versions.active() is None:
        iv = await c.versions.create(_system_actor(c), emb.id,
                                     s.embedding_dimension, model_identifier=emb.identifier)
        await c.versions.activate(_system_actor(c), iv)
    return SeedResult(created, registered, iv)


def _system_actor(c: Container) -> str:
    """The audit trail needs an actor: the bootstrap admin when one exists."""
    with c.db.transaction() as conn:
        r = conn.execute(text("SELECT a.id::text FROM account a JOIN role_assignment r ON r.account_id=a.id "
                              "WHERE r.role='admin' ORDER BY a.created_at LIMIT 1")).scalar_one_or_none()
    return str(r) if r else "bootstrap"
