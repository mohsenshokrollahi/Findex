# Requirements Document

## Introduction

The Enterprise AI Search Platform is a web application that lets employees search and retrieve information from enterprise data sources using AI semantic search and Retrieval-Augmented Generation (RAG). All language models run on locally hosted infrastructure, so enterprise content never leaves the organization's environment. The platform is designed to expand later with new LLMs, data sources, vector stores, and AI capabilities without rewriting core components.

This document defines behavior-focused requirements. Technology selection, component diagrams, data flow diagrams, database design, API design, security architecture, scalability strategy, deployment diagrams (single node, Docker Compose, Kubernetes), tech stack rationale, and risk mitigations are produced in the design phase. The design phase will evaluate the user's proposed MVP stack (Next.js, FastAPI, Ollama or vLLM, bge-large-en-v1.5 or bge-m3, BGE Reranker Large, Qdrant, object storage, Celery with Redis, Prometheus with Grafana, Entra ID with RBAC, Docker first and Kubernetes later) against these requirements.

### Scope Legend

Each requirement carries a scope tag in its heading:

- **[MVP]**: Delivered in the first release.
- **[Phase 2]**: Delivered after the MVP. MVP architecture must not block these requirements.
- **[Future]**: Direction only. No delivery commitment. Design must leave extension points.

### Assumptions (to be confirmed by the stakeholder)

The following assumptions were made because the stakeholder did not answer clarifying questions. Changing any of them can change the design.

- **A1 Hardware**: The MVP runs on one GPU server with at least one data-center GPU (24 GB VRAM or more) plus CPU nodes or the same host for other services. Multi-node GPU scaling is Phase 2.
- **A2 Access control model**: In the MVP, document access is controlled by platform-defined groups assigned to data sources, folders, or documents. Mirroring native source ACLs (SMB/NTFS ACLs, NFS permissions, SharePoint permissions) is Phase 2.
- **A3 Language and OCR**: English is the primary language. Embedding and LLM choices must be multilingual-capable. OCR for scanned documents and images is Phase 2.
- **A4 Identity provider**: Microsoft Entra ID is the primary identity provider in the MVP. Local users are available for bootstrap and break-glass access. LDAP and Active Directory are Phase 2.
- **A5 Initial data sources**: The MVP supports on-premises file storage only: local and shared folders, SMB/CIFS shares, NFS exports, and FTP/FTPS servers. Cloud object storage connectors are out of scope; the Platform has no cloud dependency and runs entirely on local infrastructure. More on-premises Connector modules can be added later through the Connector interface. NFS exports and SMB shares can be reached as OS-mounted paths through the local folder Connector.
- **A6 Corpus size**: The MVP targets up to 1 million documents and 100 concurrent users. The architecture must permit growth to tens of millions of chunks and several hundred concurrent users.
- **A7 Compliance**: The platform provides technical controls that support GDPR and SOC 2. Formal certification is an organizational activity outside this specification.

**Challenges to Original Requests and Proposed Alternatives**

The following original requests risk technical debt. The requirements below adopt the proposed alternatives.

- **Switching models "without restart" for all components**: Swapping the embedding model silently invalidates the index, because vectors from different embedding models are not comparable. Chat/generation models switch at runtime. Embedding model changes require a versioned re-index (Requirement 9).
- **"Users only see authorized documents" with platform-defined groups only**: Group assignments drift from source permissions. The MVP accepts this with an explicit warning, and Phase 2 adds source-ACL mirroring (Requirement 18).
- **Confidence scores**: LLM self-reported confidence is unreliable. The platform derives confidence from retrieval and grounding signals and labels the value as an estimate (Requirement 12).
- **Many connectors and vector databases in the MVP**: Shipping all pluggable implementations multiplies test and maintenance cost. The MVP defines the abstractions and ships one implementation of each (one vector store and three connectors), with conformance tests that every later implementation must pass.
- **Knowledge graph and agentic search in the MVP**: Both add significant complexity before retrieval quality is proven. Both are Phase 2.
- **Event-driven only or scheduled only refresh**: Events can be lost and scans are slow. A hybrid approach is required (Requirement 14).

## Glossary

- **Platform**: The complete Enterprise AI Search Platform.
- **Web_UI**: The browser-based user interface, including search, chat, results, citations, and admin pages.
- **API_Service**: The backend service that exposes the Platform's functions to the Web_UI and to external clients.
- **LLM_Manager**: The component that registers, configures, monitors, benchmarks, and routes requests to language models through a single model-agnostic interface.
- **Model_Provider**: A locally hosted inference runtime that serves one or more models to the LLM_Manager.
- **Generation_Model**: A registered language model used to produce answers.
- **Embedding_Model**: A registered model that converts text to vectors.
- **Reranker_Model**: A registered model that re-scores retrieved chunks against a query.
- **Connector**: A component that connects to one type of Data_Source and lists, reads, and detects changes to its content.
- **Data_Source**: A configured instance of a Connector, such as one local folder, one SMB share, one NFS export, or one FTP server path.
- **Ingestion_Pipeline**: The component that discovers, extracts, chunks, embeds, and indexes documents.
- **Ingestion_Job**: One unit of work run by the Ingestion_Pipeline for a document or a Data_Source.
- **Document**: A single file or record from a Data_Source.
- **Chunk**: A segment of extracted Document text sized for retrieval and embedding.
- **Vector_Store**: The component that stores embeddings, Chunk metadata, Document references, and access-control metadata.
- **Vector_Store_Adapter**: The abstraction through which the Platform accesses a Vector_Store implementation.
- **Index**: The combined searchable data comprising vectors, keyword (BM25) data, and metadata for all Chunks.
- **Search_Service**: The component that executes hybrid retrieval and re-ranking.
- **RAG_Service**: The component that assembles context, calls the selected Generation_Model, and produces grounded answers with citations.
- **Citation**: A reference from a statement in an answer to the Document and Chunk that support the statement.
- **Confidence_Score**: A numeric estimate, from 0 to 100, of how well the retrieved evidence supports an answer.
- **Sync_Service**: The component that keeps the Index consistent with Data_Sources through scheduled scans and event-driven notifications.
- **Auth_Service**: The component that authenticates users and issues sessions.
- **Authorization_Service**: The component that evaluates roles and document access.
- **Role**: One of User, Power_User, Admin, or Data_Security.
- **User**: A Role that can search, chat, view citations, and download results.
- **Power_User**: A Role that has all User permissions and can additionally view search diagnostics and manage saved searches.
- **Admin**: A Role that manages Data_Sources, models, system settings, and users.
- **Data_Security**: A Role that manages access policies, reviews audit logs, and handles data subject requests.
- **ACL_Group**: A platform-defined group of users used to grant access to Data_Sources, folders, or Documents.
- **Audit_Log**: An append-only record of security-relevant and administrative events.
- **Secret_Store**: The component that stores credentials and keys encrypted and separate from application configuration.
- **Telemetry_Service**: The component that exposes metrics, traces, and logs for external observability tooling.
- **Cache_Service**: The component that stores reusable query results, embeddings, and answers.
- **Query_Router**: The component that selects a Generation_Model for a query based on query type and routing rules.
- **Knowledge_Graph**: A graph of entities and relationships extracted from Documents.
- **Agent_Service**: The component that executes multi-step search tasks such as multi-source search, document comparison, and report generation.
- **Index_Version**: An identifier of the Embedding_Model and chunking configuration used to build a set of vectors.

## Requirements

### Requirement 1: Search and Chat Interface [MVP]

**User Story:** As a User, I want to search and converse in natural language in one interface, so that I can find answers in enterprise content quickly.

#### Acceptance Criteria

1. THE Web_UI SHALL provide a search box that accepts natural language queries, exact phrases enclosed in double quotes, and filter expressions, with a query length of 1 to 2,000 characters.
2. WHEN a User submits a query of 1 to 2,000 characters, THE Web_UI SHALL display a chat-style conversation containing the User query and the generated answer, and SHALL show the first answer text within 3 seconds at the 95th percentile.
3. WHEN a User submits a follow-up question in an existing conversation, THE RAG_Service SHALL use up to the 10 most recent prior turns of that conversation as context for the answer.
4. WHILE an answer is being generated, THE Web_UI SHALL append answer text to the conversation as the Generation_Model produces it, with each text increment displayed within 500 milliseconds of receipt.
5. WHEN an answer is returned, THE Web_UI SHALL display a search result panel listing up to 20 retrieved Documents, each with title, source location, last modified date, and a text snippet of up to 300 characters.
6. WHEN an answer is returned, THE Web_UI SHALL display a citation panel that lists each Citation with Document name, location, and the cited Chunk text.
7. WHEN a User selects a Citation, THE Web_UI SHALL show the cited Chunk highlighted within the Document preview, or, IF a preview is unavailable for the Document, provide a link to the original Document.
8. WHEN a User requests a download, THE Web_UI SHALL export the current results and answer with Citations as a CSV file and a PDF file.
9. WHEN a User submits a query, THE Web_UI SHALL save the conversation to the User's history, and WHEN the User selects a saved conversation, THE Web_UI SHALL reopen it with all its turns, and WHEN the User confirms deletion of a conversation, THE Web_UI SHALL remove it from the history.
10. IF the API_Service is unreachable or does not respond within 30 seconds, THEN THE Web_UI SHALL display an error message stating that the service is unavailable, offer a retry action, and retain the submitted query text and the existing conversation.
11. IF a User submits an empty query, a query consisting only of whitespace, or a query longer than 2,000 characters, THEN THE Web_UI SHALL reject the submission, display an error message indicating the query length rule, and retain the entered text.
12. IF answer generation fails or is interrupted after streaming has started, THEN THE Web_UI SHALL keep the partial answer text displayed, mark the answer as incomplete, display an error message indicating the failure, and offer a retry action.

