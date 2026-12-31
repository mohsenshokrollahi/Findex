from functools import lru_cache
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BeforeValidator, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from enterprise_search.common.secret import Secret


def _to_secret(v: object) -> Secret:
    return v if isinstance(v, Secret) else Secret(str(v))


SecretStr = Annotated[Secret, BeforeValidator(_to_secret)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ES_", env_nested_delimiter="__", extra="ignore", arbitrary_types_allowed=True
    )

    service_name: str = "api"
    log_level: str = "INFO"
    database_url: SecretStr
    maintenance_database_url: SecretStr | None = None
    migration_database_url: SecretStr | None = None
    app_db_password: SecretStr | None = None
    maintenance_db_password: SecretStr | None = None
    valkey_url: SecretStr = Secret("redis://localhost:6379/0")
    rabbitmq_url: SecretStr | None = None
    qdrant_url: str = "http://localhost:6333"
    object_store_path: str = "/var/lib/enterprise-search/objects"
    session_ttl_seconds: int = Field(default=8 * 3600, ge=300, le=86400)
    kek_file: str = "/run/secrets/kek"
    tls_ca_file: str | None = None
    qdrant_api_key: SecretStr | None = None
    clamav_host: str | None = None
    offline: bool = False
    # model endpoints (through the TLS gates in the Compose deployment)
    vllm_url: str = "http://vllm:8000"
    tei_embed_url: str = "http://tei-embed:80"
    tei_rerank_url: str = "http://tei-rerank:80"
    generation_model: str = "Qwen/Qwen2.5-7B-Instruct"
    embedding_model: str = "BAAI/bge-m3"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    embedding_dimension: int = 1024
    ollama_url: str = "http://ollama:11434"
    data_host_dir: str | None = None  # where deploy/data/ is on the host; the containers see it as /data
    model_upload_dir: str = "/var/lib/enterprise-search/uploads"
    model_upload_max_gb: int = Field(default=20, ge=1, le=500)
    dcgm_url: str | None = None
    # bootstrap and identity
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: SecretStr | None = None
    bootstrap_security_username: str = "security"
    bootstrap_security_password: SecretStr | None = None
    entra_tenant_id: str | None = None
    entra_client_id: str | None = None
    entra_client_secret: SecretStr | None = None
    entra_redirect_uri: str | None = None
    secure_cookies: bool = True
    require_mfa: bool = True  # admin and data_security accounts need a one-time code
    # boundaries (comma-separated lists)
    data_roots: str = "/data"  # local folders may only be read below these
    source_host_allowlist: str = ""  # host names or CIDR ranges; empty allows LAN hosts except this server
    model_host_allowlist: str = ""  # extra model server host names, besides the configured ones
    extractor_socket: str | None = None  # unix socket of the network-less extractor container

    def items(self, value: str) -> list[str]:
        return [v.strip() for v in value.split(",") if v.strip()]

    def model_hosts(self) -> set[str]:
        urls = (self.vllm_url, self.tei_embed_url, self.tei_rerank_url, self.ollama_url)
        return {h for u in urls if (h := urlsplit(u).hostname)} | set(self.items(self.model_host_allowlist))

    def platform_hosts(self) -> set[str]:
        """Names of Findex's own services: never valid as a data source."""
        urls = [self.qdrant_url, self.database_url.reveal(), self.valkey_url.reveal(), self.vllm_url, self.tei_embed_url,
                self.tei_rerank_url, self.ollama_url]
        if self.rabbitmq_url:
            urls.append(self.rabbitmq_url.reveal())
        return {h for u in urls if (h := urlsplit(u).hostname)} | {"proxy", "web", "api", "worker", "scheduler", "localhost"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
