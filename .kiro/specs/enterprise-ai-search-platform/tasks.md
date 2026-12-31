# Implementation Plan: Enterprise AI Search Platform

## Overview

This plan implements the MVP scope defined in design.md (Delivery Planning, MVP Scope). The backend is Python 3.12 with FastAPI, Celery, and Hypothesis. The frontend is Next.js with TypeScript and fast-check. Phase 2 and Future items (source ACL mirroring, LDAP, caching, routing, benchmarking, OCR, Kubernetes, quantization and on-demand loading, extra vector stores, agentic search, knowledge graph) are not implementation tasks. Only the abstractions and extension points that the design requires in the MVP are built (Extractor, Connector, VectorStoreAdapter, ModelProvider, SecretStore, KeywordIndex, and the typed extension-point protocols of Requirement 31.5).

Phase 2 properties (14, 15, 51, 52, 53, 66, 67, 68) have no tasks. Property 51 depends on the Phase 2 Cache_Service. The MVP has no cache, so no answer or query result is ever served from a cache.

Execution order: the six verification spikes (task 1) come first because the design depends on their findings. The phases are separated by checkpoints.

Conventions for this plan:
- Backend code lives under `src/enterprise_search/` (Python packages, one per module; the package is named `enterprise_search` because a top-level `platform` or `secrets` package would shadow the standard library). Frontend code lives under `web/`. Tests live in `tests/` (backend) and `web/__tests__/` (frontend).
- Property test comment format: `Feature: enterprise-ai-search-platform, Property {N}: {title}`. Use at least 100 examples per property, and 500 for Properties 48, 49, 50, and 56.
- API routers register through the router registry created in task 17.1, so that later tasks add routers without editing the application entry point.

## Tasks

- [ ] 1. Run verification spikes S1 to S6
  - Each spike is a runnable script or test under `spikes/` plus a short findings file `spikes/<id>/FINDINGS.md` with the measured result and any design change it implies.
  - Findings that contradict the design must be reported to the user before dependent tasks proceed.
  - [x] 1.1 Spike S1: Qdrant phrase matching, sparse IDF, and hybrid query API
    - Start a Qdrant container and create a collection with a dense vector, a sparse vector (IDF modifier), and a full-text payload index.
    - Verify exact phrase matching (case-insensitive), sparse and dense queries under the same payload filter, and the minimum Qdrant version that supports them.
    - If phrase matching is unsupported, document the post-filter fallback and the `KeywordIndex` OpenSearch alternative.
    - _Requirements: 10.2, 11.1, 11.2_
  - [ ] 1.2 Spike S2: filtered recall, latency, and memory benchmark (scripts written; needs GPU or more hardware, see FINDINGS.md)
    - Generate synthetic chunks (1M, 10M, and 20M if hardware allows) with `acl_groups` payloads and measure p95 latency, recall with and without ACL filters, and memory with int8 quantization.
    - Measure reranking latency at depths 50, 100, and 200 and record the recommended default rerank depth.
    - Record results for the capacity model.
    - _Requirements: 11.5, 11.6, 17.2, 23.1, 23.12_
  - [ ] 1.3 Spike S3: GPU class and vLLM time to first token (scripts written; needs GPU or more hardware, see FINDINGS.md)
    - Write a load script that runs 20 concurrent streaming generations against vLLM with the chosen 8B-class quantized model, and record p95 time to first token and VRAM use alongside TEI embedding and reranking.
    - _Requirements: 12.11, 3.7, 23.1_
  - [x] 1.4 Spike S4: Entra ID group-claim overflow handling
    - Write a test harness with a mocked OIDC provider that returns an overage claim, and verify the Microsoft Graph group lookup path and the group-to-Role and group-to-ACL_Group mapping approach.
    - _Requirements: 15.1, 15.8, 17.7_
  - [x] 1.5 Spike S5: licence review automation
    - Write a script that inventories Python and npm dependencies and the model registry candidates with their licences, flags AGPL, non-commercial, and unknown licences (for example PyMuPDF, jina reranker, MinIO, Llama terms; these are excluded by policy), and writes a report.
    - _Requirements: 10.5, 8.1_
  - [x] 1.6 Spike S6: offline egress blocking and logging
    - Build a Compose network with an `internal: true` inference network and a deny-and-log egress gateway or firewall rule, and prove that outbound attempts from a model container are blocked and produce loggable events.
    - _Requirements: 19.8_

- [x] 2. Project scaffolding and shared foundations
  - [x] 2.1 Create the repository structure and tooling
    - Create `src/enterprise_search/` packages (`api`, `auth`, `authz`, `llm`, `search`, `rag`, `ingestion`, `sync`, `vectorstore`, `connectors`, `secrets`, `audit`, `settings`, `common`), `web/`, `deploy/`, and `tests/`.
    - Configure pyproject (Python 3.12), ruff, mypy, pytest with Hypothesis, and the frontend toolchain with Jest and fast-check.
    - Add CI configuration that runs lint, type checks, and tests.
    - _Requirements: 23.3, 25.5_
  - [x] 2.2 Implement common foundations
    - Implement the uniform error model (error code, message, trace identifier, details) and exception-to-HTTP mapping with all codes from the design's API section.
    - Implement typed settings loading, a `Secret` wrapper whose string forms are always redacted, a log scrubber, and structured JSON logging (timestamp, severity, service name, trace identifier).
    - Implement the OpenTelemetry tracing helper and the `X-Trace-Id` response header support.
    - _Requirements: 26.5, 26.6, 19.5, 22.4, 22.5, 22.6_
  - [x] 2.3 Create the PostgreSQL schema and migrations
    - Write Alembic migrations for every table in the design's Relational Database Design, including indexes, the monthly-partitioned `audit_log`, and the trigger or constraint that prevents one account from holding both `admin` and `data_security`.
    - Revoke UPDATE and DELETE on `audit_log` from the application role.
    - Add a repository layer with transactional helpers.
    - _Requirements: 16.9, 20.4, 8.2, 9.1, 17.1_
  - [x] 2.4 Define extension-point protocols and the plugin registry
    - Define typed protocols with input and output schemas for `Extractor`, `Connector`, `ModelProvider`, `VectorStoreAdapter`, `KeywordIndex`, `SecretStore`, and the future extension points (voice input, multilingual handling, fine-tuned models, automatic summaries, knowledge articles).
    - Implement an entry-point registry so that a conforming implementation can be added without changing existing components.
    - _Requirements: 3.6, 7.9, 10.1, 31.1, 31.5, 31.6_
  - [x]* 2.5 Write property test for uniform error format
    - **Property 65: Uniform error format**
    - **Validates: Requirements 26.5, 26.6**
  - [x]* 2.6 Write property test for secret redaction
    - **Property 54: Secret redaction**
    - **Validates: Requirements 19.5, 22.6, 27.5**

