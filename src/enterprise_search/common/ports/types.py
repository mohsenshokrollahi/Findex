"""Input and output contracts shared by the extension-point protocols."""
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

DenseVec = Sequence[float]
SparseVec = Mapping[int, float]
Filter = Mapping[str, Any]


class ConnectionFailure(StrEnum):
    HOST_UNREACHABLE = "host unreachable"
    AUTH_REJECTED = "authentication rejected"
    PATH_NOT_FOUND = "path not found"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class SourceObject:
    object_id: str
    path: str
    size: int
    modified_at: datetime
    content_type: str | None = None
    owner: str | None = None
    content_hash: str | None = None


@dataclass(frozen=True)
class ConnectionResult:
    ok: bool
    failure: ConnectionFailure | None = None
    detail: str | None = None


@dataclass(frozen=True)
class AccessResult:
    list_ok: bool
    read_ok: bool
    list_error: str | None = None
    read_error: str | None = None


@dataclass(frozen=True)
class SourceEvent:
    kind: str  # created | modified | deleted
    object_id: str
    occurred_at: datetime


@dataclass(frozen=True)
class ExtractedText:
    text: str
    locations: Sequence[Mapping[str, Any]] = ()  # page, sheet, heading_path, char ranges
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExtractionError:
    reason: str


@dataclass(frozen=True)
class ChunkRecord:
    chunk_id: str
    document_id: str
    document_version: int
    dense: DenseVec
    sparse: SparseVec
    text: str
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class Scored:
    chunk_id: str
    score: float
    payload: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CollectionStats:
    chunk_count: int
    dimension: int


@dataclass(frozen=True)
class GenerateRequest:
    model: str
    messages: Sequence[Mapping[str, str]]
    max_tokens: int | None = None
    temperature: float | None = None


@dataclass(frozen=True)
class GenerateResponse:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass(frozen=True)
class TokenEvent:
    text: str
    done: bool = False
    prompt_tokens: int | None = None  # set on the event that carries the server's usage report
    completion_tokens: int | None = None


@dataclass(frozen=True)
class EmbedRequest:
    model: str
    inputs: Sequence[str]


@dataclass(frozen=True)
class EmbedResponse:
    vectors: Sequence[DenseVec]


@dataclass(frozen=True)
class RerankRequest:
    model: str
    query: str
    documents: Sequence[str]


@dataclass(frozen=True)
class RerankResponse:
    scores: Sequence[float]


@dataclass(frozen=True)
class HealthResult:
    healthy: bool
    latency_ms: float | None = None
    detail: str | None = None


@dataclass(frozen=True)
class KeywordHit:
    chunk_id: str
    score: float


# Future extension points (R31.5): each states an input and an output contract.
@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None = None
    confidence: float | None = None


@dataclass(frozen=True)
class TranslatedText:
    text: str
    source_language: str
    target_language: str


@dataclass(frozen=True)
class ModelAdapterSpec:
    name: str
    base_model: str
    artifact_uri: str


@dataclass(frozen=True)
class Summary:
    document_id: str
    text: str
    source_chunk_ids: Sequence[str]


@dataclass(frozen=True)
class KnowledgeArticle:
    title: str
    body: str
    source_chunk_ids: Sequence[str]


@dataclass(frozen=True)
class SecretMeta:
    ref: str
    version: int
    rotated_at: datetime | None = None
