# Design Document

## Overview

The Enterprise AI Search Platform lets employees search enterprise content and get grounded, cited answers from locally hosted language models. Content never leaves the organization's environment. This document is the design for `requirements.md` and also contains the architecture deliverables required by Requirement 32 (and Requirements 10.5, 23.12, 25.6, 28.8).

### Design Summary

| Decision area | Decision |
|---|---|
| Frontend | Next.js + TypeScript, UI only. No business logic. |
| Backend | FastAPI (Python 3.12), stateless, versioned `/api/v1`. |
| Generation serving | vLLM as the production provider, Ollama as the second provider for long-tail and on-demand models. Both sit behind the `LLM_Manager` through OpenAI-compatible adapters. |
| Embedding / reranking serving | Hugging Face Text Embeddings Inference (TEI) or an equivalent in-process server, behind the `LLM_Manager`. |
| Default Embedding_Model | `BAAI/bge-m3` (dense, 1024 dimensions). |
| Default Reranker_Model | `BAAI/bge-reranker-v2-m3`. |
| Default Vector_Store | Qdrant, with dense vectors and BM25-style sparse vectors in one collection. |
| Default chunking | Structure-aware recursive chunking, 512 tokens, 15% overlap, heading path stored as metadata. |
| Job execution | Celery workers on RabbitMQ, backed by a PostgreSQL job ledger with leases. Valkey is used for sessions, cache and rate limiting only. |
| Relational store | PostgreSQL (metadata, users, ACLs, jobs, audit log). |
| Object storage | `ObjectStore` port with a filesystem-volume implementation in the MVP (extracted text, previews, exports, backups, offline bundles). Only the local filesystem is used. |
| Identity | Entra ID through OIDC (authorization code with PKCE), local break-glass accounts, platform RBAC. |
| Observability | OpenTelemetry, Prometheus, Grafana, Loki (logs), Tempo (traces). |
| Deployment | Docker Compose first. Kubernetes artifacts in Phase 2. The same image digests everywhere. |

### Assumptions (from requirements.md)

A1 one GPU server with 24 GB or more VRAM. A2 platform-defined ACL groups in the MVP. A3 English primary, multilingual-capable models, OCR in Phase 2. A4 Entra ID primary, local break-glass accounts. A5 local and shared folders, SMB, NFS and FTP/FTPS in the MVP; no cloud services. A6 up to 1 million documents and 100 concurrent users. A7 technical controls only for GDPR and SOC 2.

### Sizing Note That Affects Everything

Requirement A6 counts documents, but vector storage scales with chunks. At 512-token chunks, a document averages 10 to 30 chunks, so 1 million documents is roughly 10 to 30 million chunks. The MVP full-scale target therefore falls in the **10M-chunk tier** of the capacity model, not the 1M-chunk tier. The 16 vCPU / 64 GB single node in Requirement 25.1 holds roughly 3 to 5 million chunks with vectors in RAM. Larger corpora on that node require quantized vectors and on-disk storage (see Capacity Model). This is recorded as risk R2 and challenge C9.

---

## Architecture

### System Architecture

The platform is a set of stateless services around three stateful stores and a GPU inference tier.

- **Edge**: a reverse proxy (Traefik or Envoy) terminates TLS 1.2+ and routes `/` to the Web_UI and `/api` to the API_Service on the same origin. This removes CORS and keeps the session cookie `HttpOnly`, `Secure` and `SameSite=Lax`.
- **Application tier (stateless)**: API_Service, Search_Service, RAG_Service, LLM_Manager, Auth_Service, Authorization_Service, Sync_Service, and ingestion workers. The first six ship as one FastAPI modular monolith image with separate process entry points (`api`, `worker`, `scheduler`). This limits the MVP to a few images while keeping module boundaries (ports and adapters) so any module can later be split into its own service. All state lives in the stores below, which satisfies Requirement 23.3.
- **State tier**: PostgreSQL (system of record), Qdrant (vectors, sparse vectors, chunk text, ACL payload), encrypted filesystem volume behind the `ObjectStore` port (blobs), RabbitMQ (durable queues), Valkey (sessions, cache, rate limits).
- **Inference tier**: vLLM (generation), Ollama (secondary generation), TEI (embedding and reranking). Reached only through the LLM_Manager.
- **Security and ops tier**: ClamAV (malware scan), Secret_Store, OpenTelemetry Collector, Prometheus, Grafana, Loki, Tempo, DCGM exporter (GPU metrics).

Design principles:

1. **Ports and adapters** for every replaceable thing: `Connector`, `VectorStoreAdapter`, `ModelProvider`, `Extractor`, `SecretStore`, `Cache`, `KeywordIndex`. Only adapters import vendor clients (Requirements 3.6, 7.9, 10.1, 31.1, 31.6).
2. **Postgres is the source of truth** for documents, ACLs, jobs and index versions. The vector store is a derived, rebuildable index.
3. **Idempotent, versioned writes.** Chunk IDs are deterministic (`uuid5(document_id, document_version, chunk_ordinal, index_version)`), so a replayed job writes the same points.
4. **Fail closed on authorization**, fail soft on quality features (reranker, graph, cache).

### Component Diagram

```mermaid
flowchart TB
  subgraph Client
    UI["Web_UI - Next.js"]
    EXT["External API clients"]
  end
  subgraph Edge
    PX["Reverse proxy - TLS 1.2+"]
  end
  subgraph App["Application tier - stateless"]
    API["API_Service - FastAPI"]
    AUTH["Auth_Service"]
    AUTHZ["Authorization_Service"]
    SEARCH["Search_Service"]
    RAG["RAG_Service"]
    LLMM["LLM_Manager"]
    ROUTER["Query_Router - Phase 2"]
    SYNC["Sync_Service - scheduler and event consumer"]
    WORK["Ingestion workers - Celery"]
    PIPE["Ingestion_Pipeline modules: scan, extract, chunk, embed, index"]
    CONN["Connectors: LocalFolder, SMB, NFS, FTP"]
    AGENT["Agent_Service - Phase 2"]
    CACHE["Cache_Service - Phase 2"]
    KG["Knowledge_Graph - Phase 2"]
  end
  subgraph State
    PG[("PostgreSQL")]
    QD[("Qdrant - Vector_Store")]
    OBJ[("Object store volume")]
    MQ[("RabbitMQ")]
    RD[("Valkey")]
    SEC["Secret_Store"]
  end
  subgraph Inference["Inference tier - GPU"]
    VLLM["vLLM"]
    OLL["Ollama"]
    TEI["TEI: embedding and reranker"]
  end
  subgraph Ops
    CLAM["ClamAV"]
    OTEL["OTel Collector"]
    PROM["Prometheus"]
    GRAF["Grafana"]
  end
  IDP["Entra ID"]

  UI --> PX
  EXT --> PX
  PX --> API
  API --> AUTH
  AUTH --> IDP
  API --> AUTHZ
  API --> SEARCH
  API --> RAG
  API --> SYNC
  RAG --> SEARCH
  RAG --> LLMM
  RAG --> ROUTER
  RAG --> CACHE
  AGENT --> SEARCH
  AGENT --> RAG
  SEARCH --> LLMM
  SEARCH --> QD
  SEARCH --> KG
  LLMM --> VLLM
  LLMM --> OLL
  LLMM --> TEI
  SYNC --> CONN
  SYNC --> MQ
  MQ --> WORK
  WORK --> PIPE
  PIPE --> CLAM
  PIPE --> LLMM
  PIPE --> QD
  PIPE --> OBJ
  API --> PG
  AUTHZ --> PG
  AUTH --> RD
  CACHE --> RD
  WORK --> PG
  SYNC --> PG
  CONN --> SEC
  AUTH --> SEC
  API --> OTEL
  WORK --> OTEL
  OTEL --> PROM
  PROM --> GRAF
```

### Data Flow Diagrams

#### Ingestion Data Flow

```mermaid
flowchart LR
  A["Data_Source change: scan, event, manual sync"] --> B["Sync_Service diff vs Postgres documents"]
  B -->|"new or modified"| C["Insert ingestion_job and publish to RabbitMQ"]
  B -->|"deleted"| D["Delete job"]
  C --> E["Worker leases job - heartbeat"]
  E --> F["Fetch bytes via Connector"]
  F --> G["Size check, content-type sniff, ClamAV scan - 60 s limit"]
  G -->|"malware or unsupported"| Q["Quarantine and record reason"]
  G --> H["Extractor registry: text plus page, heading, sheet"]
  H --> I["Store extracted text in the object store"]
  I --> J["Structure-aware chunker"]
  J --> K["Embed dense via LLM_Manager and BM25 sparse in app"]
  K --> L["Qdrant upsert, visible=false, new version"]
  L --> M["Activate: visible=true then delete previous version chunks"]
  M --> N["Postgres: document version, status, counters"]
  D --> O["Delete chunks by document_id in Qdrant and Postgres rows"]
  E -->|"error"| R["Retry 5 s, 25 s, 125 s then failed"]
  L -->|"error"| S["Compensate: delete staged chunks"]
```

#### Search Data Flow

```mermaid
sequenceDiagram
  participant U as Web_UI
  participant A as API_Service
  participant Z as Authorization_Service
  participant S as Search_Service
  participant L as LLM_Manager
  participant Q as Qdrant
  participant P as Postgres
  U->>A: GET /api/v1/search (query, filters)
  A->>A: validate query and quote balance
  A->>Z: resolve roles and ACL groups
  Z-->>A: allow, groups (empty or failure means zero results)
  A->>S: search(query, filters, groups)
  S->>L: embed query with active Index_Version model
  S->>Q: dense top 100 with ACL and filter payload conditions
  S->>Q: sparse BM25 top 100 with same conditions, plus phrase conditions
  S->>S: reciprocal rank fusion and dedupe
  S->>L: rerank top N (default 50) within 2 s
  S->>P: authoritative ACL re-check of result document IDs
  S-->>A: top 10 chunks, reranked flag, trace_id
  A-->>U: results
```

#### RAG Data Flow

```mermaid
sequenceDiagram
  participant U as Web_UI
  participant A as API_Service
  participant R as RAG_Service
  participant S as Search_Service
  participant M as LLM_Manager
  participant G as Generation_Model
  U->>A: POST /api/v1/chat/messages (stream)
  A->>R: question, conversation, model choice
  R->>R: rewrite follow-up into standalone query (if prior turns)
  R->>S: search(user groups)
  S-->>R: reranked chunks with scores
  alt no chunk at or above relevance threshold
    R-->>U: not found message, zero citations, no generation
  else
    R->>R: dedupe 0.95, ensure per-document coverage, fit context budget
    R->>M: generate(model, prompt with numbered context)
    M->>G: stream
    G-->>U: tokens via SSE
    R->>R: validate citations, flag unsupported, compute Confidence_Score
    R-->>U: final event: citations, confidence estimate, model name
  end
```

### Deployment Topologies

All three topologies use the same container images, referenced by digest (Requirement 25.5). Only configuration (Compose profile, Helm values) differs.

#### Single Node

One host (16 vCPU, 64 GB RAM, one GPU of 24 GB or more). All services run on one Docker network from the `single-node` Compose profile with one replica each. Inference containers use the NVIDIA runtime.