### Requirement 2: Model Selection in the User Interface [MVP]

**User Story:** As a User, I want to choose which language model answers my questions, so that I can match the model to my task.

#### Acceptance Criteria

1. WHEN the Web_UI loads the model list, THE Web_UI SHALL list every Generation_Model that is enabled and healthy and that the User's Role is permitted to use, and SHALL omit every other Generation_Model.
2. WHEN a User selects a Generation_Model, THE RAG_Service SHALL use that Generation_Model for every query the User submits in the same conversation after the selection, until the User selects a different Generation_Model.
3. WHEN an Admin enables, disables, or registers a Generation_Model, THE Web_UI SHALL update the model list to reflect the change within 30 seconds, without requiring the User to reload the page.
4. WHERE automatic routing is enabled, THE Web_UI SHALL offer an "Auto" option that delegates model selection to the Query_Router.
5. WHEN an answer is displayed, THE Web_UI SHALL show the name of the Generation_Model that produced the answer.
6. IF the Generation_Model selected by a User becomes disabled, unhealthy, or not permitted for the User's Role, THEN THE Web_UI SHALL remove it from the model list within 30 seconds, SHALL display a message indicating that the selected model is unavailable, and SHALL keep the conversation history unchanged.
7. IF the model list contains no Generation_Model that the User may select, THEN THE Web_UI SHALL display a message indicating that no models are available and SHALL disable query submission.
8. IF the Web_UI fails to retrieve the model list, THEN THE Web_UI SHALL display an error message indicating the failure, SHALL keep the last successfully loaded list, and SHALL retry every 30 seconds.

### Requirement 3: LLM Abstraction and Registration [MVP]

**User Story:** As an Admin, I want a model-agnostic layer to register and configure models, so that I can add new models without changing application code.

#### Acceptance Criteria

1. THE LLM_Manager SHALL expose one interface for text generation, streaming generation, embedding, and re-ranking, and the interface SHALL accept the same request parameters and return the same response structure for every Model_Provider.
2. WHEN an Admin registers a model with a Model_Provider endpoint, a model identifier (1 to 128 characters), a type (one of Generation_Model, embedding, or re-ranking), and parameters, THE LLM_Manager SHALL send a test request to the endpoint, and if the endpoint returns a valid response within 10 seconds, store the registration and confirm success to the Admin.
3. THE LLM_Manager SHALL store per-model configuration consisting of: context window size (1 to 2,000,000 tokens), maximum output tokens (1 to the context window size), temperature (0.0 to 2.0), system prompt template (0 to 10,000 characters), and allowed query types (zero or more of the query types defined in Requirement 6).
4. WHEN an Admin disables a Generation_Model, THE LLM_Manager SHALL reject new requests to that model within 5 seconds, route them to no other model unless a fallback is configured, return an error indicating the model is disabled, and allow in-flight requests to finish for up to 120 seconds before terminating them.
5. WHEN an Admin saves a changed Generation_Model configuration that passes validation, THE LLM_Manager SHALL apply the change to all requests started more than 5 seconds after the save, without restarting any Platform service, and requests already in flight SHALL continue with the previous configuration.
6. THE LLM_Manager SHALL support at least two distinct Model_Providers through the same interface, and no application component outside the LLM_Manager SHALL reference a specific Model_Provider by name or require provider-specific request parameters.
7. THE LLM_Manager SHALL be able to register and serve at least one model from each of the following families at MVP: Llama 3.x, Mistral, Qwen, DeepSeek, and Phi.
8. IF a model registration fails validation (including an unreachable endpoint, no response within 10 seconds, an invalid response, a duplicate model identifier for the same Model_Provider, or a parameter outside the ranges in criterion 3), THEN THE LLM_Manager SHALL reject the registration, store nothing, and return an error to the Admin that names the failed check and the reason for failure.
9. IF an Admin submits a configuration change that has a value outside the ranges in criterion 3, THEN THE LLM_Manager SHALL reject the change, keep the previous configuration in effect, and return an error to the Admin identifying the invalid field.
10. IF a request is sent to a model that is not registered, THEN THE LLM_Manager SHALL reject the request and return an error indicating the model was not found.

### Requirement 4: Model Health Monitoring and Failover [MVP]

**User Story:** As an Admin, I want to know the health of each model and have requests survive a model failure, so that users keep getting answers.

#### Acceptance Criteria

1. WHILE a model is enabled, THE LLM_Manager SHALL run a health check on that model every 30 seconds or less and record the result (pass or fail) with a timestamp.
2. IF a health check receives no successful response within 5 seconds, THEN THE LLM_Manager SHALL record that health check as failed.
3. WHEN a health check fails three consecutive times, THE LLM_Manager SHALL mark the model unhealthy and exclude the model from routing within 1 second of the third failure.
4. WHEN a previously unhealthy model passes two consecutive health checks, THE LLM_Manager SHALL mark the model healthy and include the model in routing within 1 second of the second pass.
5. IF the selected Generation_Model is unhealthy when a query arrives, THEN THE LLM_Manager SHALL route the query to the configured fallback model, and THE Web_UI SHALL display a notice to the User, before the answer is shown, that names the unhealthy model and the fallback model used.
6. IF the selected Generation_Model is unhealthy and the configured fallback model is also unhealthy or no fallback model is configured, THEN THE LLM_Manager SHALL treat the query as having no healthy Generation_Model available.
7. IF no healthy Generation_Model is available, THEN THE API_Service SHALL reject the query within 2 seconds with an error response indicating that no model is available, and THE Web_UI SHALL display that error to the User.
8. THE LLM_Manager SHALL record, for each model, request count, error rate (failed requests divided by total requests, as a percentage over the most recent 5 minutes), time to first token (milliseconds), tokens per second, and GPU memory in use (megabytes), and SHALL refresh these values at least every 30 seconds.

### Requirement 5: Model Benchmarking [Phase 2]

**User Story:** As an Admin, I want to benchmark models against my own queries, so that I can choose models using evidence.

#### Acceptance Criteria

1. WHEN an Admin starts a benchmark with a query set of 1 to 1,000 queries and a list of 1 to 10 models, THE LLM_Manager SHALL run every query in the query set against each listed model and record, for each query and model pair, latency in milliseconds, tokens per second, and an answer quality score from 0 to 100.
2. IF a benchmark is started with an empty query set, an empty model list, or a query set or model list that exceeds the limits in criterion 1, THEN THE LLM_Manager SHALL reject the request, SHALL NOT start a run, and SHALL return an error indicating which limit was violated.
3. IF a model fails to respond within 120 seconds or returns an error for a query, THEN THE LLM_Manager SHALL mark that query and model pair as failed, exclude it from the model's averages, and continue with the remaining queries and models.
4. THE LLM_Manager SHALL store each benchmark result with the model version, the query set version, and the run start timestamp, and SHALL retain the result until an Admin deletes it.
5. WHEN a benchmark completes, THE Web_UI SHALL display a side-by-side comparison of all benchmarked models showing, for each model, the mean latency, mean tokens per second, mean answer quality score, and the count of failed queries.
6. WHERE a reference answer set is provided, THE LLM_Manager SHALL compute answer correctness and citation accuracy for each answered query as a percentage from 0 to 100 against the reference answers.
7. IF a reference answer set is provided and a query in the query set has no matching reference answer, THEN THE LLM_Manager SHALL exclude that query from the correctness and citation accuracy calculations and SHALL report the number of excluded queries with the results.

### Requirement 6: Model Routing [Phase 2]

**User Story:** As an Admin, I want queries routed to the best model for the query type, so that reasoning tasks and simple tasks use suitable models.

#### Acceptance Criteria

1. WHEN a query is submitted, THE Query_Router SHALL classify the query into exactly one of the types: general question, reasoning or analysis, lightweight lookup, summarization, and comparison, within 500 milliseconds.
2. WHILE automatic routing is enabled, WHEN a query is classified, THE Query_Router SHALL select the Generation_Model mapped to the classified query type by the first enabled Admin-defined routing rule, in rule order, that matches that query type.
3. THE Web_UI SHALL allow an Admin to create, edit, reorder, and disable routing rules, including exactly one default rule that cannot be deleted, and SHALL apply saved changes to queries submitted after the save completes.
4. WHEN the Query_Router selects a model, THE Query_Router SHALL record the query type, selected model, and rule identifier in the request trace.
5. IF the Query_Router cannot classify a query within 500 milliseconds or returns no query type, THEN THE Query_Router SHALL use the default rule and SHALL record in the request trace that the default rule was applied because classification failed.
6. IF no enabled rule matches the classified query type, THEN THE Query_Router SHALL use the default rule.
7. IF the Generation_Model selected by a rule is unavailable, THEN THE Query_Router SHALL use the Generation_Model of the default rule and SHALL record the unavailable model and the fallback in the request trace.
8. WHILE automatic routing is disabled, THE Query_Router SHALL use the Generation_Model of the default rule for every query.