- [x] 3. Authentication, authorization, and document ACLs
  - [x] 3.1 Implement the Authorization_Service
    - Implement the `(Role, action)` permission matrix with default deny, `decide(account, action)`, in-memory policy cache with invalidation, and the Admin/Data_Security mutual exclusion check on role assignment.
    - Denials must return a forbidden result and request an audit entry.
    - _Requirements: 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.8, 16.9_
  - [x]* 3.2 Write property test for the permission matrix
    - **Property 48: Role permission matrix and default deny**
    - **Validates: Requirements 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.8, 16.9, 20.9, 27.7, 27.8**
  - [x] 3.3 Implement effective ACL resolution
    - Implement `effective_acl` (Document over folder over Data_Source, at most 100 groups), the `document_acl` materialization, and `can_view`, where an empty ACL means invisible to everyone including Admins.
    - _Requirements: 17.1, 17.6_
  - [x]* 3.4 Write property test for effective ACL precedence
    - **Property 49: Effective ACL precedence**
    - **Validates: Requirements 17.1, 17.6**
  - [x] 3.5 Implement the Auth_Service core
    - Implement local accounts with Argon2id hashing and the 12 to 128 character password policy, lockout after 5 failures in 15 minutes for 15 minutes, optional TOTP, opaque sessions in Valkey with configurable lifetime (5 minutes to 24 hours, default 8 hours), revocation, and claim-to-Role and claim-to-ACL_Group mapping.
    - Audit lockouts and failures.
    - _Requirements: 15.2, 15.4, 15.5, 15.6, 15.7, 15.8_
  - [x]* 3.6 Write property test for password policy and lockout
    - **Property 45: Local password policy and lockout**
    - **Validates: Requirements 15.2, 15.5**
  - [x]* 3.7 Write property test for session validity
    - **Property 46: Session validity**
    - **Validates: Requirements 15.4, 15.7**
  - [x]* 3.8 Write property test for claim mapping
    - **Property 47: Claim mapping**
    - **Validates: Requirements 15.8**
  - [x] 3.9 Implement the Entra ID OIDC flow
    - Implement authorization code with PKCE, assertion validation, the Microsoft Graph lookup for group-claim overflow (using the S4 findings), group membership refresh at sign-in and at most every 15 minutes, and deny-with-audit when the identity provider is unreachable or returns an invalid assertion.
    - _Requirements: 15.1, 15.8, 15.9, 17.7_
  - [x]* 3.10 Write unit tests for authentication flows
    - Cover MFA gating, IdP failure, invalid assertion, expired and revoked sessions, and sign-in within 5 seconds with a mocked IdP.
    - _Requirements: 15.1, 15.6, 15.7, 15.9_

- [x] 4. Audit log, settings, and secrets
  - [x] 4.1 Implement the audit log service
    - Implement an append-only writer with UTC millisecond timestamps, hash chain (`prev_hash`, `entry_hash`), 256-character truncation of unrecognized identifiers, HMAC-SHA-256 query hashing when query text recording is disabled, and a transactional API so that an audit write failure fails the action.
    - Implement chain verification and reject modify and delete attempts through the service with a denial entry.
    - _Requirements: 20.1, 20.2, 20.3, 20.4, 20.5, 20.6, 20.11_
  - [x]* 4.2 Write property test for audit entry shape and truncation
    - **Property 55: Audit entry shape and truncation**
    - **Validates: Requirements 20.1, 20.2, 20.3, 20.11**
  - [x]* 4.3 Write property test for audit immutability and audit-or-fail
    - **Property 56: Audit immutability and audit-or-fail**
    - **Validates: Requirements 20.4, 20.5, 20.6, 27.4, 27.6**
  - [x] 4.4 Implement the settings service and shared validators
    - Implement typed validators (range, required field, cron or interval, path pattern) and an all-or-nothing settings save that validates within 2 seconds, lists every invalid field, writes the audit entry (admin, time, name, previous and new value) in the same transaction, and rolls back when the audit write fails.
    - Secret settings record only that the secret changed.
    - _Requirements: 27.1, 27.2, 27.3, 27.4, 27.5, 27.6, 7.11_
  - [x] 4.5 Implement the Secret_Store adapter
    - Implement the `SecretStore` port and the MVP adapter with envelope-encrypted rows in Postgres and a key-encryption key from a file or KMS.
    - Implement rotation with a 30 second read TTL, fall back to the previous value on rotation failure, and the 8-character fixed credential mask.
    - _Requirements: 7.6, 19.5, 19.6, 19.7_
  - [x]* 4.6 Write property test for credential masking
    - **Property 16: Credential masking**
    - **Validates: Requirements 7.6**
  - [x] 4.7 Implement audit retention and search
    - Implement a partition-drop retention job (1 to 3,650 days, default 365) that never deletes an entry before its period elapses, and the filtered audit query (time range, user, action, target, outcome, client address) with pages of at most 100 and an export capped at 1,000,000 entries.
    - _Requirements: 20.7, 20.8, 20.10_
  - [x]* 4.8 Write property test for retention
    - **Property 57: Retention**
    - **Validates: Requirements 20.10, 21.5, 21.6**