```mermaid
flowchart TB
  subgraph HOST["Single host - 16 vCPU, 64 GB, 1 GPU"]
    subgraph NET["docker network: platform - TLS between services"]
      PX["proxy :443"]
      UI["web-ui"]
      API["api"]
      WK["worker x1"]
      SCH["scheduler"]
      PG[("postgres")]
      QD[("qdrant")]
      MN[("object store volume")]
      MQ[("rabbitmq")]
      RD[("valkey")]
      CL["clamav"]
      VL["vllm - GPU"]
      TE["tei - GPU"]
      OB["otel, prometheus, grafana, loki, tempo, dcgm"]
    end
  end
  USER["Browser"] --> PX
  PX --> UI
  PX --> API
  API --> PG
  API --> QD
  API --> RD
  API --> VL
  API --> TE
  WK --> MQ
  WK --> QD
  WK --> MN
  WK --> CL
  SCH --> MQ
  API --> OB
```

#### Docker Compose (multi-service, scalable)

Same engine, with the `scaled` profile. Stateless services get `--scale` replicas behind the proxy. Inference runs on a separate GPU host. Postgres, the object store and Qdrant can be external. A separate `internal: true` network holds the inference containers, which gives the offline profile (Requirement 19.8) its egress block.

```mermaid
flowchart TB
  USER["Browser and API clients"] --> PX
  subgraph H1["App host"]
    PX["proxy"]
    UI["web-ui x2"]
    API["api x3"]
    WK["worker x4"]
    SCH["scheduler x1"]
    RD[("valkey")]
    MQ[("rabbitmq")]
    OBS["otel, prometheus, grafana, loki, tempo"]
  end
  subgraph H2["Data host"]
    PG[("postgres")]
    QD[("qdrant")]
    MN[("object store volume")]
    CL["clamav"]
  end
  subgraph H3["GPU host - network internal: true"]
    VL["vllm"]
    OL["ollama"]
    TE["tei"]
    DC["dcgm-exporter"]
  end
  PX --> UI
  PX --> API
  API --> PG
  API --> QD
  API --> RD
  API -->|"mTLS or TLS"| VL
  API --> TE
  API --> OL
  WK --> MQ
  WK --> QD
  WK --> MN
  WK --> CL
  SCH --> MQ
  DC --> OBS
```

#### Kubernetes (Phase 2)

```mermaid
flowchart TB
  ING["Ingress controller - TLS"] --> UIS["Service web-ui"]
  ING --> APIS["Service api"]
  subgraph NS1["namespace: platform-app"]
    UID["Deployment web-ui - HPA"]
    APID["Deployment api - HPA on CPU and RPS"]
    WKD["Deployment worker - KEDA on queue depth"]
    SCHD["Deployment scheduler - 1 replica with leader election"]
  end
  subgraph NS2["namespace: platform-data"]
    PGS[("StatefulSet postgres - operator, 2 replicas")]
    QDS[("StatefulSet qdrant - shards x replicas")]
    MQS[("StatefulSet rabbitmq - 3 nodes quorum queues")]
    RDS[("StatefulSet valkey")]
    S3X[("object store PVC")]
  end
  subgraph NS3["namespace: platform-inference - GPU node pool, taints and tolerations"]
    VLD["Deployment vllm - nvidia.com/gpu"]
    TED["Deployment tei - nvidia.com/gpu"]
    OLD["Deployment ollama"]
  end
  subgraph NS4["namespace: platform-obs"]
    PR["Prometheus operator"]
    GR["Grafana"]
    LK["Loki and Tempo"]
  end
  APIS --> APID
  UIS --> UID
  APID --> PGS
  APID --> QDS
  APID --> RDS
  APID --> VLD
  APID --> TED
  WKD --> MQS
  WKD --> QDS
  WKD --> S3X
  PR --> APID
  PR --> VLD
  NP["NetworkPolicy: default deny ingress and egress, explicit allows; cert-manager for TLS"]
```

Rolling updates use `maxUnavailable: 0`, readiness probes on `/ready` and PodDisruptionBudgets with `minAvailable: 1` (Requirement 25.11).

### Technology Recommendations

Each row states a rationale and the requirement or constraint it satisfies (Requirement 32.1).

| Area | Recommendation | Rationale | Satisfies |
|---|---|---|---|
| Web UI | Next.js + TypeScript (user proposal) | Mature streaming and component ecosystem, strong typing against the OpenAPI client. Used as UI only. | R1, R2, R27 |
| API | FastAPI (user proposal) | Async streaming (SSE), OpenAPI generation, Pydantic validation at the trust boundary. | R26 |
| Generation | vLLM primary, Ollama secondary | See evaluation below. | R3, R4, R12.11, R23 |
| Embedding/rerank serving | TEI | Batching, high throughput, one container per model, Prometheus metrics. | R9, R11, R30.5 |
| Embedding model | bge-m3 | See defaults. | R9.11 |
| Reranker | bge-reranker-v2-m3 | See defaults. | R11.5 |
| Vector store | Qdrant | See defaults. | R10, R11, R17 |
| Relational DB | PostgreSQL 16 | Transactions for settings plus audit (R27.6), partitioned audit table, row-level constraints. | R16, R20, R27 |
| Object store | Filesystem volume behind an `ObjectStore` port | No extra service and no licence concern. MinIO (AGPL) and cloud object storage are not used. | R19.4, R25.9 |
| Queue / jobs | Celery on RabbitMQ with Postgres job ledger | See evaluation below. | R8.8, R14, R23.9 |
| Cache, sessions | Valkey (BSD-licensed, Redis-protocol compatible; used with the redis-py client) | Sessions with revocation (R15.7), rate limiting (R23.8), Phase 2 cache. | R15, R23, R24 |
| Identity | Entra ID OIDC + local accounts (Argon2id) | Standard protocol, no custom SAML. | R15 |
| Secrets | `SecretStore` port. MVP adapter: envelope-encrypted rows in Postgres, key-encryption key from a file or KMS. Phase 2: OpenBao, Vault or External Secrets Operator. | No extra service to run in the MVP. Rotation read with a 30 s TTL cache meets R19.6. | R7.6, R19 |
| Malware scan | ClamAV | Local and offline-capable signatures. | R8.13 |
| Extraction | Per-format libraries (pdfminer.six or pypdfium2, python-docx, openpyxl, python-pptx, stdlib csv/json, markdown) behind `Extractor` | Page, sheet and heading metadata; avoids Tika's JVM. Avoid AGPL libraries (for example PyMuPDF) unless licence-cleared. | R8.1, R8.4, R31.1 |
| Observability | OpenTelemetry, Prometheus, Grafana, Loki, Tempo, DCGM exporter | Required formats and dashboards. | R22 |
| Packaging | Docker Compose, Helm in Phase 2 | Matches the user's "Docker first". | R25 |

#### Honest Evaluation of the Proposed Stack