### Requirement 7: Data Source Configuration [MVP]

**User Story:** As an Admin, I want to configure data sources in the UI, so that I can connect enterprise content without editing files.

#### Acceptance Criteria

1. WHEN an Admin submits a create, edit, disable, or delete action for a Data_Source of a supported Connector type, THE Web_UI SHALL apply the action and display the updated Data_Source list within 5 seconds.
2. THE Platform SHALL support local folder (including shared directories mounted into the host), SMB/CIFS, NFS, and FTP/FTPS Connectors at MVP.
3. (Removed: cloud object storage Data_Sources are out of scope. The number is kept so that references to criteria 4 to 7 stay valid.)
4. WHEN an Admin requests a connection test, THE Connector SHALL attempt to connect with the supplied settings and, within 30 seconds, report either success or a failure reason from this set: host unreachable, authentication rejected, path not found, or timeout.
5. WHEN an Admin requests access validation, THE Connector SHALL attempt to list the configured path and read at least one file in it, and within 30 seconds report pass or fail separately for the list and read operations.
6. WHEN an Admin saves Data_Source credentials, THE Secret_Store SHALL store the credentials encrypted, and THE Web_UI SHALL display each saved credential value as a fixed-length mask of 8 characters that does not reveal the original value or its length.
7. THE Web_UI SHALL allow an Admin to set a scan schedule for each Data_Source using a cron expression or an interval between 1 minute and 30 days.
8. THE Web_UI SHALL allow an Admin to set up to 100 include path patterns, up to 100 exclude path patterns, and a file type allow-list of up to 100 extensions for each Data_Source, where an exclude pattern match takes precedence over an include pattern match.
9. THE Platform SHALL define a Connector interface so that a new Connector type can be added without modifying the Ingestion_Pipeline, Search_Service, or RAG_Service.
10. IF a Data_Source becomes unreachable during a scan, THEN THE Sync_Service SHALL stop the scan for that Data_Source, retain all existing Index entries for it without deletion or modification, record a failure entry containing the Data_Source identifier, timestamp, and failure reason, and display the Data_Source status as failed in the Web_UI.
11. IF an Admin submits a Data_Source with a missing required field, an invalid scan schedule expression, or an invalid path pattern, THEN THE Web_UI SHALL reject the submission, display an error identifying each invalid field, and leave the previously saved configuration unchanged.
12. IF a connection test or access validation does not complete within 30 seconds, THEN THE Connector SHALL cancel the attempt and THE Web_UI SHALL display a timeout failure.

### Requirement 8: Document Ingestion [MVP]

**User Story:** As an Admin, I want documents of common formats ingested with their metadata, so that content is searchable with useful context.

#### Acceptance Criteria

1. WHEN a file of type PDF, DOCX, TXT, CSV, XLSX, PPTX, Markdown, or JSON is submitted for ingestion, THE Ingestion_Pipeline SHALL extract the text content of the file.
2. WHEN a Document is ingested, THE Ingestion_Pipeline SHALL store the file name, path, last modified time, owner, source location, tags, content hash, and version for that Document. The file name and path SHALL each be at most 1,024 characters. A tag SHALL be at most 64 characters, and a Document SHALL have at most 50 tags.
3. WHEN a Document is discovered, THE Ingestion_Pipeline SHALL extract text, split the text into Chunks, generate embeddings, store vectors and metadata in the Vector_Store, and update the keyword index. IF any of these steps fails, THEN THE Ingestion_Pipeline SHALL leave no partial Chunks for that Document in the Vector_Store or the keyword index.
4. WHERE the source format provides page number, heading path, or sheet name, THE Ingestion_Pipeline SHALL store that value on each Chunk derived from that location.
5. WHERE an Admin configures a chunking strategy for a Data_Source, THE Ingestion_Pipeline SHALL apply the configured target chunk size and overlap to that Data_Source. THE Ingestion_Pipeline SHALL accept a target chunk size of 100 to 8,000 tokens and an overlap of 0 to 50 percent of the target chunk size. IF the configured values are outside these ranges, THEN THE Platform SHALL reject the configuration and keep the previous values.
6. THE Ingestion_Pipeline SHALL attach to each Chunk the Index_Version, Document identifier, and access-control metadata of the parent Document.
7. IF text extraction fails for a Document, THEN THE Ingestion_Pipeline SHALL mark the Ingestion_Job as failed, record the error reason and file identifier, make them visible to the Admin in the Web_UI, and continue with the remaining Documents within 5 seconds of the failure.
8. IF an Ingestion_Job fails with a transient error, THEN THE Ingestion_Pipeline SHALL retry the Ingestion_Job up to 3 times, with delays of 5, 25, and 125 seconds between attempts. IF the third retry fails, THEN THE Ingestion_Pipeline SHALL mark the Ingestion_Job as failed and record the error reason.
9. WHEN a Document exceeds the configured maximum file size, THE Ingestion_Pipeline SHALL skip the Document, record the file identifier, the file size, and the reason "size limit exceeded", and continue with the remaining Documents. The maximum file size SHALL be configurable from 1 MB to 500 MB.
10. WHEN a Document version that is already indexed is processed again, THE Ingestion_Pipeline SHALL leave the Index state unchanged, with no duplicate Chunks and the same Chunk count, Chunk content, and metadata.
11. WHERE an Admin has configured tags on a Data_Source, THE Ingestion_Pipeline SHALL apply all of the configured tags to every Document from that Data_Source.
12. WHEN an Admin selects a failed Ingestion_Job in the Web_UI and chooses retry, THE Platform SHALL start a new attempt of the Ingestion_Job within 5 seconds and show the job status as running.
13. WHEN a file is uploaded or discovered, THE Ingestion_Pipeline SHALL scan the file for malware and unsupported content types before extraction. IF the scan detects malware, or the scan cannot complete within 60 seconds, THEN THE Ingestion_Pipeline SHALL quarantine the file, skip extraction, record the file identifier and reason, and continue with the remaining Documents. IF the file has an unsupported content type (including executables), THEN THE Ingestion_Pipeline SHALL not extract or quarantine it, SHALL mark the Document as skipped with a reason that names the unsupported content type, and SHALL continue with the remaining Documents.

### Requirement 9: Embedding Model and Index Versioning [MVP]

**User Story:** As an Admin, I want to change embedding models safely, so that search quality never degrades from mixed vector spaces.

#### Acceptance Criteria

1. WHEN the Platform stores a vector, THE Platform SHALL tag the vector with exactly one Index_Version, the Index_Version of the Embedding_Model that created it.
2. WHEN a search query is received, THE Search_Service SHALL generate the query embedding with the Embedding_Model of the active Index_Version and SHALL return results only from vectors tagged with that Index_Version.
3. WHEN an Admin selects a new Embedding_Model, THE Platform SHALL create a new pending Index_Version, build it in the background, and continue serving queries from the current active Index_Version without interruption. Query availability SHALL NOT drop below its level before the selection.
4. WHEN the pending Index_Version contains vectors for 100% of active Documents, THE Platform SHALL mark it as ready for activation and allow an Admin to activate it.
5. WHEN an Admin activates a ready Index_Version, THE Platform SHALL make it the sole Index_Version used by the Search_Service. The change SHALL take effect within 5 seconds, and queries already in progress SHALL complete against the previous Index_Version.
6. WHEN an Admin activates a new Index_Version, THE Platform SHALL retain the previous Index_Version for rollback for a retention period configurable from 1 to 90 days, with a default of 7 days.
7. WHEN an Admin requests rollback during the retention period, THE Platform SHALL reactivate the retained Index_Version within 5 seconds.
8. WHILE an Index_Version is pending, THE Web_UI SHALL display re-index progress as the percentage of active Documents processed, as a whole number from 0 to 100. The display SHALL refresh at least every 10 seconds.
9. IF an Admin attempts to activate an Index_Version whose coverage is below 100% of active Documents, THEN THE Platform SHALL reject the activation, keep the current active Index_Version unchanged, and show an error message indicating that coverage is incomplete.
10. IF building a pending Index_Version fails, THEN THE Platform SHALL keep the current active Index_Version serving queries, mark the pending Index_Version as failed, and notify the Admin in the Web_UI with an error message indicating the failure.
11. THE Platform SHALL support an Embedding_Model that handles both English and multilingual text.

### Requirement 10: Pluggable Vector Store [MVP]

**User Story:** As a Platform engineer, I want a vector store abstraction, so that storage can change without rewriting search logic.

#### Acceptance Criteria