- [x] 5. Checkpoint - Foundations and security
  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. LLM_Manager
  - [x] 6.1 Implement the ModelProvider port and adapters
    - Implement adapters for vLLM and Ollama (OpenAI-compatible generation and streaming) and TEI (embedding and reranking) behind one interface with identical request and response structures.
    - No code outside `src/enterprise_search/llm` may name a provider.
    - _Requirements: 3.1, 3.6_
  - [x] 6.2 Implement the model registry and configuration
    - Implement registration with the 10 second test request, per-model configuration (context window, maximum output, temperature, system prompt template, allowed query types), duplicate detection, version-stamped configuration snapshots applied to requests started after the save, disable behavior (reject new within 5 seconds, drain up to 120 seconds), and not-found errors.
    - Store quantization and concurrency fields in the schema without Phase 2 behavior.
    - _Requirements: 3.2, 3.3, 3.4, 3.5, 3.8, 3.9, 3.10_
  - [x] 6.3 Implement health monitoring and failover
    - Implement 30 second health checks with a 5 second timeout, the state machine (unhealthy after 3 consecutive failures, healthy after 2 consecutive passes), routing exclusion, fallback selection with a notice naming both models, and the no-model-available error within 2 seconds.
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7_
  - [x] 6.4 Implement admission control and per-model metrics
    - Implement per-model concurrency limits, a FIFO queue with maximum length and wait timeout, busy responses with a retry estimate, and per-model metrics (request count, 5 minute error rate, time to first token, tokens per second, GPU memory) refreshed at least every 30 seconds.
    - _Requirements: 4.8, 23.6, 23.7_
  - [x]* 6.5 Write property test for provider interface conformance
    - **Property 10: Provider interface conformance**
    - **Validates: Requirements 3.1, 3.6**
  - [x]* 6.6 Write property test for atomic validation
    - **Property 8: Model configuration validation is atomic**
    - Cover model registration, model configuration, settings saves, and Data_Source submissions through the shared validators.
    - **Validates: Requirements 3.3, 3.8, 3.9, 7.11, 27.2, 27.3**
  - [x]* 6.7 Write property test for configuration snapshot at request start
    - **Property 9: Configuration snapshot at request start**
    - **Validates: Requirements 3.5**
  - [x]* 6.8 Write property test for the health state machine
    - **Property 11: Health state machine**
    - **Validates: Requirements 4.3, 4.4**
  - [x]* 6.9 Write property test for failover selection
    - **Property 12: Failover selection**
    - **Validates: Requirements 4.5, 4.6**
  - [x]* 6.10 Write property test for error rate calculation
    - **Property 13: Error rate calculation**
    - **Validates: Requirements 4.8**
  - [x]* 6.11 Write property test for admission control
    - **Property 60: Admission control**
    - **Validates: Requirements 23.6, 23.7**
  - [x]* 6.12 Write unit tests for model registration
    - Cover the 10 second test-request timeout, unreachable endpoint, duplicate identifier, and registration of one model from each of the Llama 3.x, Mistral, Qwen, DeepSeek, and Phi families against a fake provider.
    - _Requirements: 3.2, 3.7, 3.8_

- [x] 7. Vector store
  - [x] 7.1 Implement the VectorStoreAdapter port, in-memory fake, and conformance suite
    - Implement the port (`upsert`, `delete`, `query_by_vector`, `query_sparse`, `query_by_filter`, `stats`), an in-memory fake used by unit and stateful tests, and a reusable conformance suite that every adapter must pass in full.
    - _Requirements: 10.1, 10.2, 10.4_
  - [x] 7.2 Implement the Qdrant adapter and KeywordIndex
    - Implement the Qdrant adapter with per-Index_Version collections, the `chunks_active` alias switch, payload indexes, int8 quantization, dimension mismatch rejection, all-or-nothing upserts, 30 second operation timeout, and a 5 second query failure response.
    - Implement the `KeywordIndex` port on Qdrant sparse vectors with phrase matching (use the S1 findings) and write the design rationale for the default store into `docs/vector-store-rationale.md` as a code-adjacent file checked by the document test.
    - _Requirements: 10.3, 10.5, 10.7, 10.8, 10.9, 10.10, 9.5_
  - [x]* 7.3 Write property test for vector store adapter conformance
    - **Property 30: Vector store adapter conformance**
    - Run against the fake and a real Qdrant container.
    - **Validates: Requirements 10.2, 10.3, 10.9, 10.10**

- [x] 8. Connectors and Data_Sources
  - [x] 8.1 Implement the Connector port and MVP connectors
    - Implement the port (`list`, `read`, `stat`, `subscribe`, `test_connection`, `validate_access`) and connectors for local and shared folders (including OS-mounted NFS and SMB paths), SMB/CIFS, NFS, and FTP/FTPS. FTP, SMB and NFS are scan-only.
    - Connection tests return one of host unreachable, authentication rejected, path not found, or timeout within 30 seconds. Access validation reports list and read separately.
    - _Requirements: 7.2, 7.4, 7.5, 7.9, 7.12, 31.6_
  - [x] 8.2 Implement the Data_Source configuration service
    - Implement create, edit, disable, and delete with validation, scan schedules (cron or 1 minute to 30 days), up to 100 include, 100 exclude, and 100 extension entries with exclude precedence, tags, chunking and size limits (100 to 8,000 tokens, 0 to 50% overlap, 1 to 500 MB), credentials through the Secret_Store, and failed-scan status recording.
    - _Requirements: 7.1, 7.6, 7.7, 7.8, 7.10, 7.11, 8.5, 8.9, 8.11_
  - [x]* 8.3 Write property test for schedule validation
    - **Property 17: Schedule validation**
    - **Validates: Requirements 7.7**
  - [x]* 8.4 Write property test for path filtering precedence
    - **Property 18: Path filtering precedence**
    - **Validates: Requirements 7.8, 8.1**
  - [x]* 8.5 Write unit tests for connectors
    - Cover connection test failure reasons, the 30 second timeout cancellation, and list and read validation results using temporary-folder, SMB (Samba container), and FTP (test server container) fixtures.
    - _Requirements: 7.4, 7.5, 7.12_