**1. Ollama vs vLLM for production concurrency.**
Ollama is simple and swaps models in and out of VRAM, but it handles concurrent requests with a small parallel-slot limit and no continuous batching tuned for throughput. At 20 concurrent generations with a 3 s time-to-first-token target (R12.11), vLLM's continuous batching, paged KV cache and prefix caching are the right engine. vLLM serves one model per process and loads it up front, so it does not swap models on demand. Recommendation:
- vLLM for the one or two production Generation_Models (an 8B-class model quantized to AWQ or FP8 fits a 24 GB GPU with room for KV cache).
- Ollama for the long tail of models (Requirement 3.7's five families), developer machines, and on-demand loading (R30.3, Phase 2).
- Both implemented as `ModelProvider` adapters over the OpenAI-compatible HTTP API, which also satisfies R3.6 (two providers, no provider-specific parameters outside the manager).
- Requirement 3.7 says the manager must be able to register and serve at least one model from each of five families. It does not require all of them loaded at once. On a single 24 GB GPU only one or two generation models plus the embedding and reranker models fit at the same time. The design states this limit explicitly (risk R1).

**2. Celery + Valkey vs a durable workflow engine.**
Valkey as a Celery broker can lose tasks on a restart or when a task outlives the visibility timeout, and long ingestion tasks (large PDFs, re-index runs) make that likely. Requirement 23.9 says no job may be lost within 120 s of a worker crash. Options:

| Option | Durability | Ops cost | Fit |
|---|---|---|---|
| Celery + Valkey | Weak by default | Low | Rejected as the job source of truth |
| Celery + RabbitMQ (quorum queues, `acks_late`) + Postgres job ledger with leases | Strong | Low to medium | **Selected for MVP** |
| Temporal | Strongest, built-in retries, timers, sagas | High (cluster, new programming model) | Phase 2 candidate if OCR, graph extraction and agent tasks make workflows multi-step |
| Postgres-only queue | Strong, simple | Low | Valid alternative. With no bucket-event source in the MVP, the AMQP target is no longer a differentiator |

The `ingestion_jobs` table records state, attempt, `lease_expires_at` and `heartbeat_at`. A reaper requeues any `running` job whose lease expired (within 120 s, R23.9). Every pipeline step is idempotent (deterministic chunk IDs, staged-then-activate writes), so duplicate delivery is harmless.

**3. Qdrant sparse/BM25 vs a separate keyword engine.**
Qdrant stores sparse vectors with an IDF modifier, supports server-side hybrid queries with rank fusion, and applies the same payload filters to dense and sparse queries. One store means one ACL filter implementation, one consistency boundary, and one delete path. A separate engine (OpenSearch or Elasticsearch) gives stronger analyzers, native phrase queries and mature BM25, at the price of a second index, a second ACL filter, dual writes and a JVM cluster. Recommendation: Qdrant-only in the MVP behind a `KeywordIndex` port; BM25 sparse vectors are produced in the application (for example with fastembed's BM25 encoder). Exact phrase matching (R11.2) uses a Qdrant full-text payload index with phrase matching. Whether the deployed Qdrant version supports phrase matching and the required tokenizer settings must be confirmed in spike S1. If it does not, the fallback is to add OpenSearch behind `KeywordIndex` (Phase 2) and in the interim apply the phrase as a post-filter on a larger candidate window with a visible "phrase filter applied after retrieval" flag.

**4. bge-m3 vs bge-large-en-v1.5.**
bge-large-en-v1.5 is English-only with a 512-token input limit. bge-m3 is multilingual, accepts up to 8,192 tokens, and has the same 1024 dimension. Requirement 9.11 asks for English and multilingual support and A3 says "multilingual-capable". bge-m3 costs more compute per token (larger vocabulary and model) but avoids a forced re-index when the first non-English document arrives. Selected: bge-m3 (dense only; BM25 sparse is computed separately, since bge-m3's learned sparse output is not needed and needs a different serving path).

**5. ACL filtering as a payload filter.**
Filtering in the vector store during ANN search is correct and fast when the filter field has a payload index (keyword index on `acl_groups`, and indexes on `data_source_id`, `file_type`, `owner`, `tags`, `modified_at`). It avoids over-fetch and post-filtering, which could leak counts or return too few results. Known weaknesses and mitigations:
- *Bulk ACL change cost.* A group change on a large folder means updating the payload of many chunks. The platform runs the update as a tracked job using `set_payload` by filter. Because Postgres holds the authoritative ACL, every search also re-checks result document IDs against Postgres before returning, so **revocations take effect immediately** even while payloads are stale. Grants are best effort within 60 s for scopes up to about 50,000 documents and run as a background job above that (risk R4, requirement challenge C5).
- *Group count.* Users in many groups produce large `any-of` filters. The limit is 100 groups per document (R17.1) and a configured cap per user, above which the user's groups are collapsed to roles through a derived "access scope" ID.
- *Filter cardinality.* Very restrictive filters degrade HNSW recall. Qdrant switches to filtered payload search for highly selective filters. Benchmark in spike S2.
- Missing or empty ACL means the chunk is excluded: the filter requires `acl_groups` non-empty and a match.

**6. Embedding versioning with separate collections.**
Selected. One Qdrant collection per `Index_Version` (`chunks_v{n}`) and an alias (`chunks_active`) that is switched atomically on activation (R9.5, R9.7). A new collection allows a different embedding dimension, independent deletion after the retention period, and evaluation against the pending collection without touching the active one (R13.3). Cost: roughly double the storage while two versions coexist, and during a build, new or changed documents are dual-written to the active and pending collections. Alternative of named vectors in one collection was rejected: it cannot isolate failures, mixes lifecycles, and complicates rollback.

### Default Model, Store and Chunking Recommendations

Exactly one default of each (Requirement 32.3).

#### Default Vector_Store: Qdrant

Selection criteria: filtered ANN performance with payload filters, native sparse vectors for hybrid search, atomic collection aliases, quantization, horizontal sharding and replication, single-binary operations, Apache-2.0 licence, and an official client.

| Alternative | Reason not selected |
|---|---|
| PgVector (PostgreSQL) | One less service, but filtered HNSW search degrades at tens of millions of chunks, and heavy vector writes compete with transactional workload. Kept as a Phase 2 adapter for small deployments. |
| Milvus | Strong at billion scale, but needs etcd, a message log and object storage. Operational cost is too high for an MVP on one node. |
| Weaviate | Capable hybrid search, but heavier memory profile and a more opinionated schema. No decisive advantage over Qdrant for this workload. |
| Chroma | Simple, but not designed for multi-node production scale, replication, or large filtered workloads. |

#### Default Embedding_Model: bge-m3

| Alternative | Reason not selected |
|---|---|
| bge-large-en-v1.5 | English only, 512-token limit, would force a full re-index for multilingual content. |
| multilingual-e5-large | Multilingual, but 512-token limit and requires `query:`/`passage:` prefixes; no benefit over bge-m3 for long chunks. |
| nomic-embed-text-v1.5 | Long context and light, but weaker multilingual coverage. |

The model is validated on the platform's own evaluation harness (R13) before it is activated. The ability to replace it is built in (R9).

#### Default Reranker_Model: bge-reranker-v2-m3

The user proposed "BGE Reranker Large". `bge-reranker-large` targets English and Chinese, so pairing it with a multilingual embedder weakens the multilingual path. `bge-reranker-v2-m3` is multilingual, has the same family, and is a similar size.

| Alternative | Reason not selected |
|---|---|
| bge-reranker-large | English and Chinese focus; mismatch with the multilingual embedder. |
| jina-reranker-v2-base-multilingual | Good quality, but its licence restricts commercial use without a separate agreement. |
| ms-marco MiniLM cross-encoder | Fast and tiny, but lower quality and English-only. Remains a fallback for latency-constrained deployments. |

#### Default Chunking Strategy: structure-aware recursive chunking

Split on document structure first (headings, sections, pages, sheets, slide boundaries), then paragraphs, then sentences, until a chunk is at most 512 tokens (target) with 15% overlap (about 77 tokens) between adjacent chunks from the same section. The heading path, page number and sheet name are stored as metadata and the heading path is prepended to the text that is embedded. Tables are kept as intact units when they fit. Character offsets into the extracted text are stored for preview highlighting (R1.7). The configured range remains 100 to 8,000 tokens and 0 to 50% overlap (R8.5).

| Alternative | Reason not selected |
|---|---|
| Fixed-size token windows | Cuts through sentences and tables; lower retrieval quality; no structure metadata. |
| Semantic chunking (embedding-based boundary detection) | Extra embedding cost at ingestion for an unproven quality gain; reconsider after evaluation runs show headroom. |
| Page-level chunks | Chunks too large for precise citations and for the reranker input limit. |

### Index Synchronization Evaluation

| Criterion | Scheduled scan only | Event-driven only | Hybrid (selected) |
|---|---|---|---|
| Freshness latency | Up to scan interval plus 5 min | Seconds to 5 min | Event path: within 5 min (p95). Scan path bounds the worst case. |
| Cost | Full directory walk each interval: listing and compare cost grow with file count (slow on FTP and network shares) | Minimal steady cost | Event cost plus a low-frequency reconciliation listing |
| Complexity | Lowest: one mechanism | Needs queue wiring per source, ordering and duplicate handling | Highest, but the extra piece (reconciliation) reuses the scan code |
| Failure recovery | Self-healing: next scan repairs everything | Lost or dropped events are never repaired | Self-healing through reconciliation; duplicate and out-of-order events are resolved by version comparison |
| Works for all sources | Yes | Only sources with notifications | Yes |

**Selected: hybrid.** Event notifications (inotify-style notifications for local folders; SMB, NFS and FTP are scan-only because they do not reliably deliver events) give freshness where available. A reconciliation scan, configurable from 5 minutes to 24 hours (R14.7), repairs missed events. Event handling is idempotent: the Sync_Service reads the file's current state from the source, compares `(modified_at, size, content_hash)` with Postgres, and creates a job only if different, so duplicates and reordering converge to the latest source version (R14.10). A scan that cannot list a source never produces deletions (R14.17).

### Security Architecture

**Authentication.** OIDC authorization-code flow with PKCE against Entra ID; FastAPI is the confidential client. The platform issues its own opaque session token (stored in Valkey with TTL 5 minutes to 24 hours, default 8 hours) in an `HttpOnly` cookie. API clients use OAuth2 bearer tokens validated by the same Auth_Service. Revocation deletes the Valkey entry (R15.7). Local accounts use Argon2id with a per-user salt, 12 to 128 character passwords, optional TOTP, and lockout after 5 failures in 15 minutes for 15 minutes (R15.5). Entra group claims can overflow (about 200 groups) and then require a Microsoft Graph lookup. The Auth_Service implements that lookup. Group-to-Role and group-to-ACL_Group mappings are admin-configured, unmapped claims grant nothing (R15.8). Group membership refresh: on each sign-in, plus a background refresh at most every 15 minutes (R17.7).

**Authorization.** Deny by default. A static permission matrix maps `(Role, action)` to allow. Decisions come from in-memory policy data loaded from Postgres with cache invalidation, to hit the 100 ms p95 (R16.1). Admin and Data_Security are mutually exclusive, enforced by an application check and a database constraint (R16.9).

**Document-level access.** Effective ACL resolution: Document override, then folder, then Data_Source. Enforced at four layers: (1) payload filter in Qdrant, (2) Postgres re-check of document IDs in the Search_Service, (3) context assembly in the RAG_Service, (4) rendering filter in the API_Service for citations, snippets and counts. Cache entries record the ACL groups required by contributing documents and are served only when the user holds all of them (R17.8).

**Data protection.** TLS 1.2 or later on every hop, including internal ones (internal CA in Compose, cert-manager in Kubernetes); services refuse older protocols and log the refusal (R19.3). At-rest encryption with AES-256: encrypted volumes (LUKS or cloud-disk encryption) for Postgres, Qdrant and the object-store volume; encrypted backups (R19.4). Secrets are held by the Secret_Store; a log scrubber and a typed `Secret` wrapper keep secret values out of logs and errors (R19.5, R27.5). Offline profile: model-serving containers sit on a network with no external route; a deny-and-log egress gateway or firewall `LOG` rule records each blocked attempt in the Audit_Log (R19.8; spike S6).

**Audit.** An append-only `audit_log` table, partitioned monthly, with `UPDATE` and `DELETE` revoked from the application role and a hash chain (`prev_hash`, `entry_hash`) for tamper evidence. State changes and their audit rows are written in one Postgres transaction, so a failed audit write rolls the change back (R20.6, R27.6). Search and view events that are not tied to a transaction are written synchronously before the response is returned; if that write fails the request fails. Retention drops whole partitions only after the configured period (R20.10). When query-text recording is disabled, a keyed hash (HMAC-SHA-256) is stored instead (R20.11).

**Privacy.** Data subject deletion and export jobs, retention job at 00:00 UTC, exclusion policies, and sensitive-pattern marking (R21) run as scheduled workers that write to the Audit_Log.

**Input and content safety.** Uploaded and discovered files pass size limits, content-type sniffing (libmagic) and ClamAV. Extractors run in a worker with CPU, memory and time limits and no network access (R31.4). Prompts treat retrieved text as data: the system prompt tells the model to ignore instructions inside context, and citations are validated against the supplied chunks. Prompt injection cannot widen access because authorization happens outside the model.

### Scalability Strategy

Target load: MVP 100 concurrent users, about 10 searches per second peak, 20 concurrent generations, up to 1 million documents. Growth: several hundred users and tens of millions of chunks.

| Component | Scaling approach | Trigger |
|---|---|---|
| Web_UI | Horizontal replicas behind the proxy | CPU or request rate |
| API_Service, Search_Service, RAG_Service | Stateless replicas; the 70% marginal throughput requirement (R23.4) is checked in load tests up to 10 replicas | CPU, p95 latency |
| Ingestion workers | Add workers at any time; leases make this safe (R23.5) | Queue depth |
| Generation | Add vLLM replicas and GPUs; LLM_Manager load-balances by queue length (Phase 2 multi-node, R23.10) | TTFT, queue wait |
| Embedding and reranking | Dedicated TEI replicas; GPU shared with generation on single-GPU hosts | Latency, GPU utilization |
| Qdrant | Vertical first (RAM, NVMe), then shards and replicas (default replication 2, range 1 to 5, R23.11) | RAM use, p95 latency |
| PostgreSQL | Vertical, read replica for audit queries, partitioned audit table | Connections, IO |
| RabbitMQ | 3-node quorum cluster in Kubernetes | Queue depth |
| Valkey | Vertical, then Sentinel or Cluster | Memory |

Back-pressure and limits: per-model concurrency limit (default 4, range 1 to 1,000) with a FIFO queue (default 100) and queue-wait timeout (default 30 s); a busy response returns an estimated retry time (R23.6, R23.7). vLLM models should be configured with a limit of 20 or more because continuous batching handles it; the default 4 suits Ollama. Per-user and per-Role rate limits use a Valkey sliding window (default 60 per minute) and the stricter limit wins (R23.8).

Latency budget for one query on the reference hardware:

| Stage | Budget (p95) |
|---|---|
| Authorize and validate | 30 ms |
| Query embedding (TEI) | 60 ms |
| Dense and sparse retrieval with filters | 250 ms |
| Fusion and ACL re-check | 50 ms |
| Reranking (top 50 pairs) | 600 ms |
| **Search subtotal** | **about 1.0 s, target at most 1.5 s (R11.6)** |
| Context assembly | 30 ms |
| Generation time to first token | at most 1.5 s |
| **First answer text** | **at most 3 s (R1.2, R12.11)** |

Reranking depth is a deliberate trade-off: the default reranks the top 50 of the fused list and is configurable up to the full merged list (up to 200). Deeper reranking improves recall at the cost of latency, and is chosen by the evaluation harness (see C8).

#### Capacity Model

Assumptions: bge-m3 with 1024-dimension float32 vectors; 512-token chunks of about 2.5 KB text; BM25 sparse vector about 0.8 KB per chunk; HNSW graph with `m=16` about 0.25 KB per chunk; int8 scalar quantization held in RAM with full-precision vectors on NVMe; one generation GPU class of 24 GB or better (L40S, A10-class or A100) and an 8B-class AWQ model; replication factor 2 for the 10M and 100M tiers. All figures are planning estimates to be replaced by benchmark results (spike S2).

| Chunks | Raw vectors (fp32) | Hot RAM per copy (int8 vectors + graph + payload indexes + headroom) | Disk per copy (vectors, sparse, text, indexes) | CPU cores (total) | Memory (GB, total) | Storage (GB, total, NVMe plus object store) | GPU count | Node count |
|---|---|---|---|---|---|---|---|---|
| 1 million | 4 GB | about 4 GB | about 12 GB | 16 (single node) | 64 | 500 | 1 (24 GB or more) | 1 |
| 10 million | 41 GB | about 40 GB | about 120 GB | 64 | 256 (Qdrant 2 x 64 GB for HA, plus app and Postgres) | 2,000 | 2 (1 generation, 1 embedding and reranking) | 4 (2 Qdrant, 1 app and data, 1 GPU) |
| 100 million | 410 GB | about 400 GB | about 1.2 TB | 320 | 1,500 (Qdrant 8 nodes x 128 GB = 1 TB, plus app, Postgres and RabbitMQ) | 12,000 | 8 (4 generation, 4 embedding and reranking and ingestion burst) | 17 (8 Qdrant as 4 shards x 2 replicas, 3 app, 3 RabbitMQ and Postgres, 3 GPU) |

Re-index and first-load cost (embedding only, bge-m3 at an assumed 25,000 tokens per second per GPU): 1M chunks ≈ 0.5B tokens ≈ 6 GPU-hours; 10M ≈ 5B tokens ≈ 2.4 GPU-days; 100M ≈ 51B tokens ≈ 24 GPU-days (about 6 days on 4 GPUs). Embedding model changes must therefore be scheduled, and the pending Index_Version builds in the background at low priority.

On the reference 16 vCPU / 64 GB node, Qdrant can keep full-precision vectors in RAM up to about 3 to 5 million chunks. Beyond that, enable int8 quantization with vectors on NVMe (about 4x less RAM), accept a small recall loss that the evaluation harness measures, or move Qdrant to its own node (the 10M tier).

### Knowledge Graph Evaluation (Phase 2)

Requirement 28.8 asks for benefits, costs and trade-offs, and measurable adoption criteria.

**Benefits.** Multi-hop questions ("which contracts involve suppliers that also appear in incident reports?"), entity-centric navigation, consistent resolution of aliases, and improved recall for relationship questions that no single chunk answers.

**Costs.**
- Extraction needs an LLM call per chunk (or per batch), which is a large added GPU load: for 10M chunks at about 600 input tokens each is about 6B tokens, comparable to or larger than the embedding build.
- A graph store (for example Neo4j, Memgraph or Apache AGE on PostgreSQL) to run, secure and back up.
- Extraction errors and entity-resolution mistakes produce wrong edges that look authoritative.
- Access control must be replicated on graph nodes and edges (R28.5), and updates and deletes must propagate (R28.6, R28.7).
- Added query latency (traversal under a 2 s timeout).

**Trade-offs.** Graph-based retrieval helps a minority of question types and adds cost to every document. The alternative of agentic multi-step retrieval over the existing index addresses many multi-hop questions without a graph.

**Measurable adoption criteria.** Adopt the Knowledge_Graph only if, on the platform's labeled evaluation set (R13) containing at least 100 multi-hop questions: recall at 10 improves by at least 10 points absolute over hybrid search plus agentic search, answer groundedness does not drop, p95 search latency stays within 1.5 s plus 300 ms, extraction cost per 1,000 chunks fits the GPU budget, and measured entity-extraction precision is at least 0.85 on a 500-sample audit.

### Recommendations for Phase 2 and Future Capabilities

**Agentic search (R29).** Implement a bounded plan-and-execute loop in the Agent_Service as an explicit state machine (plan, execute step, observe, finish) rather than a free-form autonomous agent. Tools are limited to `search`, `read_document` and `answer`, all invoked as the requesting user, so ACLs are enforced by the same services. Hard limits on steps (default 20) and duration (default 300 s), persisted task state in Postgres, cancellation checked between steps, and every step traced and audited. Reports include only statements with citations. Adopt a framework (for example LangGraph) only if it removes code; the state machine is small. Start with multi-source search and document comparison, then reports.

**Multi-model routing (R6).** Start with rules on cheap features (length, presence of comparison or summarization verbs, attached filters) and a small classifier (embedding-prototype or a small LLM with a 500 ms timeout). Keep admin-editable ordered rules with a mandatory default rule. Log every routing decision in the trace. Validate routing with the benchmark harness (R5) before enabling "Auto" broadly.

**Caching (R24).** Three layers: query-embedding cache (safe, keyed by model and normalized text), retrieval-result cache (keyed by normalized query, Index_Version and access scope), and answer cache (additionally keyed by Generation_Model). Access scope is a hash of the sorted ACL group set. Invalidate by document and ACL version counters stored with the entry, checked at read time (so invalidation is correct even if the explicit purge is late), plus explicit purge within 5 s. A cache outage falls back to a miss.

**Cost optimization (R30).**
- *GPU utilization*: co-locate embedding and reranking on the generation GPU while load is low using vLLM `gpu-memory-utilization` and TEI memory limits; separate them when TTFT degrades. Batch embedding requests (max batch 1 to 256, max wait default 50 ms).
- *Quantization*: AWQ or FP8 for vLLM, GGUF Q4_K_M or Q5_K_M for Ollama; store the quantization identifier on the model registration. Validate each quantized model on the evaluation harness before use, since quality loss varies by model.
- *Inference optimization*: continuous batching, prefix caching (system prompt and shared context), chunked prefill, speculative decoding with a small draft model for long answers, a smaller model for query rewriting and routing, FP8 KV cache, and bounded context (context budget is already capped).
- *On-demand loading*: Ollama for rarely used models; vLLM models stay resident.
- *Vector memory*: int8 scalar quantization, on-disk original vectors, optional binary quantization with rescoring at the 100M tier.

**Future enhancements (R31).** OCR through an `Extractor` adapter (for example Tesseract or a layout model) in Phase 2; voice input through a speech-to-text provider behind the same `ModelProvider` interface; multilingual query and answer handling using the language tag stored per chunk; fine-tuned models registered as ordinary Generation_Models; automatic document summaries and AI-generated knowledge articles as asynchronous jobs that write derived documents flagged "AI-generated". Each extension point is a typed Python protocol with an input and output schema, registered in an entry-point registry.

---

## Components and Interfaces

### Component Responsibilities

| Component | Responsibility | Key interface |
|---|---|---|
| Web_UI | Search, chat, results, citations, history, admin pages | Generated OpenAPI TypeScript client |
| API_Service | AuthN/AuthZ enforcement, validation, routing, error format, audit hook, trace header | HTTP `/api/v1` |
| Auth_Service | OIDC, local login, lockout, MFA, sessions, claim mapping | `authenticate()`, `issue_session()`, `revoke()` |
| Authorization_Service | Role matrix, effective ACL resolution | `decide(account, action) -> Decision`, `user_groups(account)` |
| LLM_Manager | Registry, config, health, failover, metrics, provider adapters | `generate()`, `stream()`, `embed()`, `rerank()` |
| Search_Service | Query validation, hybrid retrieval, fusion, rerank, ACL | `search(SearchRequest) -> SearchResponse` |
| RAG_Service | Rewrite, context assembly, generation, citations, confidence | `answer(AnswerRequest) -> stream` |
| Ingestion_Pipeline | Scan, extract, chunk, embed, index | `process(job)` |
| Sync_Service | Scans, events, reconciliation, consistency check | `scan(source)`, `on_event()` |
| Connector (port) | `list()`, `read()`, `stat()`, `subscribe()` (optional), `test_connection()`, `validate_access()`, `read_acl()` (Phase 2) | Per source type |
| VectorStoreAdapter (port) | `upsert`, `delete`, `query_by_vector`, `query_by_filter`, `stats` | R10.2 |
| Extractor (port) | `extract(bytes, content_type) -> text + locations or error` | R31.1 |
| SecretStore (port) | `get`, `put`, `rotate` | R19 |

### Core Interfaces (Python protocols, abridged)

```python
class ModelProvider(Protocol):
    async def generate(self, req: GenerateRequest) -> GenerateResponse: ...
    def stream(self, req: GenerateRequest) -> AsyncIterator[TokenEvent]: ...
    async def embed(self, req: EmbedRequest) -> EmbedResponse: ...
    async def rerank(self, req: RerankRequest) -> RerankResponse: ...
    async def health(self) -> HealthResult: ...

class VectorStoreAdapter(Protocol):
    async def upsert(self, collection: str, chunks: Sequence[ChunkRecord]) -> None: ...      # all-or-nothing per request
    async def delete(self, collection: str, flt: Filter) -> int: ...
    async def query_by_vector(self, collection: str, vec: DenseVec, k: int, flt: Filter) -> list[Scored]: ...
    async def query_sparse(self, collection: str, vec: SparseVec, k: int, flt: Filter) -> list[Scored]: ...
    async def query_by_filter(self, collection: str, flt: Filter, limit: int) -> list[ChunkRecord]: ...
    async def stats(self, collection: str) -> CollectionStats: ...                            # chunk_count, dimension

class Connector(Protocol):
    def list(self, prefix: str | None) -> Iterator[SourceObject]: ...
    def read(self, object_id: str) -> BinaryIO: ...
    def stat(self, object_id: str) -> SourceObject: ...
    def test_connection(self) -> ConnectionResult: ...      # 30 s timeout
    def validate_access(self) -> AccessResult: ...          # list pass/fail, read pass/fail
    def subscribe(self) -> EventSource | None: ...
```

Pure functions that carry most of the testable logic (see Correctness Properties): `validate_query`, `parse_phrases`, `apply_path_filters`, `rrf_merge`, `dedupe_chunks`, `assemble_context`, `validate_citations`, `confidence_score`, `chunk_document`, `plan_sync`, `retry_delay`, `decide_authorization`, `effective_acl`, `can_view`, `cache_key`, `normalize_query`, `validate_model_config`, `validate_setting`, `index_version_transition`, `rate_limit_decision`.

### API Design

Base path `/api/v1`. JSON over HTTPS, streaming through Server-Sent Events. The OpenAPI document is generated at `/api/v1/openapi.json` (R26.1). Every endpoint authenticates the same way (R26.2). Every response carries `X-Trace-Id`.

**Uniform error body (R26.5):**

```json
{ "error": { "code": "VALIDATION_ERROR", "message": "Query must be 1 to 2000 characters", "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736", "details": [{"field": "query", "reason": "too_long"}] } }
```

Error codes: `VALIDATION_ERROR` 400, `UNAUTHENTICATED` 401, `FORBIDDEN` 403, `NOT_FOUND` 404, `CONFLICT` 409, `RATE_LIMITED` 429 (with `retry_after_seconds`), `BUSY` 429 (with `retry_after_seconds`), `NO_MODEL_AVAILABLE` 503, `DEPENDENCY_UNAVAILABLE` 503, `TIMEOUT` 504, `INTERNAL` 500. A mid-stream failure sends a final SSE event `event: error` with the same body (R26.6). Successful streams end with `event: done`.

| Operation | Method and path | Input | Output | Error conditions |
|---|---|---|---|---|
| Sign in (OIDC) | `GET /auth/login`, `GET /auth/callback` | OIDC code, state | session cookie | `UNAUTHENTICATED`, `DEPENDENCY_UNAVAILABLE` (IdP down) |
| Local sign in | `POST /auth/local` | username, password, otp? | session | `UNAUTHENTICATED`, `FORBIDDEN` (locked, with lock expiry) |
| Sign out | `POST /auth/logout` | none | 204 | `UNAUTHENTICATED` |
| Current user | `GET /me` | none | roles, groups, permissions | `UNAUTHENTICATED` |
| Search | `POST /search` | query (1 to 1000), filters, page | chunks (top 10), documents (up to 20), `reranked`, `graph_omitted` | `VALIDATION_ERROR` (empty, too long, unmatched quote), `FORBIDDEN`, `DEPENDENCY_UNAVAILABLE`, `TIMEOUT` |
| Chat message | `POST /conversations/{id}/messages` (SSE) | text (1 to 2000), model (id or `auto`), filters | token events, final: citations, confidence, model, `incomplete` | `VALIDATION_ERROR`, `NO_MODEL_AVAILABLE`, `BUSY`, `RATE_LIMITED`, `TIMEOUT` |
| Conversations | `GET/POST /conversations`, `GET/DELETE /conversations/{id}` | ids | conversation with turns | `NOT_FOUND`, `FORBIDDEN` |
| Feedback | `POST /messages/{id}/feedback` | rating, comment (up to 2000) | 201 | `VALIDATION_ERROR`, `NOT_FOUND` |
| Export | `POST /exports` | message id, format csv or pdf | file stream | `VALIDATION_ERROR`, `FORBIDDEN` |
| Document preview | `GET /documents/{id}/preview?chunk=` | ids | extracted text with highlight range or link | `NOT_FOUND`, `FORBIDDEN` (ACL) |
| Saved searches | `GET/POST/PUT/DELETE /saved-searches` | name, query, filters | saved search | Power_User only: `FORBIDDEN` |
| Search diagnostics | `GET /search/diagnostics/{trace_id}` | trace id | stage timings, scores | Power_User only |
| Models list | `GET /models` | none | enabled, healthy, permitted models | `UNAUTHENTICATED` |
| Model admin | `POST/PUT/DELETE /admin/models`, `POST /admin/models/{id}/enable` or `/disable` | endpoint, id, type, params | model | `VALIDATION_ERROR` (check name and reason), `CONFLICT` (duplicate), `FORBIDDEN` |
| Data sources | `GET/POST/PUT/DELETE /admin/sources`, `POST /admin/sources/{id}/test`, `/validate`, `/sync`, `/consistency-check` | settings | source and status | `VALIDATION_ERROR`, `CONFLICT` (scan running), `DEPENDENCY_UNAVAILABLE`, `TIMEOUT` |
| Ingestion jobs | `GET /admin/jobs`, `POST /admin/jobs/{id}/retry` | filters | jobs | `NOT_FOUND`, `CONFLICT` |
| Index versions | `GET/POST /admin/index-versions`, `POST /{id}/activate`, `POST /{id}/rollback` | embedding model id | version with coverage | `CONFLICT` (coverage below 100%, build failed), `VALIDATION_ERROR` |
| Evaluation | `POST /admin/evaluations`, `GET /admin/evaluations/{id}` | query set id, config ids | metrics | `VALIDATION_ERROR` (empty, over 10,000, unlabeled) |
| Users and Roles | `GET/PUT /admin/users/{id}/roles`, ACL group APIs | roles, groups | account | `CONFLICT` (Admin and Data_Security) |
| ACL policies | `GET/PUT /security/acl` | scope, groups | policy | `FORBIDDEN`, `VALIDATION_ERROR` |
| Settings | `GET/PUT /admin/settings/{section}` | values | values | `VALIDATION_ERROR` (all fields listed), `FORBIDDEN` |
| Audit log | `GET /security/audit` , `POST /security/audit/export` | filters, page (up to 100) | entries, file | `FORBIDDEN`, `VALIDATION_ERROR` (over 1,000,000) |
| Data subject | `POST /security/dsr/deletion`, `POST /security/dsr/access` | user id | request id | `NOT_FOUND` (user), `FORBIDDEN` |
| Retention and patterns | `PUT /security/retention`, `GET/PUT /security/exclusions`, `/security/sensitive-patterns` | values | values | `VALIDATION_ERROR` |
| Health | `GET /health`, `GET /ready` | none | status | `/ready` returns 503 when a dependency is down |
| Metrics | `GET /metrics` (internal network only) | none | Prometheus text | none |

Versioning: breaking changes ship under `/api/v2` and `/api/v1` stays unchanged for at least one full release (R26.7). Phase 2 endpoints: `/agent/tasks`, `/admin/benchmarks`, `/admin/routing-rules`, `/admin/cache`.

---

## Data Models

### Relational Database Design (PostgreSQL)

```mermaid
erDiagram
  ACCOUNT ||--o{ ACCOUNT_ROLE : has
  ACCOUNT ||--o{ GROUP_MEMBERSHIP : member_of
  ACL_GROUP ||--o{ GROUP_MEMBERSHIP : contains
  ACCOUNT ||--o{ CONVERSATION : owns
  CONVERSATION ||--o{ MESSAGE : contains
  MESSAGE ||--o{ CITATION : cites
  MESSAGE ||--o{ FEEDBACK : receives
  DATA_SOURCE ||--o{ DOCUMENT : holds
  DATA_SOURCE ||--o{ ACL_ASSIGNMENT : scoped_by
  DOCUMENT ||--o{ DOCUMENT_VERSION : versions
  DOCUMENT ||--o{ ACL_ASSIGNMENT : scoped_by
  DOCUMENT ||--o{ INGESTION_JOB : processed_by
  DOCUMENT ||--o{ CHUNK_REF : indexed_as
  ACL_GROUP ||--o{ ACL_ASSIGNMENT : granted
  INDEX_VERSION ||--o{ CHUNK_REF : tags
  MODEL ||--o{ MODEL_HEALTH : checked
  MODEL ||--o{ MESSAGE : produced_by
  INDEX_VERSION }o--|| MODEL : uses_embedding
  EVAL_RUN }o--|| INDEX_VERSION : evaluates
  SAVED_SEARCH }o--|| ACCOUNT : owned_by
```

| Table | Key attributes |
|---|---|
| `account` | id, type (`oidc` or `local`), external_id, username (unique), display_name, email, password_hash (Argon2id, local only), mfa_secret_ref, failed_attempts, locked_until, status, created_at |
| `role_assignment` | account_id, role (`user`, `power_user`, `admin`, `data_security`); constraint: no account holds both `admin` and `data_security` (trigger enforced) |
| `acl_group` | id, name (unique), source (`platform` or `idp_claim`), idp_claim_value |
| `group_membership` | account_id, group_id, source, refreshed_at |
| `claim_mapping` | claim_value, role?, group_id? |
| `data_source` | id, name, type, config (non-secret JSON), secret_ref, scan_schedule, reconcile_interval, include_patterns[<=100], exclude_patterns[<=100], extension_allowlist[<=100], tags[<=50], chunk_target_tokens (100 to 8000), chunk_overlap_pct (0 to 50), max_file_mb (1 to 500), status, last_success_scan_at, event_enabled |
| `document` | id, data_source_id, path (<=1024), file_name (<=1024), owner, source_modified_at, size, content_hash, version, tags[<=50, each <=64], status (`indexed`, `pending`, `failed`, `quarantined`, `skipped`, `excluded`), extracted_text_key, deleted_at |
| `acl_assignment` | id, scope_type (`source`, `folder`, `document`), scope_ref, group_id; effective ACL is resolved document over folder over source and cached in `document_acl` (document_id, group_ids[<=100], acl_version) |
| `ingestion_job` | id, document_id, data_source_id, kind (`ingest`, `delete`, `reindex`, `acl_update`), index_version_id, state (`queued`, `running`, `succeeded`, `failed`), attempt, lease_expires_at, heartbeat_at, error_reason, created_at, updated_at |
| `index_version` | id, embedding_model_id, chunk_config_hash, collection_name, dimension, state (`pending`, `ready`, `active`, `retired`, `failed`), coverage_pct, activated_at, retain_until |
| `chunk_ref` | chunk_id (deterministic), document_id, document_version, index_version_id, ordinal (for consistency checks and counts; text lives in Qdrant) |
| `model` | id, provider, endpoint, identifier (<=128), type (`generation`, `embedding`, `rerank`), enabled, health_state, config (context_window, max_output_tokens, temperature, system_prompt_template, allowed_query_types), fallback_model_id, quantization, concurrency_limit, queue_max, queue_timeout_s, config_version |
| `model_health` | model_id, checked_at, result; plus rolled-up metrics |
| `conversation` | id, account_id, title, selected_model_id, created_at |
| `message` | id, conversation_id, role, content, model_id, confidence, incomplete, trace_id, created_at (partial answers on failure are not stored, R12.13) |
| `citation` | message_id, document_id, chunk_id, quote_range, supported (bool) |
| `feedback` | id, message_id, rating, comment (<=2000), created_at |
| `saved_search` | id, account_id, name, query, filters |
| `eval_query_set`, `eval_query`, `eval_run`, `eval_result` | labeled queries with relevant document IDs, run configs (embedding, reranker, chunking IDs), metrics, start and end timestamps |
| `setting` | key, value, updated_at, updated_by (secret values stored by reference only) |
| `exclusion_policy`, `sensitive_pattern` | path pattern; regex and designated group (up to 1,000 and 100 per tenant) |
| `dsr_request` | id, type, subject_user_id, status, submitted_at, completed_at |
| `audit_log` | id, ts_utc (ms), user_id, action, target, outcome, client_ip, details (no secrets), prev_hash, entry_hash; partitioned by month |
| `routing_rule`, `benchmark_run`, `kg_*`, `agent_task` | Phase 2 tables |

Indexes: `document (data_source_id, path)` unique; `document (content_hash)`; `ingestion_job (state, lease_expires_at)`; `audit_log (ts_utc)`, `(user_id, ts_utc)`, `(action, ts_utc)`; `message (conversation_id, created_at)`.

### Vector Store Model (Qdrant)

One collection per Index_Version, `chunks_v{n}`, alias `chunks_active`.

| Field | Type | Indexed | Purpose |
|---|---|---|---|
| point id | UUID v5 (document_id, version, ordinal, index_version) | n/a | Idempotent upsert |
| vector `dense` | float32[1024], cosine, int8 scalar quantization | HNSW | Semantic search |
| vector `sparse` | sparse, IDF modifier | inverted | BM25-style keyword search |
| `text` | string | full-text index with phrase support | Exact phrase, citation text |
| `document_id` | keyword | yes | Delete and replace by document |
| `document_version` | integer | yes | Replace logic |
| `visible` | bool | yes | Staged writes (false while building) |
| `acl_groups` | keyword[] | yes | Access filter, never empty |
| `data_source_id`, `file_type`, `owner` | keyword | yes | Filters |
| `modified_at` | datetime | yes | Date range filter |
| `tags` | keyword[] | yes | Filters |
| `page`, `heading_path`, `sheet` | int, string, string | no | Citation and display |
| `char_start`, `char_end` | int | no | Preview highlight |
| `index_version`, `restricted` | string, bool | no, yes | Version tag, sensitive-pattern restriction |
| `language` | string | no | Future multilingual handling |

Every query includes `visible = true`, `acl_groups` any-of the user's groups, and the user filters, combined with AND.

### Other Stores

- **Object store (filesystem volume)**: `sources-cache/` (not used for source data), `extracted/{document_id}/{version}.json` (text with location map), `exports/`, `quarantine/`, `backups/`, `bundles/`.
- **Valkey**: `session:{token}`, `ratelimit:{scope}:{id}`, `cache:*` (Phase 2), `lock:scan:{source_id}` (prevents concurrent scans, R14.13).
- **RabbitMQ**: queues `ingest`, `delete`, `reindex`, `acl_update`, `events.fs`; quorum queues with dead-letter queue `dlq.ingest`.

---

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

These properties apply to the platform's pure and in-memory logic (validation, filtering, fusion, context assembly, citation checking, state machines, authorization, cache keys). It does not apply to infrastructure wiring, UI layout, latency targets or external-service behavior; those use the example, integration and load tests in the Testing Strategy. After the prework reflection, redundant criteria were merged (query validation, config validation, staged replace, ACL visibility, default deny, redaction, admission control).

### Property 1: Query validation

For any string, the query validator accepts it if and only if, after trimming, its length is within bounds (1 to 2,000 characters for chat, 1 to 1,000 for search) and, for search, every double quote is matched. Rejected queries return the specific failed rule and leave caller state unchanged.

**Validates: Requirements 1.1, 1.11, 11.8**

### Property 2: Phrase and filter extraction

For any query containing quoted phrases, parsing yields exactly the quoted substrings as phrases, and re-assembling the phrases and remaining terms reproduces the original query terms.

**Validates: Requirements 1.1, 11.2**

### Property 3: Conversation context window

For any conversation of n prior turns, the context supplied for a follow-up is exactly the most recent min(n, 10) turns in original order.

**Validates: Requirements 1.3**

### Property 4: Result panel bounds

For any set of retrieved documents, the result panel lists at most 20 documents, each snippet is at most 300 characters, and every listed item has title, location and modification date.

**Validates: Requirements 1.5**

### Property 5: Export and conversation round trip

For any conversation or result set, saving then loading yields an equal conversation, and parsing the exported CSV yields the original rows, including fields with commas, quotes and newlines. After deletion the conversation is absent from the history.

**Validates: Requirements 1.8, 1.9**

### Property 6: Model list visibility

For any set of models with enabled, health and role-permission attributes and any Role, the model list contains exactly the models that are enabled, healthy and permitted, and the Web_UI disables query submission if and only if the list is empty.

**Validates: Requirements 2.1, 2.7**

### Property 7: Selected model is used

For any conversation and sequence of model selections and queries, each query is answered by the most recently selected available model.

**Validates: Requirements 2.2**

### Property 8: Model configuration validation is atomic

For any model registration or configuration change, it is accepted if and only if every field is within its range (identifier 1 to 128 characters, context window 1 to 2,000,000, maximum output between 1 and the context window, temperature 0.0 to 2.0, system prompt at most 10,000 characters) and there is no duplicate identifier for the provider. A rejected change stores nothing, keeps the previous configuration, and names the invalid field. The same atomic rule holds for any settings save and any Data_Source submission (missing field, invalid schedule or pattern).

**Validates: Requirements 3.3, 3.8, 3.9, 7.11, 27.2, 27.3**

### Property 9: Configuration snapshot at request start

For any interleaving of requests and configuration saves, every request uses the configuration version that was current when it started, and requests started more than 5 seconds after a save use the new version.

**Validates: Requirements 3.5**

### Property 10: Provider interface conformance

For any Model_Provider adapter and any valid request, the response has the same structure and request parameters are the same, so no component outside the LLM_Manager needs provider-specific input.

**Validates: Requirements 3.1, 3.6**

### Property 11: Health state machine

For any sequence of health check results, a model becomes unhealthy exactly after three consecutive failures, becomes healthy again exactly after two consecutive passes while unhealthy, and is excluded from routing if and only if it is unhealthy.

**Validates: Requirements 4.3, 4.4**

### Property 12: Failover selection

For any selected model, fallback and health states, routing returns the selected model if healthy, else the fallback if healthy, else a no-model-available result; whenever the fallback is used, the notice names both models.

**Validates: Requirements 4.5, 4.6**

### Property 13: Error rate calculation

For any list of request outcomes in the last 5 minutes, the reported error rate equals failed divided by total times 100, and is 0 when there are no requests.

**Validates: Requirements 4.8**

### Property 14: Routing resolution (Phase 2)

For any ordered rule list, query type and model availability, the router returns the model of the first enabled matching rule; if none matches, classification fails, or the model is unavailable, it returns the default rule's model; with routing disabled it always returns the default rule's model; the query type is always one of the five defined types.

**Validates: Requirements 6.1, 6.2, 6.5, 6.6, 6.7, 6.8**

### Property 15: Benchmark input limits and averages (Phase 2)

For any benchmark request, it is accepted if and only if the query set has 1 to 1,000 queries and the model list 1 to 10 models; for any result matrix, averages exclude failed pairs and the failed count equals the number of failed pairs.

**Validates: Requirements 5.2, 5.3, 5.5, 5.7**

### Property 16: Credential masking

For any credential string, the displayed value is a fixed 8-character mask that does not contain the credential and does not vary with its length.

**Validates: Requirements 7.6**

### Property 17: Schedule validation

For any scan schedule, it is accepted if and only if it is a valid cron expression or an interval from 1 minute to 30 days.

**Validates: Requirements 7.7**

### Property 18: Path filtering precedence

For any path, include patterns and exclude patterns, the path is ingested if and only if it matches an include pattern (or there are no include patterns), does not match any exclude pattern, and its extension is in the allow-list.

**Validates: Requirements 7.8, 8.1**

### Property 19: Document metadata limits

For any document metadata, it is accepted if and only if file name and path are at most 1,024 characters, each tag is at most 64 characters, and there are at most 50 tags; configured source tags are all present on every document from that source.

**Validates: Requirements 8.2, 8.11**

### Property 20: Chunker invariants

For any extracted text with locations and any valid configuration (target 100 to 8,000 tokens, overlap 0 to 50%), every chunk has at most the target tokens, the concatenation of chunks with overlaps removed reproduces the text, adjacent chunks overlap by at most the configured fraction, each chunk carries the page, heading path or sheet of its source location, and configurations outside the ranges are rejected with the previous values kept.

**Validates: Requirements 8.4, 8.5**

### Property 21: Chunk tagging

For any ingested document and any index version, every stored chunk carries exactly one Index_Version, the parent document ID, and the parent document's access-control metadata.

**Validates: Requirements 8.6, 9.1**

### Property 22: Ingestion idempotence

For any document version, ingesting it any number of times leaves the index with the same chunk count, content and metadata as ingesting it once.

**Validates: Requirements 8.10**

### Property 23: Replacement atomicity under failure

For any document with an existing indexed version and any failure injected at any pipeline step (extract, chunk, embed, upsert, activate, delete-old), the index afterwards contains either all chunks of the previous version or all chunks of the new version, never a mix, and no staged chunks remain visible. Failed upserts and deletes leave previously stored chunks unchanged. Whenever replacement completes, zero chunks of the previous version remain.

**Validates: Requirements 8.3, 10.8, 14.4, 14.5, 31.4**

### Property 24: Retry schedule

For any transient failure sequence, the job is retried after 5, 25 and 125 seconds, is marked failed with the error reason after the third retry fails, and succeeds as soon as any attempt succeeds.

**Validates: Requirements 8.8**

### Property 25: Size limit

For any file size and configured maximum (1 MB to 500 MB), the file is skipped with the reason "size limit exceeded" if and only if its size exceeds the maximum.

**Validates: Requirements 8.9**

### Property 26: Extractor dispatch

For any document and registered extractors, the document goes to the extractor that supports its content type; if none supports it, the document is marked skipped with a reason naming the content type and processing continues.

**Validates: Requirements 31.1, 31.3**

### Property 27: Index version state machine

For any sequence of operations (create, progress, ready, activate, rollback, fail, expire), an Index_Version becomes ready only at 100% coverage; activation of a version below 100% is rejected with the active version unchanged; at most one version is active at any time; a failed build never changes the active version; and activating then rolling back within retention restores the previous active version. Progress is a whole number from 0 to 100.

**Validates: Requirements 9.4, 9.5, 9.7, 9.8, 9.9, 9.10**

### Property 28: Query version isolation

For any query, results come only from vectors of the Index_Version that was active when the query started, and the query embedding is produced by that version's Embedding_Model.

**Validates: Requirements 9.2**

### Property 29: Evaluation does not alter active configuration

For any evaluation run, the active Index_Version, reranker and chunking configuration are identical before and after the run.

**Validates: Requirements 13.3**

### Property 30: Vector store adapter conformance

For any vector store adapter, upserting chunks then reading them returns the same embedding, metadata, document reference and ACL; an upsert with a wrong dimension is rejected with no chunk stored; and a vector query with top-k from 1 to 100 returns at most k chunks ordered by non-increasing similarity, or an empty list when nothing matches.

**Validates: Requirements 10.2, 10.3, 10.9, 10.10**

### Property 31: Fusion and deduplication

For any dense and sparse candidate lists, the merged list contains no duplicate chunk, contains every chunk from either list that survives truncation to its limit, and its order is determined by reciprocal rank fusion scores.

**Validates: Requirements 11.1**

### Property 32: Exact phrase constraint

For any chunk set and quoted phrase, every returned chunk contains the phrase, compared case-insensitively.

**Validates: Requirements 11.2**

### Property 33: Filters are conjunctive and pre-ranking

For any chunk set and any combination of filters (Data_Source, file type, inclusive date range, owner, tags), every returned chunk satisfies all applied filters, and every chunk that satisfies all filters and the other conditions is eligible for retrieval.

**Validates: Requirements 11.3, 11.4**

### Property 34: Rerank ordering and fallback

For any merged list and reranker scores, the output is the top 10 by non-increasing score; if the reranker fails or times out, the output is the first 10 of the merged list in merged order with the "reranking not applied" flag set.

**Validates: Requirements 11.5, 11.9**

### Property 35: Context assembly

For any ranked chunk list, context window, reserved tokens (system prompt, history and 2,000 output tokens), the assembled context is the longest prefix, in non-increasing score order, that fits the budget; contains no chunk whose similarity to a higher-ranked chunk is 0.95 or more; and, when multiple documents have chunks above the threshold, contains at least one chunk from each of up to 10 such documents.

**Validates: Requirements 12.2, 12.7, 12.10**

### Property 36: Citation validation

For any answer text with citation markers and any supplied context, every retained citation references a chunk in the supplied context, citations to other chunks are removed, and any factual statement left without a valid citation is flagged unsupported.

**Validates: Requirements 12.4, 12.5**

### Property 37: Not-found short circuit

For any retrieval result in which every re-ranking score is below the relevance threshold, the response is the not-found message with zero citations and the Generation_Model is not called.

**Validates: Requirements 12.6**

### Property 38: Confidence score

For any retrieval scores and supported-statement counts, the Confidence_Score is an integer from 0 to 100, is 0 when the answer has no citations, and does not decrease when the supported proportion increases with retrieval scores held fixed.

**Validates: Requirements 12.8**

### Property 39: Feedback round trip

For any feedback (rating and comment of at most 2,000 characters), storing then loading returns the same feedback linked to the same query, answer and model; longer comments are rejected.

**Validates: Requirements 12.12**

### Property 40: Evaluation metrics

For any ranked result lists and labels, recall at 10 and mean reciprocal rank are within 0.0 and 1.0 and match their definitions; reported values have 3 decimal places; empty, oversized (above 10,000) or unlabeled query sets are rejected before execution.

**Validates: Requirements 13.1, 13.2**

### Property 41: Sync planning

For any Data_Source listing and Postgres document state, the plan creates exactly one job for each new or modified document (differing in modification time, size or content hash), one delete for each document absent from a successful listing, and nothing for unchanged documents.

**Validates: Requirements 14.1, 14.2, 14.3**

### Property 42: Event convergence

For any sequence of duplicate and out-of-order events for one document, the final index state equals the state produced by processing only the latest source version once, with no duplicate chunks.

**Validates: Requirements 14.10**

### Property 43: Unreachable source never deletes

For any index state, a scan that fails to list the source leaves the index and last successful scan time unchanged and records a failed scan; no unlisted document is treated as deleted.

**Validates: Requirements 7.10, 14.17**

### Property 44: Single scan per source and read-only consistency check

For any two overlapping manual sync requests for one source, exactly one scan runs and the second is rejected with an in-progress indication; a consistency check returns the two difference sets and leaves the index unchanged.

**Validates: Requirements 14.13, 14.16**

### Property 45: Local password policy and lockout

For any password string, it is accepted if and only if its length is 12 to 128 characters. For any sequence of sign-in attempts, an account is locked for 15 minutes after exactly 5 consecutive failures within 15 minutes, further attempts are rejected while locked, and the event is audited.

**Validates: Requirements 15.2, 15.5**

### Property 46: Session validity

For any session token, requests are accepted if and only if the token has not expired or been revoked; lifetimes outside 5 minutes to 24 hours are rejected as configuration.

**Validates: Requirements 15.4, 15.7**

### Property 47: Claim mapping

For any set of identity provider group claims and mapping table, the account receives exactly the Roles and ACL_Groups of mapped claims and nothing for unmapped claims.

**Validates: Requirements 15.8**

### Property 48: Role permission matrix and default deny

For any account, Roles and action, the decision is allow if and only if some assigned Role explicitly grants the action; an account with no Roles or unresolvable Roles is denied everything; every denial produces a forbidden response, performs no part of the action, and writes an audit entry with account, action and time. Role assignments giving one account both Admin and Data_Security are rejected with Roles unchanged.

**Validates: Requirements 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.8, 16.9, 20.9, 27.7, 27.8**

### Property 49: Effective ACL precedence

For any Data_Source, folder and document assignments, the effective ACL of a document is its own assignment if present, else its folder's, else its Data_Source's, and contains at most 100 groups; an effective ACL with zero groups makes the document invisible to every user including Admins.

**Validates: Requirements 17.1, 17.6**

### Property 50: Authorized visibility everywhere

For any user group set and any corpus, every chunk retrieved, every chunk placed in generation context, and every citation, snippet and result count shown to the user derives only from documents whose ACL shares a group with the user; if the user's groups cannot be resolved, the result is empty with an authorization error.

**Validates: Requirements 17.2, 17.3, 17.4, 17.10**

### Property 51: Cache key and access scope

For any two queries that differ only in leading or trailing whitespace, whitespace runs or letter case, the normalized key is equal, and normalization is idempotent. For any cache entry and request, the entry is returned only if every key component (normalized query, model, Index_Version, access scope) is equal and the user holds every ACL group required by contributing documents; a cache failure behaves as a miss; an entry older than its time-to-live is never returned.

**Validates: Requirements 17.8, 24.1, 24.4, 24.5, 24.6**

### Property 52: Cache invalidation (Phase 2)

For any cached entry referencing a document whose version or ACL has since changed, the entry is not served.

**Validates: Requirements 24.2, 24.3**

### Property 53: Source ACL mapping (Phase 2)

For any set of native principals and a mapping, the document ACL contains exactly the mapped principals; unmapped principals are recorded in the audit record; a document with no mapped principals is denied to everyone except listed exceptions.

**Validates: Requirements 18.1, 18.3, 18.4**

### Property 54: Secret redaction

For any log line, audit entry or error message built from values that include secrets, the output contains no secret value; setting-change audit entries for secrets record only that the secret changed.

**Validates: Requirements 19.5, 22.6, 27.5**

### Property 55: Audit entry shape and truncation

For any audited event, the entry has a UTC millisecond timestamp, user identifier, action, target, outcome and client address; unrecognized identifiers are stored truncated to 256 characters; when query text recording is disabled, the entry stores a keyed hash and never the text.

**Validates: Requirements 20.1, 20.2, 20.3, 20.11**

### Property 56: Audit immutability and audit-or-fail

For any audit log, modifying or deleting any entry breaks hash-chain verification and is rejected by the API with a denial entry; for any audited action and injected audit write failure, the action fails and system state is unchanged (settings roll back); setting changes record admin, timestamp, name, previous value and new value.

**Validates: Requirements 20.4, 20.5, 20.6, 27.4, 27.6**

### Property 57: Retention

For any audit entries and retention period of 1 to 3,650 days, the purge removes exactly the entries older than the period and never an earlier one; for conversation history the same holds at the daily run; retention values outside the range are rejected with the previous value kept.

**Validates: Requirements 20.10, 21.5, 21.6**

### Property 58: Exclusion and sensitive patterns

For any path and set of exclusion policies, the document is excluded if and only if a policy matches; for any chunk and sensitive patterns, the chunk is restricted to the designated groups if and only if a pattern matches; an invalid pattern or a pattern without a designated group is rejected with existing patterns unchanged.

**Validates: Requirements 21.7, 21.9, 21.10**

### Property 59: Alert evaluation

For any metric time series and rule, an alert fires if and only if the condition holds for 5 consecutive minutes.

**Validates: Requirements 22.8**

### Property 60: Admission control

For any sequence of generation requests with per-model limit L, queue maximum Q and timeout T, at most L requests run at once, queued requests start in first-in-first-out order, a request arriving at a full queue or waiting beyond T is rejected with a retry estimate without affecting other queued requests.

**Validates: Requirements 23.6, 23.7**

### Property 61: Rate limiting

For any request sequence and limits, requests within the stricter applicable per-user or per-Role limit are served, excess requests are rejected with the seconds until the next allowed request, and per-user and per-Role counters are independent.

**Validates: Requirements 23.8**

### Property 62: Job lease recovery

For any set of jobs and worker crashes at any point, every job leased by a crashed worker is returned to the queue within 120 seconds and eventually completes; no job is lost or completed twice with different results.

**Validates: Requirements 23.9**

### Property 63: Deployment configuration validation

For any environment file, deployment proceeds if and only if every required setting is present and valid; otherwise nothing is started and every missing or invalid setting is named.

**Validates: Requirements 25.3**

### Property 64: Bundle integrity

For any offline bundle, modifying any byte makes integrity verification fail and installation does not proceed.

**Validates: Requirements 25.10**

### Property 65: Uniform error format

For any failing request on any endpoint, the response contains an error code, message and trace identifier in the same structure, and a stream failure ends with an error event of the same structure.

**Validates: Requirements 26.5, 26.6**

### Property 66: Agent limits and task validation (Phase 2)

For any task text and limits, tasks that are empty, over 2,000 characters or undecomposable are rejected with no record; for any execution, the step count never exceeds the configured maximum (1 to 50) and execution stops with status "limit reached" at the limit; results from documents the user cannot access never appear.

**Validates: Requirements 29.2, 29.6, 29.7, 29.8**

### Property 67: Batching and on-demand unload (Phase 2)

For any request arrival times, batches never exceed the maximum batch size (1 to 256), a partial batch dispatches no later than the maximum wait after its first request, and an on-demand model is unloaded only after the idle period (60 to 86,400 seconds) elapses with no requests.

**Validates: Requirements 30.3, 30.5**

### Property 68: Knowledge graph traversal bounds (Phase 2)

For any graph, ACL set and query entities, traversal reaches at most 2 hops and never returns or traverses through an entity, relationship or chunk reference from a document the user may not access.

**Validates: Requirements 28.2, 28.5**

---

## Error Handling

Principles: validate at the boundary; fail closed on authorization, audit and ACL resolution; degrade softly for quality features; never lose a job; never expose secrets, stack traces or document content in errors. Every error uses the uniform body with a trace identifier.

| Failure | Detection | Behavior | Requirement |
|---|---|---|---|
| Invalid query, form or setting | Pydantic validators | 400 with all invalid fields, nothing changed | R1.11, R11.8, R27.3 |
| Session missing or expired | Valkey lookup | 401, UI redirects to sign-in within 2 s | R15.7 |
| IdP unreachable or bad assertion | OIDC client | Deny sign-in, no session, audit entry | R15.9 |
| Authorization denied or undeterminable | Authorization_Service | 403, action not performed, audit entry | R16.7, R16.8 |
| Cannot resolve ACL groups | Group lookup error | Zero results and an authorization-could-not-be-verified error | R17.10 |
| Reranker down or over 2 s | TEI timeout | Merged order, `reranked=false` | R11.9 |
| Vector store failure on query | Adapter exception | Error within 5 s, failure recorded | R10.7 |
| Vector store failure on write | Adapter exception | No partial chunks (compensate), job retried | R8.3, R10.8 |
| Embedding dimension mismatch | Adapter check | Whole request rejected | R10.9 |
| Model unhealthy | Health state machine | Fallback with notice, else `NO_MODEL_AVAILABLE` within 2 s | R4.5 to R4.7 |
| Generation failure or 60 s timeout | Stream watchdog | Stop, error event, partial text kept only in the client and marked incomplete, nothing stored | R12.13, R1.12 |
| Generation queue full or wait over timeout | Admission control | `BUSY` with retry estimate | R23.7 |
| Rate limit exceeded | Valkey window | `RATE_LIMITED` with seconds to wait | R23.8 |
| Extraction error, unsupported type, oversize | Extractor registry | Job failed or skipped with reason, continue | R8.7, R8.9, R31.3, R31.4 |
| Malware or scan timeout (60 s) | ClamAV | Quarantine, record, continue | R8.13 |
| Transient ingestion error | Worker | Retry at 5, 25, 125 s, then failed | R8.8 |
| Worker crash | Lease expiry | Reaper requeues within 120 s | R23.9 |
| Source unreachable during scan | Connector error | Keep index, record failed scan, never infer deletions | R7.10, R14.17 |
| Index build failure | Build job | Keep active version, mark pending failed, notify Admin | R9.10 |
| Audit write failure | Transaction error | Fail action, roll back | R20.6, R27.6 |
| Secret store unreachable or rotation fails | Secret client | Keep previous value, error to admin, audit without value | R19.7 |
| Insecure TLS negotiation | TLS config | Refuse connection, audit | R19.3 |
| Cache or graph failure | Timeout | Treat as miss or omit graph results with flag | R24.6, R28.4 |
| Dependency down | Readiness probe | `/ready` 503 within 30 s, `/health` stays 200 | R25.8 |
| Telemetry unavailable on dashboard | Panel error | Panel-level error, other panels shown, retry every 30 s | R22.10 |

---

## Testing Strategy

### Approach

Both unit tests and property-based tests are used. Property tests carry the weight for pure logic, because a few hundred generated inputs find more edge cases than hand-written examples. Unit and integration tests cover specific scenarios, wiring and error paths.

### Randomized Testing with Hypothesis and fast-check

- **Libraries**: Hypothesis for Python services; fast-check for TypeScript logic in the Web_UI (query validation, result panel, CSV). Property-based testing is not implemented from scratch.
- **Configuration**: at least 100 iterations per property (`max_examples=100` or higher; CI uses 500 for the security properties 48 to 50 and 56).
- **One test per property**: each of Properties 1 to 68 is implemented by a single property-based test.
- **Tagging**: each test carries a comment `Feature: enterprise-ai-search-platform, Property {number}: {property text}`.
- **Stateful properties** (27, 41, 42, 60, 62) use Hypothesis `RuleBasedStateMachine` with in-memory fakes of Postgres, the queue and the vector store. Fault injection for Property 23 wraps each pipeline step.
- **Adapter conformance properties** (10, 30) run as a reusable suite against each adapter. The Qdrant adapter runs it against a real Qdrant container in CI; mocks are used elsewhere to keep cost low.
- **Generators**: Unicode text including right-to-left and combining characters, whitespace-only strings, nested quotes, long strings at the boundary lengths, and randomly generated ACL and group graphs.

### Unit and Example Tests

Specific examples and edge cases: streaming increments (R1.4), citation highlight (R1.7), API-unreachable and mid-stream failure UI states (R1.10, R1.12), model list refresh and retry (R2.3, R2.8), registration test-request timeout (R3.2), connection test failure reasons (R7.4), per-format extraction samples (R8.1), the no-results message (R11.7), MFA (R15.6), IdP failure (R15.9), data subject request flows (R21.1 to R21.4), health versus readiness (R25.7, R25.8), OpenAPI contract tests (R26.1, R26.7), and structure checks on this design document against Requirement 32 (every required heading present).

### Integration, Performance and Operational Tests

| Area | Test | Requirement |
|---|---|---|
| End-to-end RAG on seeded corpus | Docker Compose in CI, small model | R12.1 |
| Search latency | k6 or Locust with 100 virtual users on 1M-document synthetic corpus, p95 at most 1.5 s | R11.6, R23.1, R23.2 |
| First token | 20 concurrent generations on reference hardware, p95 at most 3 s | R12.11 |
| Qdrant conformance and filtered recall | Real container, recall with and without ACL filters, phrase matching | R10, R11.2, R17 |
| Sync freshness | Event and scan paths, p95 | R14.8, R14.9 |
| Worker crash and queue durability | Kill workers and RabbitMQ nodes during ingestion | R23.9 |
| Index versioning | Build, activate under query load, roll back | R9 |
| Malware | EICAR file | R8.13 |
| Security | AuthN/AuthZ matrix tests, ACL leakage fuzzing across search, chat, export, preview and cache | R16, R17 |
| TLS | Scan for protocols older than 1.2 and plain HTTP between services | R19.1 to R19.3 |
| Offline profile | Egress attempt from model containers is blocked and logged | R19.8 |
| Backup and restore | Restore all three stores, run verification check | R25.9 |
| Rolling upgrade (Phase 2) | Kubernetes, at most 0.1% failures | R25.11 |
| Scaling | 1 to 10 replicas, at least 70% marginal throughput | R23.4 |
| Retrieval quality | Evaluation harness on a labeled set with a CI regression gate on recall at 10 and groundedness | R13 |

Non-code requirements (diagrams, the capacity model, rationale tables, the risk register and the challenge record) are checked by a document checklist test in CI that fails if a required heading in this design is missing (R32.7).

---

## Delivery Planning

### MVP Scope

Included requirements: 1, 2, 3, 4, 7 (local folder, SMB, NFS and FTP connectors), 8, 9, 10 (one adapter plus the conformance suite), 11, 12, 13, 14, 15 (Entra ID and local accounts), 16, 17, 19, 20, 21, 22, 23 (23.1 to 23.9 and 23.12), 25 (25.1 to 25.3, 25.5 to 25.10), 26, 27, 32.

Also in the MVP: the extractor, connector, vector store and provider extension points (R31.1, R31.3, R31.4), and the unit tests for the properties marked as MVP above.

### Phase 2 Roadmap

| Order | Items | Requirements |
|---|---|---|
| 1 | Source ACL mirroring, LDAP and Active Directory | 18, 15.3 |
| 2 | Caching, model routing, benchmarking | 24, 6, 5 |
| 3 | OCR extractor, Kubernetes artifacts, rolling upgrades, multi-node GPU, sharded Qdrant | 31.2, 25.4, 25.11, 23.10, 23.11 |
| 4 | Quantization, on-demand loading, batching, GPU assignment | 30 |
| 5 | Additional Vector_Store adapters (Chroma, Milvus, Weaviate, PgVector) | 10.6 |
| 6 | Agentic search | 29 |
| 7 | Knowledge graph, only if the adoption criteria are met | 28 |
| Future | Voice, multilingual handling, fine-tuned models, summaries, knowledge articles, more connectors | 31.5, 31.6 |

### Risk Register

| ID | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | A single 24 GB GPU cannot hold generation, embedding and reranking plus all five model families at once, so latency or capacity falls short | High | Medium | Keep resident only 1 to 2 generation models; use Ollama for the long tail; size the GPU per the capacity model; confirm GPU class in spike S3. |
| R2 | The 1M-document target means 10 to 30M chunks, which exceeds the 64 GB reference node with full-precision vectors | High | High | Use int8 quantization with on-disk vectors, a separate Qdrant node, and capacity benchmarks in spike S2 before committing hardware. |
| R3 | Retrieval quality is lower than expected for the corpus (chunking, embedder, reranker) | Medium | High | Evaluation harness in the MVP (R13), CI regression gate, replaceable models, versioned re-index. |
| R4 | ACL propagation too slow for bulk group changes, or payload filter degrades recall for selective filters | Medium | High | Authoritative Postgres re-check (revocations are immediate), background `set_payload` jobs with progress, filter benchmarks in spike S2, access-scope collapse for large group sets. |
| R5 | Ingestion jobs lost or duplicated after crashes | Medium | High | RabbitMQ quorum queues, `acks_late`, Postgres lease ledger, idempotent deterministic chunk IDs, chaos tests. |
| R6 | Model hallucination or unsupported claims despite citations | Medium | High | Context-only prompting, citation validation, unsupported flags, relevance threshold, groundedness metric tracked in evaluation. |
| R7 | Prompt injection through documents | Medium | Medium | Authorization outside the model, retrieved text treated as data, no tool actions in the MVP, output validation. |
| R8 | Qdrant phrase matching or sparse features differ from what the design assumes | Medium | Medium | Spike S1; `KeywordIndex` port allows an OpenSearch fallback. |
| R9 | Entra ID group-claim overflow or delayed group changes | Medium | Medium | Graph API lookup, 15-minute refresh, sign-in refresh, documented behavior. |
| R10 | Reranking depth or model size breaks the 1.5 s search target | Medium | Medium | Default depth 50, configurable; light reranker fallback; measure in spike S2. |
| R11 | Operational complexity of the full stack (about 15 containers) for a small team | Medium | Medium | Compose profiles, one image for the application tier, runbooks, health and readiness endpoints, dashboards from day one. |
| R12 | Licensing issues (PyMuPDF, jina reranker, model licences such as Llama community terms) | Medium | Medium | Policy: only permissive open-source components (Apache-2.0, MIT, BSD, MPL, PostgreSQL licence) in the platform's own code path; no AGPL libraries, no non-commercial or trial licences. MinIO, PyMuPDF, jina reranker and Valkey 7.4+ are excluded. AGPL/GPL services (Grafana stack, ClamAV) run unmodified as separate optional processes. Adapter ports allow substitution; models listed with licence in the registry. |
| R13 | Offline egress blocking cannot log each attempt with the planned tooling | Low | Medium | Spike S6; use a deny-and-log egress gateway or firewall logging. |
| R14 | Audit log growth and query speed at 1,000,000 entries | Low | Medium | Monthly partitions, covering indexes, export in a background job. |
| R15 | Embedding re-index takes days at larger scale and competes with serving | Medium | Medium | Low-priority background builds, schedule windows, dedicated embedding GPU in larger tiers (capacity model). |

### Challenges to Original Requirements

| ID | Requirement | Reason for the challenge | Alternative adopted |
|---|---|---|---|
| C1 | Original request: switch every model without restart; Requirement 9 | Vectors from different embedding models are not comparable, so a live swap silently corrupts search. | Generation models switch at runtime. Embedding changes use a new Index_Version and collection, a background build, atomic alias activation and rollback. |
| C2 | Requirement 17 and A2 | Platform-defined groups drift from native source permissions. | Accept in the MVP with a visible notice (R17.9); Phase 2 source ACL mirroring (R18). |
| C3 | Requirement 12.8 | LLM self-reported confidence is unreliable. | Confidence_Score derived from reranker scores and the share of citation-supported statements, labelled an estimate. |
| C4 | Requirements 7 and 10 | Shipping every connector and vector database multiplies test and maintenance cost. | Define abstractions, ship three connectors and one vector store, require the conformance suite for later ones. |
| C5 | Requirement 17.5 | Updating payloads for a large scope cannot reliably finish in 60 s. | Revocations take effect immediately through the Postgres re-check. Grants apply within 60 s for scopes up to about 50,000 documents and as a tracked background job above that. To be confirmed with the stakeholder. |
| C6 | Requirements 28 and 29 | Knowledge graph and agentic search add complexity before retrieval quality is proven. | Phase 2, with adoption criteria for the graph and bounded design for agents. |
| C7 | Requirement 14 | Events can be lost; scans are slow. | Hybrid synchronization with a reconciliation scan. |
| C8 | Requirements 11.5 and 11.6 | Reranking all 200 merged candidates for each query is unlikely to fit the 1.5 s p95 on one GPU. | Default rerank depth of 50 from the fused list, configurable up to the full list; setting chosen with the evaluation harness. To be confirmed. |
| C9 | Requirement 25.1 and A6 | 1M documents are 10 to 30M chunks, more than a 64 GB node holds with full-precision vectors. | Capacity model with quantization and a separate Qdrant node at the 10M tier; the single-node profile is documented for up to about 3 to 5M chunks at full precision. |
| C10 | Requirements 1.1 and 11.1 | Chat accepts 2,000 characters but the Search_Service rejects over 1,000. | Chat queries over 1,000 characters are condensed into a retrieval query of at most 1,000 characters (model rewrite, with truncation as the fallback); the search endpoint keeps the 1,000 limit. |
| C11 | Requirement 3.7 | Five model families cannot be resident at once on one 24 GB GPU. | "Register and serve" is met by loading any family on request (Ollama swap) and keeping 1 to 2 resident; on-demand loading is formalized in Phase 2 (R30.3). |
| C12 | Requirement 23.6 (default 4 concurrent) and 12.11 (20 concurrent) | The default of 4 would queue requests that vLLM can batch together. | Default stays 4 as a safe value; vLLM models are registered with a limit of at least 20. |
| C13 | Requirement 12.4 | "Each factual statement" cannot be determined exactly by code. | Sentence-level rule: every non-refusal sentence needs a valid marker; an optional NLI or judge-model check is measured by the groundedness metric. |
| C14 | User stack: BGE Reranker Large; Celery with Valkey; Requirements 11.5, 8.8, 23.9 | The proposed reranker favors English and Chinese, and Valkey can lose queued tasks. | bge-reranker-v2-m3; Celery on RabbitMQ with a Postgres job ledger; Valkey for sessions, cache and rate limits. |
| C15 | Requirement 20.6 with 1.12 and 12.13 | Showing partial text in the UI conflicts with not storing partial answers. | The partial text exists only in the browser, marked incomplete; the server stores nothing. |

### Open Items and Verification Spikes

No item required by Requirement 32.1 to 32.6 is missing from this document. The following are verification tasks, not missing content.

| ID | Spike | Owner |
|---|---|---|
| S1 | Confirm Qdrant version supports phrase matching, sparse IDF and the hybrid query API as designed | Platform engineering |
| S2 | Benchmark filtered recall, latency and memory at 1M, 10M and 20M chunks; set rerank depth | Search engineering |
| S3 | Confirm GPU model and test vLLM TTFT at 20 concurrent requests with the chosen model | ML platform |
| S4 | Confirm Entra ID group-claim overflow handling | Identity engineering |
| S5 | Licence review of models and components (R12) | Stakeholder legal and Platform engineering |
| S6 | Prove blocked egress logging for the offline profile | Security engineering |