1. THE Platform SHALL access the Vector_Store only through the Vector_Store_Adapter, with zero direct Vector_Store client calls outside the Vector_Store_Adapter implementations.
2. THE Vector_Store_Adapter SHALL provide operations to upsert, delete, query by vector, query by filter, and report collection statistics, where collection statistics include the Chunk count and the embedding dimension.
3. THE Vector_Store SHALL store for each Chunk the embedding, metadata, Document reference, and access-control metadata.
4. THE Platform SHALL provide a conformance test suite that every Vector_Store_Adapter implementation passes with 100% of test cases before the implementation is enabled for use.
5. THE Platform SHALL ship one Vector_Store_Adapter implementation at MVP and document the design rationale for the selected default, including at least the selection criteria and the alternatives considered.
6. THE Platform SHALL support Qdrant, Chroma, Milvus, Weaviate, and PgVector through the Vector_Store_Adapter by the end of Phase 2.
7. WHEN the Vector_Store reports a failure during a query, THE Search_Service SHALL return an error to the API_Service within 5 seconds and record the failure.
8. IF an upsert or delete operation fails or does not complete within 30 seconds, THEN THE Vector_Store_Adapter SHALL return an error indicating the failed operation to the caller and leave the previously stored Chunks unchanged.
9. IF an upsert supplies an embedding whose dimension differs from the collection's embedding dimension, THEN THE Vector_Store_Adapter SHALL reject the upsert with an error indicating a dimension mismatch and store none of the Chunks in that request.
10. WHEN a query by vector specifies a top-k value from 1 to 100, THE Vector_Store_Adapter SHALL return at most k Chunks ordered by descending similarity score, or an empty result if no Chunk matches.

### Requirement 11: Hybrid Search [MVP]

**User Story:** As a User, I want search that combines meaning, keywords, and filters, so that I can find both conceptual matches and exact terms.

#### Acceptance Criteria

1. WHEN a User submits a query of 1 to 1,000 characters, THE Search_Service SHALL retrieve up to 100 candidate Chunks using semantic vector similarity and up to 100 candidate Chunks using BM25 keyword matching, and merge the results into one ranked list with duplicate Chunks removed.
2. WHEN a query contains an exact phrase in double quotes, THE Search_Service SHALL return only Chunks that contain the exact phrase, matched case-insensitively, for that portion of the query.
3. THE Search_Service SHALL support filtering by Data_Source, file type, last modified date range (inclusive start and end dates), owner, and tags, and SHALL combine multiple filters using logical AND.
4. WHEN a User applies filters, THE Search_Service SHALL apply the filters before ranking so that 100% of returned results satisfy all applied filters.
5. WHEN the merged candidate list is produced, THE Search_Service SHALL apply the Reranker_Model to the merged candidate list and return the top 10 Chunks ordered by descending reranker score.
6. WHILE the corpus contains up to 1 million Documents and up to 100 concurrent users are submitting queries, THE Search_Service SHALL return the top 10 results within 1.5 seconds at the 95th percentile, excluding answer generation.
7. IF a query returns no results, THEN THE Web_UI SHALL display a message stating that no results were found and suggest broadening the query or filters.
8. IF a query is empty, exceeds 1,000 characters, or contains an unmatched double quote, THEN THE Search_Service SHALL reject the query, return an error indicating which validation rule failed, and leave the User's current results and applied filters unchanged.
9. IF the Reranker_Model is unavailable or does not respond within 2 seconds, THEN THE Search_Service SHALL return the top 10 Chunks from the merged list in merged-rank order and indicate in the response that reranking was not applied.

### Requirement 12: Grounded Answer Generation with Citations [MVP]

**User Story:** As a User, I want answers grounded in my organization's documents with verifiable citations, so that I can trust and verify what I read.

#### Acceptance Criteria

1. WHEN a query is submitted, THE RAG_Service SHALL execute the sequence of retrieval, re-ranking, context assembly, generation with the selected Generation_Model, and Citation generation, in that order.
2. THE RAG_Service SHALL assemble context from Chunks in descending re-ranking score order, adding Chunks until the next Chunk would exceed the context window of the selected Generation_Model minus the tokens reserved for the system prompt, conversation history, and a maximum output of 2,000 tokens.
3. THE RAG_Service SHALL instruct the Generation_Model to answer only from the supplied context.
4. WHEN the RAG_Service completes generation, THE RAG_Service SHALL attach to each factual statement in the answer at least one Citation that identifies the supporting Document and Chunk.
5. WHEN the RAG_Service completes generation, THE RAG_Service SHALL remove each Citation that does not reference a Chunk in the supplied context and SHALL flag the affected statement as unsupported in the response.
6. IF the retrieved context contains no Chunk with a re-ranking score at or above the configured relevance threshold, THEN THE RAG_Service SHALL respond with a message stating that the information was not found in the accessible documents, return zero Citations, and not invoke the Generation_Model.
7. WHEN a query requires information from several Documents, THE RAG_Service SHALL include in the context at least one Chunk from each Document whose Chunk meets the relevance threshold, up to a maximum of 10 Documents, and SHALL cite each Document used in the answer.
8. THE RAG_Service SHALL compute a Confidence_Score for each answer as a value from 0 to 100, derived from the retrieval relevance scores and the proportion of answer statements supported by Citations, and SHALL return 0 when the answer has no Citations.
9. THE Web_UI SHALL display the Confidence_Score next to each answer with a visible label stating that the value is an estimate.
10. THE RAG_Service SHALL remove from the context before generation any Chunk that is identical to, or has a text similarity of 0.95 or higher with, a higher-ranked Chunk.
11. WHILE 20 concurrent generation requests are active on the MVP reference hardware, THE RAG_Service SHALL return the first token within 3 seconds or less for at least 95% of requests.
12. WHEN a User submits feedback (helpful or not helpful, with an optional comment of up to 2,000 characters) on an answer, THE Platform SHALL store the feedback linked to the query, answer, and model, and SHALL confirm to the User that the feedback was saved.
13. IF the Generation_Model fails or does not respond within 60 seconds, THEN THE RAG_Service SHALL stop the request, return an error indicating that the answer could not be generated, and not store a partial answer.

### Requirement 13: Retrieval Quality Evaluation [MVP]

**User Story:** As a Platform engineer, I want measurable retrieval and answer quality, so that changes to models and chunking are evidence-based.

#### Acceptance Criteria

1. WHEN an Admin starts an evaluation run against a labeled query set containing 1 to 10,000 queries, THE Platform SHALL compute and report recall at 10, mean reciprocal rank, citation accuracy, and answer groundedness, each as a value from 0.0 to 1.0 with 3 decimal places, for the whole run and per query.
2. IF the labeled query set is empty, exceeds 10,000 queries, or contains a query with no labeled relevant document, THEN THE Platform SHALL reject the run before execution, identify the offending queries or the violated limit in an error indication, and leave existing evaluation results unchanged.
3. WHEN an Admin changes the Embedding_Model, Reranker_Model, or chunking configuration, THE Platform SHALL allow the Admin to run the evaluation harness against the changed configuration before activating it, without altering the currently active configuration.
4. IF an evaluation run fails or is cancelled before all queries are scored, THEN THE Platform SHALL mark the run as failed, report the number of queries scored and the cause of failure, and not store partial metrics as a completed result.
5. WHEN an evaluation run completes, THE Platform SHALL store the results together with the Embedding_Model, Reranker_Model, and chunking configuration identifiers, the labeled query set identifier, and the run start and end timestamps, and retain them until an Admin deletes them.

### Requirement 14: Automatic Index Synchronization [MVP]

**User Story:** As an Admin, I want the index to stay in sync with the data sources automatically, so that users never search stale or deleted content.

#### Acceptance Criteria

1. THE Sync_Service SHALL detect new, modified, and deleted Documents in each Data_Source using scheduled scans, and, WHERE the Connector supports event notifications, using event notifications as well.
2. WHEN a scheduled scan runs, THE Sync_Service SHALL compare Data_Source content against the Index using modification time, size, and content hash, and SHALL enqueue one Ingestion_Job for each new or modified Document.
3. WHEN a Document is detected as deleted, THE Sync_Service SHALL remove all of the Document's Chunks from the Vector_Store and the keyword index within one scan interval plus 5 minutes (event-enabled: 5 minutes at the 95th percentile).
4. WHEN a Document is detected as modified, THE Sync_Service SHALL replace the Document's Chunks so that zero Chunks from the previous version remain in the Index after the update completes.
5. IF replacing the Chunks of a modified Document fails, THEN THE Sync_Service SHALL retain the previous version's Chunks, mark the Ingestion_Job as failed with an error indication of the cause, and retry the job up to 3 times at intervals of at least 60 seconds.
6. WHEN a Connector event notification is received, THE Sync_Service SHALL enqueue the corresponding Ingestion_Job within 60 seconds of receipt.
7. THE Sync_Service SHALL run a scheduled reconciliation scan for every Data_Source, including those with event notifications, at an Admin-configurable interval between 5 minutes and 24 hours, so that missed events are corrected.
8. WHEN a Document is created, modified, or deleted in an event-enabled Data_Source, THE Sync_Service SHALL reflect the change in search results within 5 minutes at the 95th percentile.
9. WHEN a Document is created, modified, or deleted in a scan-only Data_Source, THE Sync_Service SHALL reflect the change in search results within one scan interval plus 5 minutes at the 95th percentile.
10. WHEN duplicate or out-of-order events for the same Document are received, THE Sync_Service SHALL produce exactly one set of Chunks for the Document, reflecting the version with the latest modification time in the Data_Source, and zero duplicate Chunks.
11. WHILE a Data_Source is displayed, THE Web_UI SHALL show the last successful scan time, the count of indexed Documents, the count of pending jobs, and the count of failed jobs, and SHALL update these values within 30 seconds of a change.
12. WHEN an Admin requests a manual sync for a Data_Source, THE Sync_Service SHALL start a scan within 30 seconds.
13. IF an Admin requests a manual sync for a Data_Source while a scan of that Data_Source is already running, THEN THE Sync_Service SHALL reject the request without starting a second scan and SHALL return an indication that a scan is already in progress.
14. WHERE a Data_Source is an FTP/FTPS server or an SMB/CIFS or NFS share that does not deliver change notifications, THE Sync_Service SHALL detect changes using scheduled scans only.
15. WHERE a Data_Source is a local folder on a file system that supports change notifications, THE Sync_Service SHALL use file system change notifications.
16. WHEN an Admin requests a consistency check for a Data_Source, THE Sync_Service SHALL report the Documents present in the Data_Source but missing from the Index and the Documents present in the Index but missing from the Data_Source, and SHALL leave the Index unchanged.
17. IF a scheduled scan cannot complete because the Data_Source is unreachable, THEN THE Sync_Service SHALL leave the existing Index content unchanged, SHALL NOT treat unlisted Documents as deleted, SHALL retain the previous last successful scan time, and SHALL record a failed scan indicated in the Web_UI.