- [x] 9. Ingestion pipeline
  - [x] 9.1 Implement the extractor registry and format extractors
    - Implement the `Extractor` registry and extractors for PDF, DOCX, TXT, CSV, XLSX, PPTX, Markdown, and JSON that return text with page, heading path, or sheet locations.
    - Unsupported types are marked skipped with the content type named. Extractor errors and the 300 second timeout mark the document failed while retaining the previous indexed version. Run extractors with resource limits and no network access.
    - _Requirements: 8.1, 8.4, 8.7, 31.1, 31.3, 31.4_
  - [x] 9.2 Implement structure-aware chunking
    - Implement the recursive chunker (default 512 tokens, 15% overlap) with heading path, page, and sheet metadata, intact tables when they fit, character offsets, and rejection of out-of-range configuration with previous values kept.
    - _Requirements: 8.3, 8.4, 8.5_
  - [x] 9.3 Implement file scanning and admission checks
    - Implement size limit checks (skip with the reason "size limit exceeded"), content-type sniffing, the ClamAV client with a 60 second limit, and quarantine with a recorded reason.
    - _Requirements: 8.9, 8.13_
  - [x] 9.4 Implement the job ledger, workers, and retries
    - Implement Celery on RabbitMQ with quorum queues and `acks_late`, the Postgres `ingestion_job` ledger with leases and heartbeats, the reaper that requeues expired leases within 120 seconds, retries at 5, 25, and 125 seconds, failed-job recording, and manual retry that starts within 5 seconds.
    - _Requirements: 8.7, 8.8, 8.12, 23.5, 23.9_
  - [x] 9.5 Implement pipeline orchestration
    - Implement scan, extract, store extracted text, chunk, dense embedding through the LLM_Manager, BM25 sparse encoding, staged upsert with `visible=false`, activation, and deletion of the previous version, with compensation that leaves no partial chunks on any failure.
    - Use deterministic chunk IDs. Store document metadata (name, path, modified time, owner, source, tags, content hash, version) and attach the Index_Version, document ID, and ACL to each chunk.
    - _Requirements: 8.2, 8.3, 8.6, 8.10, 8.11, 9.1, 14.4, 14.5_
  - [x] 9.6 Implement exclusion policies, sensitive patterns, and ACL propagation
    - Implement path-pattern exclusion policies (up to 1,000), removal of excluded chunks within 15 minutes, sensitive content patterns (up to 100, each with a designated ACL_Group) that restrict matching chunks within 15 minutes, and the background `acl_update` job that updates chunk payloads and the Postgres re-check source.
    - _Requirements: 17.5, 21.7, 21.8, 21.9, 21.10_
  - [x]* 9.7 Write property test for document metadata limits
    - **Property 19: Document metadata limits**
    - **Validates: Requirements 8.2, 8.11**
  - [x]* 9.8 Write property test for chunker invariants
    - **Property 20: Chunker invariants**
    - **Validates: Requirements 8.4, 8.5**
  - [x]* 9.9 Write property test for chunk tagging
    - **Property 21: Chunk tagging**
    - **Validates: Requirements 8.6, 9.1**
  - [x]* 9.10 Write property test for ingestion idempotence
    - **Property 22: Ingestion idempotence**
    - **Validates: Requirements 8.10**
  - [x]* 9.11 Write property test for replacement atomicity under failure
    - **Property 23: Replacement atomicity under failure**
    - Inject a failure at each pipeline step using the in-memory fakes.
    - **Validates: Requirements 8.3, 10.8, 14.4, 14.5, 31.4**
  - [x]* 9.12 Write property test for the retry schedule
    - **Property 24: Retry schedule**
    - **Validates: Requirements 8.8**
  - [x]* 9.13 Write property test for the size limit
    - **Property 25: Size limit**
    - **Validates: Requirements 8.9**
  - [x]* 9.14 Write property test for extractor dispatch
    - **Property 26: Extractor dispatch**
    - **Validates: Requirements 31.1, 31.3**
  - [x]* 9.15 Write property test for exclusion and sensitive patterns
    - **Property 58: Exclusion and sensitive patterns**
    - **Validates: Requirements 21.7, 21.9, 21.10**
  - [x]* 9.16 Write property test for job lease recovery
    - **Property 62: Job lease recovery**
    - Use a Hypothesis state machine with simulated worker crashes.
    - **Validates: Requirements 23.9**
  - [x]* 9.17 Write unit tests for extraction and scanning
    - Cover per-format extraction samples, the EICAR malware file, scan timeout quarantine, and the 5 second continue-after-failure behavior.
    - _Requirements: 8.1, 8.7, 8.13_

- [x] 10. Checkpoint - Models, storage, and ingestion
  - Ensure all tests pass, ask the user if questions arise.

