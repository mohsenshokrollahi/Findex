"""Extension-point protocols. Only adapters import vendor clients; core code depends on these."""
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from typing import Any, BinaryIO, Protocol, runtime_checkable

from enterprise_search.common.ports.types import (
    AccessResult,
    ChunkRecord,
    CollectionStats,
    ConnectionResult,
    DenseVec,
    EmbedRequest,
    EmbedResponse,
    ExtractedText,
    ExtractionError,
    Filter,
    GenerateRequest,
    GenerateResponse,
    HealthResult,
    KeywordHit,
    KnowledgeArticle,
    ModelAdapterSpec,
    RerankRequest,
    RerankResponse,
    Scored,
    SecretMeta,
    SourceEvent,
    SourceObject,
    SparseVec,
    Summary,
    TokenEvent,
    Transcript,
    TranslatedText,
)


@runtime_checkable
class Extractor(Protocol):
    content_types: Sequence[str]

    def extract(self, data: bytes, content_type: str) -> ExtractedText | ExtractionError: ...


@runtime_checkable
class EventSource(Protocol):
    def events(self) -> Iterator[SourceEvent]: ...
    def close(self) -> None: ...


@runtime_checkable
class Connector(Protocol):
    def list(self, prefix: str | None) -> Iterator[SourceObject]: ...
    def read(self, object_id: str) -> BinaryIO: ...
    def stat(self, object_id: str) -> SourceObject: ...
    def test_connection(self) -> ConnectionResult: ...  # 30 s timeout
    def validate_access(self) -> AccessResult: ...  # list and read reported separately
    def subscribe(self) -> EventSource | None: ...


@runtime_checkable
class ModelProvider(Protocol):
    async def generate(self, req: GenerateRequest) -> GenerateResponse: ...
    def stream(self, req: GenerateRequest) -> AsyncIterator[TokenEvent]: ...
    async def embed(self, req: EmbedRequest) -> EmbedResponse: ...
    async def rerank(self, req: RerankRequest) -> RerankResponse: ...
    async def health(self) -> HealthResult: ...


@runtime_checkable
class VectorStoreAdapter(Protocol):
    async def create_collection(self, collection: str, dimension: int) -> None: ...
    async def delete_collection(self, collection: str) -> None: ...
    async def switch_alias(self, alias: str, collection: str) -> None: ...  # atomic
    async def upsert(self, collection: str, chunks: Sequence[ChunkRecord]) -> None: ...  # all-or-nothing
    async def delete(self, collection: str, flt: Filter) -> int: ...
    async def set_payload(self, collection: str, flt: Filter, payload: Mapping[str, Any]) -> int: ...
    async def query_by_vector(self, collection: str, vec: DenseVec, k: int, flt: Filter) -> list[Scored]: ...
    async def query_sparse(self, collection: str, vec: SparseVec, k: int, flt: Filter) -> list[Scored]: ...
    async def query_by_filter(self, collection: str, flt: Filter, limit: int) -> list[ChunkRecord]: ...
    async def stats(self, collection: str) -> CollectionStats: ...


@runtime_checkable
class KeywordIndex(Protocol):
    async def index(self, collection: str, chunks: Sequence[ChunkRecord]) -> None: ...
    async def delete(self, collection: str, flt: Filter) -> int: ...
    async def query(
        self, collection: str, text: str, k: int, flt: Filter, phrases: Sequence[str] = ()
    ) -> list[KeywordHit]: ...


@runtime_checkable
class SecretStore(Protocol):
    def get(self, ref: str) -> str: ...
    def put(self, ref: str, value: str) -> SecretMeta: ...
    def rotate(self, ref: str, new_value: str) -> SecretMeta: ...


@runtime_checkable
class ObjectStore(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...


# --- Future extension points (R31.5) -------------------------------------------------------------
@runtime_checkable
class VoiceInput(Protocol):
    """Audio bytes and an optional language hint in; a transcript out."""

    def transcribe(self, audio: bytes, mime_type: str, language: str | None = None) -> Transcript: ...


@runtime_checkable
class MultilingualHandler(Protocol):
    """Detects the query language and translates queries and answers."""

    def detect_language(self, text: str) -> str: ...
    def translate(self, text: str, source_language: str, target_language: str) -> TranslatedText: ...


@runtime_checkable
class FineTunedModelProvider(Protocol):
    """Registers a fine-tuned adapter on a base model and exposes it as a model identifier."""

    def register_adapter(self, spec: ModelAdapterSpec) -> str: ...
    def list_adapters(self) -> Sequence[ModelAdapterSpec]: ...


@runtime_checkable
class DocumentSummarizer(Protocol):
    """Extracted document chunks in; a summary citing its source chunks out."""

    async def summarize(self, document_id: str, chunks: Sequence[str], chunk_ids: Sequence[str]) -> Summary: ...


@runtime_checkable
class KnowledgeArticleGenerator(Protocol):
    """A topic and supporting chunks in; a draft article citing its source chunks out."""

    async def generate(self, topic: str, chunks: Sequence[str], chunk_ids: Sequence[str]) -> KnowledgeArticle: ...