### Requirement 15: Authentication [MVP]

**User Story:** As a User, I want to sign in with my corporate identity, so that access is secure and convenient.

#### Acceptance Criteria

1. WHEN a User initiates sign-in with Microsoft Entra ID using a standards-based federated sign-in protocol and the identity provider returns a valid assertion, THE Auth_Service SHALL authenticate the User and establish a session within 5 seconds of receiving the assertion.
2. THE Auth_Service SHALL support local user accounts with salted, hashed passwords for bootstrap and break-glass access, and SHALL reject passwords shorter than 12 characters or longer than 128 characters when a local password is set.
3. WHERE LDAP or Active Directory is configured, THE Auth_Service SHALL authenticate users against the directory within 10 seconds per attempt.
4. WHEN a User signs in successfully, THE Auth_Service SHALL issue a session token with a configurable lifetime between 5 minutes and 24 hours, defaulting to 8 hours.
5. IF authentication fails 5 consecutive times for one account within 15 minutes, THEN THE Auth_Service SHALL reject further sign-in attempts for that account for 15 minutes, indicate to the caller that the account is locked, and record the event in the Audit_Log.
6. WHERE multi-factor authentication is enabled for local accounts, THE Auth_Service SHALL require a second factor at sign-in and SHALL NOT issue a session token until the second factor is verified.
7. WHEN a session token expires or is revoked, THE API_Service SHALL reject requests that use the token with an unauthenticated error, and THE Web_UI SHALL redirect the User to sign in within 2 seconds of receiving the rejection.
8. WHEN a User signs in successfully, THE Auth_Service SHALL map the identity provider group claims to Platform Roles and ACL_Groups, and SHALL assign no Platform Roles or ACL_Groups for claims that have no configured mapping.
9. IF the identity provider or directory is unreachable or returns an invalid assertion, THEN THE Auth_Service SHALL deny sign-in, indicate to the User that authentication could not be completed, issue no session token, and record the failure in the Audit_Log.

### Requirement 16: Role-Based Access Control [MVP]

**User Story:** As a Data_Security officer, I want role-based permissions, so that each person can perform only the actions their role allows.

#### Acceptance Criteria

1. WHEN the API_Service receives a request, THE Authorization_Service SHALL evaluate the request against the Roles User, Power_User, Admin, and Data_Security assigned to the requesting account and return an allow or deny decision within 100 milliseconds at the 95th percentile.
2. WHERE a request is made by a User, THE Authorization_Service SHALL permit searching, chatting, viewing Citations, and downloading only those results the User is authorized to see under the access policies in force.
3. WHERE a request is made by a Power_User, THE Authorization_Service SHALL permit all actions permitted to a User, viewing search diagnostics, and creating, editing, and deleting saved searches.
4. WHERE a request is made by an Admin, THE Authorization_Service SHALL permit creating, editing, and deleting Data_Sources, configuring models, changing system settings, and assigning or removing Roles for accounts.
5. WHERE a request is made by a Data_Security user, THE Authorization_Service SHALL permit creating, editing, and deleting access policies, reading the Audit_Log, and processing data subject requests.
6. IF a request is for an action that is not explicitly granted to any of the requesting account's Roles, THEN THE Authorization_Service SHALL deny the request.
7. IF the Authorization_Service denies a request, THEN THE API_Service SHALL return a forbidden response, perform no part of the requested action, and record an Audit_Log entry containing the account identifier, the requested action, and the time of the denial, within 5 seconds of the denial.
8. IF a request is made by an account with no assigned Role, or the Authorization_Service cannot determine the account's Roles, THEN THE Authorization_Service SHALL deny the request and THE API_Service SHALL handle it as in criterion 7.
9. IF a role assignment would give one account both the Admin Role and the Data_Security Role, THEN THE Authorization_Service SHALL reject the assignment, leave the account's existing Roles unchanged, and return an error indicating that the Roles are mutually exclusive.

### Requirement 17: Document-Level Access Control in Search [MVP]

**User Story:** As a Data_Security officer, I want users to see only documents they are authorized to access, so that search never leaks restricted content.

#### Acceptance Criteria

1. THE Platform SHALL assign to every Document an access-control list of one or more ACL_Groups (maximum 100 ACL_Groups per Document) derived from the Data_Source, folder, or Document-level assignments, where a Document-level assignment overrides a folder assignment and a folder assignment overrides a Data_Source assignment.
2. WHEN a query is executed, THE Search_Service SHALL apply the requesting user's ACL_Group memberships as a filter during retrieval so that Chunks from Documents whose ACL contains none of the user's ACL_Groups are never retrieved.
3. WHEN the RAG_Service builds the context for the Generation_Model, THE RAG_Service SHALL include only Chunks from Documents whose ACL contains at least one of the requesting user's ACL_Groups.
4. WHEN the Web_UI displays search results or an answer, THE Web_UI SHALL show Citations, snippets, and result counts derived only from Documents whose ACL contains at least one of the requesting user's ACL_Groups.
5. WHEN an Admin or Data_Security user changes an ACL assignment, THE Platform SHALL apply the change to search results within 60 seconds of the change being saved.
6. IF the access-control metadata for a Document is missing or contains zero ACL_Groups, THEN THE Search_Service SHALL exclude the Document from all results for all users, including Admins.
7. WHEN a user's group membership changes in the identity provider, THE Authorization_Service SHALL apply the change on the user's next sign-in or within 15 minutes of the change, whichever occurs first.
8. THE Platform SHALL serve a cached answer or cached query result only to a user whose ACL_Group memberships include every ACL_Group required by each Document that contributed to the cached content.
9. WHEN an Admin opens the Web_UI access-control settings or the Data_Source configuration page, THE Web_UI SHALL display a notice stating that MVP access control is platform-defined and does not mirror native source permissions.
10. IF the Authorization_Service cannot resolve the requesting user's ACL_Group memberships during a query, THEN THE Search_Service SHALL return zero results and THE Web_UI SHALL display an error message indicating that authorization could not be verified.

### Requirement 18: Source ACL Mirroring [Phase 2]

**User Story:** As a Data_Security officer, I want the platform to honor native source permissions, so that permissions do not drift from the source of truth.

#### Acceptance Criteria

1. WHERE a Connector exposes native permissions, WHEN the Connector ingests a Document, THE Connector SHALL read all native principals (users and groups) with read access to the Document and map each one to a Platform principal.
2. WHEN a native permission changes in a Data_Source, THE Sync_Service SHALL update the Document's access-control metadata in the Index within 15 minutes of the change being committed in the Data_Source.
3. IF a native principal cannot be mapped to a Platform principal, THEN THE Sync_Service SHALL exclude that principal from the Document's access-control metadata, SHALL record the unmapped principal (identifier, Document, Data_Source, and timestamp) in an audit record visible to Admins, and SHALL continue mapping the remaining principals.
4. IF a Document has no mapped principals after mapping completes, THEN THE Sync_Service SHALL deny access to the Document for all users except those listed in an Admin-defined exception for that Document.
5. IF reading native permissions for a Document fails, or a permission update is not applied within 15 minutes, THEN THE Sync_Service SHALL deny access to the Document for all users except those listed in an Admin-defined exception, SHALL raise an alert to Admins within 5 minutes of detecting the failure, and SHALL retry the read up to 5 times at intervals of 1 to 5 minutes before marking the Document as permission-sync failed.

### Requirement 19: Encryption and Secrets Management [MVP]

**User Story:** As a Data_Security officer, I want data encrypted and secrets protected, so that a storage or network compromise does not expose enterprise content.

#### Acceptance Criteria