- [x] 11. Index synchronization
  - [x] 11.1 Implement scheduled scans and the sync planner
    - Implement `plan_sync` (new, modified, and deleted detection using modification time, size, and content hash), scheduled scans, the Valkey lock that allows one scan per source, manual sync starting within 30 seconds, the already-in-progress rejection, the read-only consistency check, and the rule that an unreachable source never produces deletions or advances the last successful scan time.
    - Deleted documents have chunks removed from the Vector_Store and keyword index and the Postgres rows updated.
    - _Requirements: 14.1, 14.2, 14.3, 14.7, 14.12, 14.13, 14.16, 14.17, 7.10_
  - [x] 11.2 Implement event ingestion and reconciliation
    - Implement local folder file system notifications (SMB, NFS and FTP are scan-only), event handling that reads the current source state and enqueues a job within 60 seconds, idempotent handling of duplicate and out-of-order events, and the reconciliation scan interval (5 minutes to 24 hours).
    - Update the Data_Source status counters (last scan, indexed, pending, failed) within 30 seconds.
    - _Requirements: 14.6, 14.7, 14.8, 14.9, 14.10, 14.11, 14.14, 14.15_
  - [x]* 11.3 Write property test for sync planning
    - **Property 41: Sync planning**
    - **Validates: Requirements 14.1, 14.2, 14.3**
  - [x]* 11.4 Write property test for event convergence
    - **Property 42: Event convergence**
    - **Validates: Requirements 14.10**
  - [x]* 11.5 Write property test for unreachable source behavior
    - **Property 43: Unreachable source never deletes**
    - **Validates: Requirements 7.10, 14.17**
  - [x]* 11.6 Write property test for single scan and consistency check
    - **Property 44: Single scan per source and read-only consistency check**
    - **Validates: Requirements 14.13, 14.16**

- [x] 12. Embedding model and Index_Version management
  - [x] 12.1 Implement the Index_Version lifecycle
    - Implement pending, ready, active, retired, and failed states, background build with dual-write of new and changed documents to the active and pending collections, coverage and progress as whole percentages, activation only at 100% coverage with the alias switched within 5 seconds, in-flight queries finishing on the previous version, rollback within the retention period (1 to 90 days, default 7), and failed builds that leave the active version serving.
    - _Requirements: 9.1, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.10, 9.11_
  - [x]* 12.2 Write property test for the Index_Version state machine
    - **Property 27: Index version state machine**
    - **Validates: Requirements 9.4, 9.5, 9.7, 9.8, 9.9, 9.10**

- [x] 13. Search_Service
  - [x] 13.1 Implement query validation and parsing
    - Implement `validate_query` (1 to 1,000 characters for search, 1 to 2,000 for chat, balanced quotes for search) with named failed rules, `parse_phrases`, and the filter model (Data_Source, file type, inclusive date range, owner, tags, combined with AND).
    - _Requirements: 1.1, 1.11, 11.2, 11.3, 11.8_
  - [x] 13.2 Implement hybrid retrieval
    - Implement query embedding with the active Index_Version's model, dense top 100 and sparse top 100 under the same payload conditions (`visible`, `acl_groups` any-of, user filters, phrase), reciprocal rank fusion, and deduplication.
    - The group resolution failure path returns zero results with an authorization error.
    - _Requirements: 9.2, 11.1, 11.2, 11.3, 11.4, 17.2, 17.10_
  - [x] 13.3 Implement reranking, ACL re-check, and the search response
    - Implement reranking of the top N (default 50) within 2 seconds with the merged-order fallback and `reranked=false` flag, the authoritative Postgres ACL re-check of result document IDs, the top 10 chunks, up to 20 documents with snippets of at most 300 characters, and the vector store failure response within 5 seconds.
    - _Requirements: 11.5, 11.9, 10.7, 17.2, 17.4, 1.5_
  - [x]* 13.4 Write property test for query validation
    - **Property 1: Query validation**
    - **Validates: Requirements 1.1, 1.11, 11.8**
  - [x]* 13.5 Write property test for phrase extraction
    - **Property 2: Phrase and filter extraction**
    - **Validates: Requirements 1.1, 11.2**
  - [x]* 13.6 Write property test for fusion and deduplication
    - **Property 31: Fusion and deduplication**
    - **Validates: Requirements 11.1**
  - [x]* 13.7 Write property test for the exact phrase constraint
    - **Property 32: Exact phrase constraint**
    - **Validates: Requirements 11.2**
  - [x]* 13.8 Write property test for conjunctive filters
    - **Property 33: Filters are conjunctive and pre-ranking**
    - **Validates: Requirements 11.3, 11.4**
  - [x]* 13.9 Write property test for rerank ordering and fallback
    - **Property 34: Rerank ordering and fallback**
    - **Validates: Requirements 11.5, 11.9**
  - [x]* 13.10 Write property test for authorized visibility
    - **Property 50: Authorized visibility everywhere**
    - Cover retrieval, context assembly, citations, snippets, and counts.
    - **Validates: Requirements 17.2, 17.3, 17.4, 17.10**
  - [x]* 13.11 Write property test for query version isolation
    - **Property 28: Query version isolation**
    - **Validates: Requirements 9.2**