1. THE Platform SHALL encrypt all network traffic between the Web_UI and the API_Service using TLS 1.2 or later.
2. THE Platform SHALL encrypt all network traffic between Platform services, and between Platform services and external stores, using TLS 1.2 or later.
3. IF a connection attempt negotiates a protocol older than TLS 1.2 or uses no encryption, THEN THE Platform SHALL refuse the connection, SHALL transmit no application data over it, and SHALL record a failure event in the Audit_Log that identifies the source and destination services.
4. THE Platform SHALL encrypt data at rest in the Vector_Store, the relational database, object storage, and backups using AES-256 or an algorithm of equal or greater strength.
5. THE Secret_Store SHALL hold all Data_Source credentials, API keys, and encryption keys, and THE Platform SHALL NOT write secret values to logs, Audit_Log entries, or error messages.
6. WHEN an administrator rotates a secret in the Secret_Store, THE Platform SHALL start using the new value for new connections within 60 seconds, without restarting any Platform service and without failing any in-flight request.
7. IF a secret rotation fails or the Secret_Store is unreachable, THEN THE Platform SHALL keep using the previous secret value, SHALL return an error to the administrator indicating that rotation failed, and SHALL record the failure in the Audit_Log without including the secret value.
8. WHERE the offline configuration profile is enabled, THE Platform SHALL block 100% of outbound network connections initiated by model-serving components to destinations outside the Platform deployment boundary, and SHALL record each blocked attempt in the Audit_Log.

### Requirement 20: Audit Logging [MVP]

**User Story:** As a Data_Security officer, I want a complete audit trail, so that I can investigate incidents and demonstrate compliance.

#### Acceptance Criteria

1. WHEN a sign-in, failed sign-in, search query, document view, document download, administrative change, Role change, ACL change, or permission denial occurs, THE Audit_Log SHALL record one entry for that event within 5 seconds of the event.
2. THE Audit_Log SHALL record for each entry the timestamp in UTC with millisecond precision, user identifier, action, target, outcome (success or failure), and client address.
3. IF a failed sign-in occurs for an unrecognized user identifier, THEN THE Audit_Log SHALL record the identifier as submitted, truncated to a maximum of 256 characters, and SHALL record the outcome as failure.
4. THE Platform SHALL prevent any Role from modifying or deleting Audit_Log entries through the Web_UI or API_Service, and SHALL reject any such attempt with an error indication and leave the entry unchanged.
5. IF an attempt to modify or delete an Audit_Log entry is rejected, THEN THE Audit_Log SHALL record a permission denial entry for that attempt.
6. IF an Audit_Log entry cannot be written, THEN THE Platform SHALL fail the audited action with an error indication to the user and SHALL leave the system state unchanged by that action.
7. WHEN a Data_Security user submits a search or filter request on the Audit_Log, THE Web_UI SHALL return matching entries within 5 seconds for result sets of up to 1,000,000 entries, filterable by time range, user identifier, action, target, outcome, and client address, and SHALL display no more than 100 entries per page.
8. WHEN a Data_Security user requests an export of the Audit_Log, THE Web_UI SHALL produce a file containing all entries matching the current filter, up to 1,000,000 entries, and SHALL indicate an error if the result exceeds that limit.
9. IF a user without the Data_Security Role requests to search, filter, or export the Audit_Log, THEN THE Platform SHALL deny the request with an error indication and SHALL record a permission denial entry.
10. THE Platform SHALL retain Audit_Log entries for a configurable period of 1 to 3,650 days with a default of 365 days, and SHALL NOT delete any entry before its retention period has elapsed.
11. WHERE query text recording is disabled by policy, THE Audit_Log SHALL record a hash of the query text in place of the text.

### Requirement 21: Privacy and Governance [MVP]

**User Story:** As a Data_Security officer, I want privacy and governance controls, so that the platform supports GDPR and SOC 2 obligations.

#### Acceptance Criteria

1. WHEN a Data_Security user submits a data subject deletion request for a user, THE Platform SHALL delete all of that user's conversation history, feedback, and saved searches within 30 days of submission and record the request identifier, the subject user identifier, the deleted data categories, and the completion timestamp in the Audit_Log.
2. IF a data subject deletion request is not completed within 30 days of submission, THEN THE Platform SHALL mark the request as failed, record the failure and the data categories not yet deleted in the Audit_Log, and notify the submitting Data_Security user.
3. WHEN a Data_Security user submits a data subject access request for a user, THE Platform SHALL produce an export of the personal data the Platform stores about that user (conversation history, feedback, saved searches, and profile attributes) as a JSON file within 24 hours, make it available to the submitting Data_Security user, and record the request in the Audit_Log.
4. IF a deletion or access request names a user identifier that does not exist in the Platform, THEN THE Platform SHALL reject the request with an error indicating the user was not found, create no export, and record the rejected request in the Audit_Log.
5. THE Platform SHALL allow a Data_Security user to configure a retention period for conversation history of 1 to 3,650 days, and WHEN the daily deletion job runs at 00:00 UTC, THE Platform SHALL delete all conversation history older than the configured retention period.
6. IF a Data_Security user submits a retention period outside 1 to 3,650 days, THEN THE Platform SHALL reject the change with an error indicating the allowed range and keep the previously configured value.
7. THE Platform SHALL allow a Data_Security user to define exclusion policies that exclude Documents from indexing by path pattern, with a maximum of 1,000 policies per tenant.
8. WHEN a Document is excluded by policy after indexing, THE Sync_Service SHALL remove all of the Document's Chunks from the Index within 15 minutes of the policy being saved, and subsequent searches SHALL NOT return those Chunks.
9. THE Platform SHALL allow a Data_Security user to configure sensitive content patterns, including national identifiers and payment card numbers, with a maximum of 100 patterns per tenant, and WHEN a Chunk matches a configured pattern, THE Platform SHALL mark the Chunk as restricted to the ACL_Groups designated for that pattern within 15 minutes of indexing the Chunk.
10. IF a Data_Security user saves a sensitive content pattern that is invalid or has no designated ACL_Group, THEN THE Platform SHALL reject the pattern with an error indicating the invalid field and leave existing patterns unchanged.

### Requirement 22: Observability [MVP]

**User Story:** As an Admin, I want metrics, traces, and logs for every part of the platform, so that I can detect and diagnose problems.

#### Acceptance Criteria

1. THE Telemetry_Service SHALL expose metrics in Prometheus format for search latency (p50, p95, p99), query volume, error rate, indexing throughput, indexing queue depth, failed Ingestion_Jobs, and Index freshness (seconds since the last successful index update), with each metric reflecting events no more than 30 seconds old.
2. THE Telemetry_Service SHALL expose, for each model, the metrics request count, latency (p50, p95, p99), tokens per second, time to first token, GPU utilization (0 to 100 percent), and GPU memory used in bytes, each labeled with the model name, with each metric reflecting events no more than 30 seconds old.
3. THE Telemetry_Service SHALL expose CPU utilization (0 to 100 percent), memory used in bytes, disk used in bytes, and network bytes sent and received for each Platform service, each labeled with the service name, with each metric reflecting events no more than 30 seconds old.
4. WHEN a query is processed, THE Platform SHALL emit one OpenTelemetry trace that contains a span for each of the API_Service, retrieval, re-ranking, and generation stages, and SHALL return the trace identifier in a response header.
5. IF a query fails in any stage, THEN THE Platform SHALL mark the span of the failed stage with an error status, still emit the trace, and still return the trace identifier in the response header.
6. THE Platform SHALL emit each log entry as a structured record that contains a timestamp, severity level, service name, and trace identifier (when one exists for the operation), and SHALL NOT include secrets, credentials, or Document content in any log entry.
7. THE Platform SHALL provide Grafana dashboards for search performance, ingestion status, model performance, and resource utilization, with each dashboard displaying the metrics defined in criteria 1 to 3 that belong to its subject and a selectable time range of 5 minutes to 30 days.
8. WHEN a metric breaches an alert rule condition for 5 consecutive minutes, THE Platform SHALL raise an alert for each of these conditions: a model is unhealthy (its health check fails for 3 consecutive checks), the ingestion failure rate exceeds an Admin-configurable threshold (0 to 100 percent, default 5 percent), search latency p95 exceeds its configured target, or Index freshness exceeds its configured target.
9. WHEN an Admin opens the Admin dashboard in the Web_UI, THE Web_UI SHALL display indexing status, the list of failed Ingestion_Jobs, and the health of each model (healthy or unhealthy), using data no more than 30 seconds old, and SHALL display the most recent 100 failed Ingestion_Jobs.
10. IF the Telemetry_Service cannot supply data to the Admin dashboard, THEN THE Web_UI SHALL display an error indication for the affected panel, keep the other panels displayed, and retry every 30 seconds.

### Requirement 23: Scalability and Performance [MVP]

**User Story:** As an Admin, I want the platform to scale with content and users, so that growth does not require redesign.

#### Acceptance Criteria

1. WHILE the Index contains between 0 and 1,000,000 Documents at MVP, THE Platform SHALL meet the latency targets in Requirements 11 and 12 at the percentiles defined in those requirements.
2. WHILE up to 100 authenticated users are concurrently active at MVP, each submitting a query at least once every 10 seconds, THE Platform SHALL meet the latency targets in Requirements 11 and 12 at the percentiles defined in those requirements, with a query error rate of 1% or less.
3. THE API_Service, ingestion workers, and Search_Service SHALL run as stateless processes that retain no request or session state in process memory between requests, so that any instance can serve any request.
4. WHEN an instance of the API_Service, an ingestion worker, or the Search_Service is added, THE Platform SHALL route work to the new instance within 60 seconds, and aggregate throughput SHALL increase by at least 70% of the single-instance throughput per added instance, up to 10 instances.
5. WHEN the ingestion queue depth exceeds a configurable threshold (default 1,000 queued jobs, range 1 to 1,000,000), THE Platform SHALL accept additional ingestion workers without restarting or interrupting any running worker, and each new worker SHALL begin processing queued jobs within 60 seconds of registration.
6. THE Platform SHALL limit the number of concurrent generation requests per Generation_Model to a configurable value (default 4, range 1 to 1,000), and SHALL queue requests above that limit in first-in-first-out order, up to a configurable maximum queue length (default 100, range 0 to 10,000).
7. IF a generation request's queue wait exceeds a configurable timeout (default 30 seconds, range 1 to 300 seconds) or the queue is at its maximum length, THEN THE API_Service SHALL reject the request with a busy response that states an estimated retry time in seconds, SHALL remove the request from the queue, and SHALL leave other queued requests unaffected.
8. IF a user's query request count exceeds the user's applicable rate limit within a configurable time window (default 60 queries per minute per user, range 1 to 10,000), THEN THE API_Service SHALL reject the excess requests with a rate-limit response that states the number of seconds until the next request is allowed, and SHALL continue to serve requests within the limit. THE Platform SHALL apply per-user and per-Role limits independently, and the stricter limit that applies to a request SHALL take effect.
9. IF an instance of the API_Service, an ingestion worker, or the Search_Service terminates unexpectedly, THEN THE Platform SHALL continue serving requests on the remaining instances, and SHALL return any ingestion job held by the terminated worker to the ingestion queue within 120 seconds so that no job is lost.
10. WHERE multiple GPU nodes are available, THE LLM_Manager SHALL distribute Generation_Model instances and generation requests across the nodes, so that no available node with spare capacity stays idle while another node has queued requests (Phase 2).
11. WHERE the Vector_Store is deployed on multiple nodes, THE Platform SHALL shard data across the nodes and keep a configurable replica count per shard (default 2, range 1 to 5), and SHALL continue serving queries when one node fails (Phase 2).
12. THE design document SHALL include a capacity model that states, for each of 1 million, 10 million, and 100 million Chunks, the required CPU cores, memory (GB), storage (GB), GPU count, and node count.

### Requirement 24: Caching [Phase 2]

**User Story:** As an Admin, I want caching of repeated work, so that latency and GPU cost drop for common queries.

#### Acceptance Criteria

1. WHERE caching is enabled, THE Cache_Service SHALL cache embeddings of query text, retrieval results, and generated answers, each with an independently configurable time-to-live between 1 second and 30 days, and SHALL expire each entry once its time-to-live has elapsed.
2. WHEN a Document in a cached result is modified or deleted, THE Cache_Service SHALL invalidate all cached entries that reference the Document within 5 seconds of the modification or deletion being committed.
3. WHEN an ACL change affects a cached entry, THE Cache_Service SHALL invalidate the affected entries within 5 seconds of the ACL change being committed.
4. THE Cache_Service SHALL key cached answers by normalized query, Generation_Model, Index_Version, and the access scope of the requesting user, where normalization trims leading and trailing whitespace, collapses consecutive whitespace to a single space, and converts text to lowercase.
5. WHEN a request matches a cached entry whose key differs in any key component from the request, THE Cache_Service SHALL treat the request as a cache miss and SHALL NOT return the cached entry.
6. IF the Cache_Service is unavailable or a cache read or write fails, THEN THE Cache_Service SHALL process the request as a cache miss without returning an error to the user, and SHALL record the failure in telemetry.
7. THE Telemetry_Service SHALL expose cache hit rate as a percentage from 0 to 100 and cache size as the number of entries and total bytes, each measured per cache type (query embeddings, retrieval results, generated answers) and refreshed at intervals of 60 seconds or less.

### Requirement 25: Deployment Topologies [MVP]

**User Story:** As a Platform engineer, I want to deploy the same platform in different environments, so that the platform fits both small and large organizations.

#### Acceptance Criteria

1. THE Platform SHALL be deployable on a single node, and WHEN deployment completes, all Platform services SHALL report ready within 10 minutes on a node with 16 vCPU and 64 GB RAM.
2. WHEN a Platform engineer runs one deployment command with one environment configuration file, THE Platform SHALL deploy all services using Docker Compose, and all services SHALL report ready within 10 minutes.
3. IF the environment configuration file is missing or lacks a required setting, THEN THE Platform SHALL abort the Docker Compose deployment before starting any service, and SHALL report an error that names each missing or invalid setting.
4. THE Platform SHALL provide Kubernetes deployment artifacts that support horizontal scaling, rolling updates, and GPU scheduling by the end of Phase 2.
5. THE Platform SHALL use the same container images, identified by identical image digests, across the single node, Docker Compose, and Kubernetes deployments.
6. THE design document SHALL include one architecture diagram for each of the single node, Docker Compose, and Kubernetes topologies, showing every service, data store, and network connection between them.
7. THE Platform SHALL expose a health endpoint and a readiness endpoint for each service, each returning a response within 2 seconds.
8. IF a service dependency is unavailable, THEN THE Platform SHALL report that service as not ready on its readiness endpoint within 30 seconds while its health endpoint continues to report the process as alive.
9. THE Platform SHALL support backup and restore of the relational database, Vector_Store, and object storage with a documented recovery time objective and recovery point objective for each, and a restore from backup SHALL return all three stores to a consistent state that passes a post-restore data verification check.
10. WHERE an air-gapped environment is required, THE Platform SHALL be installable from an offline bundle of container images and model files without any outbound network access, and SHALL verify the bundle's integrity before installation.
11. WHEN a rolling upgrade of stateless services runs in the Kubernetes topology, THE Platform SHALL keep at least one ready replica of each upgraded service, and SHALL return no more than 0.1% failed requests during the upgrade.

### Requirement 26: Platform Interfaces [MVP]

**User Story:** As a developer, I want a documented, versioned API, so that I can integrate the platform with other systems.

#### Acceptance Criteria

1. THE API_Service SHALL expose every Web_UI function through a versioned HTTP API, and SHALL publish a machine-readable specification that describes every endpoint, request parameter, response body, and error response of that API version.
2. WHEN an API client sends a request, THE API_Service SHALL authenticate the client with the same Auth_Service and apply the same Authorization_Service rules as the Web_UI.
3. IF an API client's credentials are missing, invalid, or expired, THEN THE API_Service SHALL reject the request without executing it and SHALL return an authentication error in the format defined in criterion 5.
4. WHEN an API client requests a generated answer with streaming enabled, THE API_Service SHALL deliver the answer incrementally, with the first portion sent within 5 seconds of the request being accepted and the end of the stream explicitly signaled to the client.
5. IF a request fails, THEN THE API_Service SHALL return an error containing an error code, a message, and a trace identifier, and the format SHALL be identical for every endpoint and every failure type.
6. IF a streaming response fails after the first portion has been sent, THEN THE API_Service SHALL terminate the stream with an error indication that includes the error code, message, and trace identifier from criterion 5.
7. WHEN an API change breaks backward compatibility, THE API_Service SHALL publish the change under a new version and SHALL keep the previous version available, with unchanged behavior, for at least one full release after the release that introduces the new version.

### Requirement 27: Administration Settings [MVP]

**User Story:** As an Admin, I want one settings area, so that I can manage the platform without command-line access.

#### Acceptance Criteria

1. THE Web_UI SHALL provide an admin settings page containing one section each for Data_Sources, models, Index_Versions, users and Roles, ACL_Groups, schedules, and retention settings.
2. WHEN an Admin saves a setting, THE Platform SHALL validate every submitted value against its type, allowed range, and required-field rules, and SHALL complete validation within 2 seconds before applying any change.
3. IF validation of a submitted setting fails, THEN THE Platform SHALL reject the entire save, leave all previously stored settings unchanged, and display an error indicating each invalid field and the reason it was rejected, while retaining the Admin's entered values in the form.
4. WHEN a setting change is applied, THE Platform SHALL record an Audit_Log entry within 5 seconds containing the Admin identity, the timestamp, the setting name, the previous value, and the new value.
5. THE Platform SHALL exclude secret values from Audit_Log entries and record only that the secret was changed, without the previous or new value.
6. IF an Audit_Log entry cannot be written for a setting change, THEN THE Platform SHALL roll back the setting change, leave the previous value in effect, and display an error to the Admin indicating the change was not saved.
7. THE Web_UI SHALL display and permit access to a settings section only for users whose Role is authorized for that section.
8. IF a user requests a settings section that the user's Role is not authorized for, THEN THE Platform SHALL deny the request, leave all settings unchanged, display an access-denied error, and record the denied attempt in the Audit_Log.

### Requirement 28: Knowledge Graph Layer [Phase 2]

**User Story:** As a User, I want answers that use relationships between entities, so that I can answer questions that span many documents.

#### Acceptance Criteria