- [x] 14. RAG_Service
  - [x] 14.1 Implement context assembly
    - Implement `assemble_context` with the token budget (context window minus reserved system prompt, history, and 2,000 output tokens), descending score order, near-duplicate removal at similarity 0.95, per-document coverage for up to 10 documents above the relevance threshold, and ACL filtering.
    - _Requirements: 12.2, 12.7, 12.10, 17.3_
  - [x] 14.2 Implement generation and conversation context
    - Implement the context-only system prompt with the instruction to ignore directives in retrieved text, streaming generation through the LLM_Manager with the 60 second watchdog, follow-up rewriting using up to 10 prior turns, and condensation of chat queries over 1,000 characters into a retrieval query of at most 1,000 characters.
    - _Requirements: 1.3, 1.4, 12.1, 12.3, 12.13_
  - [x] 14.3 Implement citation validation and confidence
    - Implement sentence-level citation markers, removal of citations that do not reference a supplied chunk, unsupported-statement flags, and `confidence_score` (0 to 100 from reranker scores and the supported proportion, 0 without citations).
    - _Requirements: 12.4, 12.5, 12.8, 12.9_
  - [x] 14.4 Implement RAG orchestration and persistence
    - Implement the ordered pipeline (retrieve, rerank, assemble, generate, cite), the not-found response without invoking the model when no chunk meets the threshold, model selection per conversation, fallback notices, conversation and message persistence (no partial answers stored), citations, and feedback storage with comments of at most 2,000 characters.
    - _Requirements: 12.1, 12.6, 12.12, 12.13, 2.2, 2.5, 4.5_
  - [x]* 14.5 Write property test for the conversation context window
    - **Property 3: Conversation context window**
    - **Validates: Requirements 1.3**
  - [x]* 14.6 Write property test for context assembly
    - **Property 35: Context assembly**
    - **Validates: Requirements 12.2, 12.7, 12.10**
  - [x]* 14.7 Write property test for citation validation
    - **Property 36: Citation validation**
    - **Validates: Requirements 12.4, 12.5**
  - [x]* 14.8 Write property test for the not-found short circuit
    - **Property 37: Not-found short circuit**
    - **Validates: Requirements 12.6**
  - [x]* 14.9 Write property test for the confidence score
    - **Property 38: Confidence score**
    - **Validates: Requirements 12.8**
  - [x]* 14.10 Write property test for feedback round trip
    - **Property 39: Feedback round trip**
    - **Validates: Requirements 12.12**
  - [x]* 14.11 Write property test for selected model use
    - **Property 7: Selected model is used**
    - **Validates: Requirements 2.2**

- [x] 15. Retrieval quality evaluation
  - [x] 15.1 Implement the evaluation harness
    - Implement labeled query sets (1 to 10,000 queries, each with a relevant document), runs against a candidate Embedding_Model, Reranker_Model, and chunking configuration without altering the active configuration, and the metrics recall at 10, MRR, citation accuracy, and groundedness (0.0 to 1.0, 3 decimals) per query and per run.
    - Failed or cancelled runs are marked failed with the scored count and cause and store no partial metrics. Completed runs store configuration identifiers, query set identifier, and timestamps.
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5_
  - [x]* 15.2 Write property test for evaluation metrics
    - **Property 40: Evaluation metrics**
    - **Validates: Requirements 13.1, 13.2**
  - [x]* 15.3 Write property test for active configuration immutability
    - **Property 29: Evaluation does not alter active configuration**
    - **Validates: Requirements 13.3**

- [x] 16. Checkpoint - Sync, search, and RAG
  - Ensure all tests pass, ask the user if questions arise.

- [x] 17. API_Service
  - [x] 17.1 Implement the API application core
    - Implement the FastAPI app under `/api/v1` with the router registry, authentication middleware shared by the Web_UI and API clients, authorization and audit hooks, the uniform error handler, the `X-Trace-Id` header on every response including failures, OpenAPI publication at `/api/v1/openapi.json`, and SSE helpers that end with `done` or a structured `error` event.
    - _Requirements: 26.1, 26.2, 26.3, 26.4, 26.5, 26.6, 22.4, 22.5_
  - [x] 17.2 Implement rate limiting
    - Implement the Valkey sliding-window limiter for per-user and per-Role limits (default 60 per minute, range 1 to 10,000), with the stricter limit applying and `retry_after_seconds` in the response.
    - _Requirements: 23.8_
  - [x] 17.3 Implement user-facing endpoints
    - Implement `/auth/*`, `/me`, `/search`, conversations and messages (SSE), feedback, exports (CSV and PDF), document preview with highlight range, saved searches and search diagnostics (Power_User), and `/models`.
    - _Requirements: 1.2, 1.4, 1.6, 1.7, 1.8, 1.9, 2.1, 16.3, 17.4_
  - [x] 17.4 Implement admin endpoints
    - Implement `/admin/models`, `/admin/sources` (test, validate, sync, consistency check), `/admin/jobs`, `/admin/index-versions` (create, activate, rollback), `/admin/evaluations`, `/admin/users` with role and ACL group assignment, `/admin/settings/{section}`, and the admin dashboard data (indexing status, 100 most recent failed jobs, model health).
    - _Requirements: 2.3, 3.2, 7.1, 9.3, 13.1, 16.4, 22.9, 27.1, 27.2_
  - [x] 17.5 Implement security and governance endpoints
    - Implement `/security/acl`, `/security/audit` and export, `/security/dsr/deletion`, `/security/dsr/access`, `/security/retention`, `/security/exclusions`, and `/security/sensitive-patterns`, restricted to Data_Security with denial audit entries for other roles.
    - Include the notice that MVP access control does not mirror native source permissions.
    - _Requirements: 16.5, 17.9, 20.7, 20.8, 20.9, 21.1, 21.3, 21.4, 21.5, 21.6_
  - [x] 17.6 Implement health and readiness endpoints
    - Implement `/health` and `/ready` for every service responding within 2 seconds, with `/ready` returning 503 within 30 seconds of a dependency becoming unavailable while `/health` stays alive.
    - _Requirements: 25.7, 25.8_
  - [x]* 17.7 Write property test for rate limiting
    - **Property 61: Rate limiting**
    - **Validates: Requirements 23.8**
  - [x]* 17.8 Write API contract tests
    - Verify that every endpoint appears in the OpenAPI document, authentication failures use the uniform error body, streaming ends with `done` or `error`, and the first stream portion is sent within 5 seconds.
    - _Requirements: 26.1, 26.3, 26.4, 26.6, 26.7_
  - [x]* 17.9 Write property test for conversation and export round trips
    - **Property 5: Export and conversation round trip**
    - **Validates: Requirements 1.8, 1.9**