1. WHERE the Knowledge_Graph is enabled, WHEN the Ingestion_Pipeline processes a Chunk, THE Ingestion_Pipeline SHALL extract entities and relationships from the Chunk and store each entity and relationship with a reference to the source Chunk and its Document.
2. WHERE the Knowledge_Graph is enabled, WHEN a Search_Service query is executed, THE Search_Service SHALL traverse the Knowledge_Graph up to 2 relationship hops from entities matched in the query, merge the traversal results with the hybrid search results, remove duplicate Chunks, and pass the merged set to re-ranking.
3. WHERE the Knowledge_Graph is enabled, IF Knowledge_Graph extraction fails for a Chunk, THEN THE Ingestion_Pipeline SHALL record the failure for the Chunk, retain the Chunk in the Index, and continue processing the remaining Chunks of the Document.
4. WHERE the Knowledge_Graph is enabled, IF graph traversal fails or does not respond within 2 seconds, THEN THE Search_Service SHALL return the hybrid search results without graph results and include an indication in the response that graph results were omitted.
5. WHERE the Knowledge_Graph is enabled, THE Knowledge_Graph SHALL apply the same access-control filtering as the Index, so that no entity, relationship, or Chunk reference derived from a Document the requesting User is not authorized to access is returned or used in traversal.
6. WHERE the Knowledge_Graph is enabled, WHEN a Document is deleted, THE Sync_Service SHALL remove all Knowledge_Graph entities and relationships derived solely from the Document within 5 minutes of the deletion being detected. Entities and relationships also derived from other Documents SHALL retain only the references to those other Documents.
7. WHERE the Knowledge_Graph is enabled, WHEN a Document is modified, THE Sync_Service SHALL replace the Knowledge_Graph entities and relationships derived from the previous version of the Document with those extracted from the new version within 5 minutes of the modification being detected.
8. THE design document SHALL state the benefits, costs, and trade-offs of the Knowledge_Graph and the measurable criteria for adopting the Knowledge_Graph.

### Requirement 29: Agentic Search [Phase 2]

**User Story:** As a Power_User, I want the platform to perform multi-step research tasks, so that I can compare documents and generate reports.

#### Acceptance Criteria

1. WHERE agentic search is enabled, WHEN a Power_User submits a task of 1 to 2,000 characters, THE Agent_Service SHALL decompose the task into an ordered list of steps and execute each step using the Search_Service and RAG_Service.
2. IF a task is empty, exceeds 2,000 characters, or cannot be decomposed into at least 1 step, THEN THE Agent_Service SHALL reject the task, return an error indicating the reason, and create no task record.
3. THE Agent_Service SHALL support multi-source search across 1 to 10 selected data sources, comparison of 2 to 10 documents, summarization of 1 document, and report generation.
4. WHEN a report is generated, THE Agent_Service SHALL include at least 1 Citation for every factual statement and SHALL provide export in PDF and DOCX formats.
5. IF a factual statement in a generated report has no supporting Citation, THEN THE Agent_Service SHALL omit that statement from the report and indicate the omission to the user.
6. THE Agent_Service SHALL apply the requesting user's access rights to every step, and SHALL exclude from results, reports, and Citations any document the user is not authorized to access.
7. THE Agent_Service SHALL limit each task to a configurable maximum number of steps (default 20, range 1 to 50) and a configurable maximum duration (default 300 seconds, range 10 to 1,800 seconds).
8. IF a task reaches its maximum number of steps or maximum duration, THEN THE Agent_Service SHALL stop execution, set the task status to "limit reached", return the partial results produced so far, and indicate which limit was reached.
9. WHILE an agent task is running, THE Web_UI SHALL display the current step number and description, updated within 2 seconds of each step change, and SHALL provide a cancel control.
10. WHEN a user cancels a running task, THE Agent_Service SHALL stop executing further steps within 5 seconds, set the task status to "cancelled", and retain the partial results produced so far.
11. IF a step fails, THEN THE Agent_Service SHALL stop the task, set the task status to "failed", retain the partial results, and return an error indicating the failed step.
12. THE Agent_Service SHALL record each step in the trace and the Audit_Log, including the step number, the step action, the requesting user, the start time, the end time, and the step outcome.

### Requirement 30: Cost and Resource Optimization [Phase 2]

**User Story:** As an Admin, I want efficient use of GPU resources, so that the platform runs on the smallest hardware that meets targets.

#### Acceptance Criteria

1. WHEN an Admin registers a model in a quantized format, THE LLM_Manager SHALL load the model in that format and store the quantization format identifier in the model registration, retrievable by the Admin after registration.
2. IF a model is registered in a quantization format that the LLM_Manager does not support, THEN THE LLM_Manager SHALL reject the registration, return an error to the Admin indicating the unsupported format, and leave the existing model registrations unchanged.
3. WHERE a model is marked as on-demand, THE LLM_Manager SHALL load the model when the first request for that model arrives while the model is unloaded, and SHALL unload the model after an idle period with no requests. The idle period SHALL be configurable from 60 to 86,400 seconds, with a default of 900 seconds.
4. IF a request arrives for an on-demand model that is unloaded and the load fails or does not complete within 300 seconds, THEN THE LLM_Manager SHALL fail the request with an error indicating the model could not be loaded, and the model SHALL remain unloaded.
5. WHILE concurrent generation or embedding requests for the same model are pending, THE Platform SHALL batch them with a configurable maximum batch size of 1 to 256 requests, and SHALL dispatch a partial batch no later than a configurable maximum wait of 5 to 1,000 milliseconds (default 50 milliseconds) after its first request was queued.
6. WHEN a model is loaded, THE Telemetry_Service SHALL report GPU utilization as a percentage from 0 to 100 and tokens generated per GPU hour for that model. THE Telemetry_Service SHALL refresh both values at intervals of no more than 60 seconds.
7. WHEN an Admin assigns a model to a specified set of GPUs, THE LLM_Manager SHALL load the model only on those GPUs. The assignment SHALL take effect within 60 seconds for a loaded model, or at the next load for an unloaded model.
8. IF an Admin assigns a model to a GPU that does not exist or lacks enough free memory to hold the model, THEN THE LLM_Manager SHALL reject the assignment, return an error to the Admin indicating the reason, and keep the model's previous assignment.

### Requirement 31: Future Capabilities [Future]

**User Story:** As a product owner, I want the architecture to leave room for later capabilities, so that adding them does not require redesign.

#### Acceptance Criteria

1. THE Ingestion_Pipeline SHALL define an extractor interface that accepts a document's source bytes and declared content type and returns extracted text or an error, so that OCR, image, audio, and video extractors can be added by registering a new extractor without changing the source code of any other component.
2. WHERE OCR is enabled, WHEN the Ingestion_Pipeline receives a scanned PDF or an image file, THE Ingestion_Pipeline SHALL extract text from the file through the OCR extractor and make the text available for indexing (Phase 2).
3. IF no registered extractor supports a document's content type, THEN THE Ingestion_Pipeline SHALL mark that document as skipped with a reason identifying the unsupported content type, and SHALL continue processing the remaining documents.
4. IF an extractor returns an error or does not complete within 300 seconds for a document, THEN THE Ingestion_Pipeline SHALL mark that document as failed with a reason identifying the extractor error or timeout, retain any previously indexed version of the document, and continue processing the remaining documents.
5. THE Platform SHALL define one extension point for each of the following: voice input, multilingual query and answer handling, fine-tuned custom models, automatic document summaries, and AI-generated knowledge base articles. Each extension point SHALL specify its input and output contract, and a conforming implementation SHALL be addable without changing the source code of existing components.
6. THE Connector interface SHALL accommodate SharePoint, OneDrive, Azure Blob, Google Drive, Confluence, Jira, ServiceNow, databases, and knowledge bases, so that adding a connector for any of them requires no change to the interface contract, meaning no added, removed, or re-typed operations.

### Requirement 32: Deliverable Architecture Artifacts [MVP]

**User Story:** As a stakeholder, I want complete architecture and planning documents before implementation, so that decisions are reviewed first.

#### Acceptance Criteria

1. THE design document SHALL include a system architecture description, a component diagram showing every named platform component and its connections to other components, one data flow diagram each for ingestion, search, and RAG, and technology recommendations in which each recommendation states at least one rationale and the requirement or constraint it satisfies.
2. THE design document SHALL include a database design covering every persisted entity with its attributes and relationships, an API design listing every external operation with its inputs, outputs, and error conditions, a security architecture covering authentication, authorization, data protection, and audit, and a scalability strategy stating the target load figures and the scaling approach for each platform component.
3. THE design document SHALL recommend exactly one default Vector_Store, one default Embedding_Model, one default Reranker_Model, and one default chunking strategy. Each recommendation SHALL include a rationale and at least two alternatives considered, each with the reason it was not selected.
4. THE design document SHALL evaluate scheduled, event-driven, and hybrid index synchronization against the same criteria, which are freshness latency, cost, complexity, and failure recovery. The design document SHALL name the selected approach and state the reason for the selection against each criterion.
5. THE design document SHALL define the MVP scope as a list of included requirements, the Phase 2 roadmap as a list of deferred requirements, and a risk register in which each risk has a description, likelihood, impact, and at least one mitigation. Likelihood and impact SHALL each be rated Low, Medium, or High.
6. THE design document SHALL record each challenge to an original requirement, stating the requirement number, the reason for the challenge, and the alternative adopted.
7. WHEN the design document is submitted for review, THE design document SHALL contain every item required by criteria 1 to 6, and a reviewer SHALL be able to find each item by section heading.
8. IF the design document lacks any item required by criteria 1 to 6, THEN THE design document SHALL list each missing item in an open-items section that names the item and its owner, and the stakeholder review SHALL NOT be recorded as complete.