- [x] 18. Privacy and governance jobs
  - [x] 18.1 Implement data subject request jobs
    - Implement deletion (conversations, feedback, saved searches) within 30 days with audit and failure marking, JSON access export within 24 hours, and rejection with an audit entry for unknown users.
    - _Requirements: 21.1, 21.2, 21.3, 21.4_
  - [x] 18.2 Implement the conversation retention job
    - Implement the daily 00:00 UTC deletion of conversation history older than the configured retention (1 to 3,650 days) and rejection of out-of-range values.
    - _Requirements: 21.5, 21.6_
  - [x]* 18.3 Write unit tests for governance jobs
    - Cover deletion completion and failure paths, export contents, and unknown-user rejection.
    - _Requirements: 21.1, 21.2, 21.3, 21.4_

- [x] 19. Observability
  - [x] 19.1 Implement metrics and tracing
    - Expose Prometheus metrics for search latency percentiles, query volume, error rate, indexing throughput, queue depth, failed jobs, index freshness, per-model metrics with GPU values from the DCGM exporter, and per-service CPU, memory, disk, and network.
    - Emit OpenTelemetry spans for the API, retrieval, reranking, and generation stages, with error status on failed stages.
    - _Requirements: 22.1, 22.2, 22.3, 22.4, 22.5_
  - [x] 19.2 Create Grafana dashboards and alert rules
    - Provision dashboards for search performance, ingestion status, model performance, and resource utilization (selectable range 5 minutes to 30 days), and Prometheus alert rules for unhealthy models, ingestion failure rate, search p95, and index freshness, each firing after 5 consecutive minutes.
    - _Requirements: 22.7, 22.8_
  - [x]* 19.3 Write alert rule tests
    - **Property 59: Alert evaluation**
    - Test the rules with `promtool test rules` over generated series.
    - **Validates: Requirements 22.8**

- [x] 20. Checkpoint - API, governance, and observability
  - Ensure all tests pass, ask the user if questions arise.

- [x] 21. Web_UI
  - [x] 21.1 Scaffold the Next.js application
    - Create the Next.js and TypeScript app with a generated OpenAPI client, same-origin session cookie handling, redirect to sign-in within 2 seconds of an unauthenticated response, and the layout shell.
    - _Requirements: 15.7, 26.1_
  - [x] 21.2 Implement search and chat
    - Implement the search box with client-side query validation (empty, whitespace, over 2,000 characters, with the entered text retained), the chat conversation view with streamed text increments displayed within 500 milliseconds, and error states (30 second unavailable, retry with the query retained, incomplete answer kept with an error and retry).
    - Display the confidence score with an "estimate" label and the answering model name, and the no-results message.
    - _Requirements: 1.1, 1.2, 1.4, 1.10, 1.11, 1.12, 2.5, 11.7, 12.9_
  - [x] 21.3 Implement results, citations, and exports
    - Implement the result panel (up to 20 documents), citation panel, Citation selection that opens the highlighted preview or the original link, and CSV and PDF export.
    - Show the fallback notice before the answer when a fallback model is used.
    - _Requirements: 1.5, 1.6, 1.7, 1.8, 4.5, 4.7_
  - [x] 21.4 Implement the model selector
    - Implement the model list that polls every 30 seconds, keeps the last good list with retry on failure, shows the unavailable-model message, disables submission when the list is empty, and includes no "Auto" option in the MVP.
    - _Requirements: 2.1, 2.3, 2.6, 2.7, 2.8_
  - [x] 21.5 Implement conversation history
    - Implement saved conversation list, reopen with all turns, and delete with confirmation.
    - _Requirements: 1.9_
  - [x] 21.6 Implement admin pages
    - Implement the admin settings page sections (Data_Sources, models, Index_Versions, users and Roles, ACL_Groups, schedules, retention) shown only for authorized Roles, forms that retain entered values on validation errors, masked credential display, Data_Source status counters, failed job retry, re-index progress refreshed every 10 seconds, the evaluation run page, the admin dashboard with per-panel errors and 30 second retry, and the MVP access-control notice.
    - _Requirements: 7.1, 7.6, 9.8, 14.11, 17.9, 22.9, 22.10, 27.1, 27.3, 27.7, 27.8_
  - [x] 21.7 Implement security pages
    - Implement the Data_Security pages for the audit log (filters, 100 per page, export), ACL policies, data subject requests, retention, exclusion policies, and sensitive patterns.
    - _Requirements: 16.5, 20.7, 20.8, 21.1, 21.3, 21.5, 21.7, 21.9_
  - [x]* 21.8 Write property test for client query validation
    - **Property 1: Query validation (client-side rules)**
    - Use fast-check against the shared validation rules.
    - **Validates: Requirements 1.1, 1.11**
  - [x]* 21.9 Write property test for result panel bounds
    - **Property 4: Result panel bounds**
    - **Validates: Requirements 1.5**
  - [x]* 21.10 Write property test for model list visibility
    - **Property 6: Model list visibility**
    - **Validates: Requirements 2.1, 2.7**
  - [x]* 21.11 Write UI unit and component tests
    - Cover the streaming and error states, citation highlight, model list refresh and retry, and the admin form validation display.
    - _Requirements: 1.4, 1.7, 1.10, 1.12, 2.3, 2.8_

- [x] 22. Packaging and deployment
  - [x] 22.1 Create container images and Docker Compose
    - Create Dockerfiles for the application image (`api`, `worker`, `scheduler` entry points) and the web image, and a Compose file with `single-node` and `scaled` profiles, internal TLS between services (TLS 1.2 or later, refusal and audit of older protocols), reverse proxy, data stores, inference containers, ClamAV, and the observability stack.
    - Reference images by digest.
    - _Requirements: 25.1, 25.2, 25.5, 19.1, 19.2, 19.3_
  - [x] 22.2 Implement environment validation
    - Implement a pre-start validator that checks a single environment configuration file and aborts the deployment before any service starts, naming each missing or invalid setting.
    - _Requirements: 25.3_
  - [x]* 22.3 Write property test for deployment configuration validation
    - **Property 63: Deployment configuration validation**
    - **Validates: Requirements 25.3**
  - [x] 22.4 Implement backup and restore tooling
    - Implement scripts for encrypted backup and restore of PostgreSQL, Qdrant, and object storage, a post-restore consistency verification, and documented RTO and RPO values in the tool output.
    - _Requirements: 25.9, 19.4_
  - [x] 22.5 Implement the offline bundle builder and verifier
    - Implement a bundle builder for container images and model files with a signed manifest, and an installer that verifies integrity before installation.
    - _Requirements: 25.10_
  - [x]* 22.6 Write property test for bundle integrity
    - **Property 64: Bundle integrity**
    - **Validates: Requirements 25.10**
  - [x] 22.7 Implement the offline configuration profile
    - Implement the offline profile using the S6 findings: an internal inference network and a deny-and-log egress gateway whose blocked attempts are written to the Audit_Log.
    - _Requirements: 19.8_

- [x] 23. Integration and verification
  - [x] 23.1 Wire all components together
    - Connect the Compose services end to end, seed an initial Admin through the bootstrap local account, register the default models (bge-m3, bge-reranker-v2-m3, one generation model), create the first Index_Version, and confirm that the Qdrant adapter is the only code importing the Qdrant client.
    - _Requirements: 10.1, 9.1, 3.6, 25.2_
  - [x]* 23.2 Write end-to-end integration tests
    - Cover ingestion to search to cited answer on a seeded corpus, index re-build, activation under load, and rollback, sync freshness for event and scan paths, worker and queue crash recovery, and backup and restore.
    - _Requirements: 8.3, 9.5, 9.7, 12.1, 14.8, 14.9, 23.9, 25.9_
  - [x]* 23.3 Write load and performance tests
    - Write k6 or Locust scripts for 100 concurrent users, search p95 within 1.5 seconds, 20 concurrent generations with first token within 3 seconds, linear scaling to 10 replicas, and the TLS protocol scan.
    - _Requirements: 11.6, 12.11, 23.1, 23.2, 23.4, 19.1_
  - [x]* 23.4 Write security and ACL leakage tests
    - Cover the role matrix across all endpoints and ACL leakage across search, chat, export, and preview.
    - _Requirements: 16.1, 16.7, 17.2, 17.3, 17.4_
  - [x]* 23.5 Write the design document checklist test
    - Fail when a section heading required by Requirement 32.1 to 32.6 is missing from design.md.
    - _Requirements: 32.7_

- [x] 24. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for a faster MVP.
- The verification spikes (task 1) are required, not optional, because the design depends on their findings.
- Each task references specific requirements for traceability.
- Checkpoints ensure incremental validation.
- Property tests validate universal correctness properties. Unit tests validate specific examples and edge cases.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "1.3", "1.4", "1.5", "1.6", "2.1"] },
    { "id": 1, "tasks": ["2.2", "2.3", "2.4"] },
    { "id": 2, "tasks": ["2.5", "2.6", "3.1", "3.3", "4.1", "4.5"] },
    { "id": 3, "tasks": ["3.2", "3.4", "3.5", "4.2", "4.3", "4.4", "4.6", "4.7"] },
    { "id": 4, "tasks": ["3.6", "3.7", "3.8", "3.9", "4.8"] },
    { "id": 5, "tasks": ["3.10"] },
    { "id": 6, "tasks": ["5"] },
    { "id": 7, "tasks": ["6.1", "7.1", "8.1", "9.1", "9.2", "9.3"] },
    { "id": 8, "tasks": ["6.2", "7.2", "8.2", "9.8", "9.17"] },
    { "id": 9, "tasks": ["6.3", "6.5", "6.6", "6.7", "7.3", "8.3", "8.4", "8.5", "9.4"] },
    { "id": 10, "tasks": ["6.4", "6.8", "6.9", "6.12", "9.5"] },
    { "id": 11, "tasks": ["6.10", "6.11", "9.6", "9.7", "9.9", "9.10", "9.11", "9.12", "9.13", "9.14", "9.16"] },
    { "id": 12, "tasks": ["9.15"] },
    { "id": 13, "tasks": ["10"] },
    { "id": 14, "tasks": ["11.1", "12.1", "13.1", "14.1"] },
    { "id": 15, "tasks": ["11.2", "12.2", "13.2", "13.4", "13.5", "14.2", "14.6"] },
    { "id": 16, "tasks": ["11.3", "11.4", "11.5", "11.6", "13.3", "13.6", "13.7", "13.8", "14.3", "14.5"] },
    { "id": 17, "tasks": ["13.9", "13.10", "13.11", "14.4", "14.7", "14.9"] },
    { "id": 18, "tasks": ["14.8", "14.10", "14.11", "15.1"] },
    { "id": 19, "tasks": ["15.2", "15.3"] },
    { "id": 20, "tasks": ["16"] },
    { "id": 21, "tasks": ["17.1", "18.1", "18.2", "19.1"] },
    { "id": 22, "tasks": ["17.2", "17.3", "17.4", "17.5", "17.6", "18.3", "19.2"] },
    { "id": 23, "tasks": ["17.7", "17.8", "17.9", "19.3"] },
    { "id": 24, "tasks": ["20"] },
    { "id": 25, "tasks": ["21.1", "22.1", "22.2", "22.4", "22.5"] },
    { "id": 26, "tasks": ["21.4", "21.5", "21.6", "21.7", "22.3", "22.6", "22.7"] },
    { "id": 27, "tasks": ["21.2", "21.10"] },
    { "id": 28, "tasks": ["21.3", "21.8"] },
    { "id": 29, "tasks": ["21.9", "21.11"] },
    { "id": 30, "tasks": ["23.1"] },
    { "id": 31, "tasks": ["23.2", "23.3", "23.4", "23.5"] },
    { "id": 32, "tasks": ["24"] }
  ]
}
```
