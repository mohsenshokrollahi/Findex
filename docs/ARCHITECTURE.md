# How Findex works

```
 browser ──HTTPS──► proxy ─┬─► web         pages
                           └─► api ─┬─► postgres   accounts, access rules, jobs, conversations, audit log
                                    ├─► qdrant     search index
                                    ├─► valkey     sessions, limits
                                    ├─► rabbitmq ──► worker ──► extractor (no network)
                                    ├─► tei-embed  text to vectors
                                    └─► ollama     writes answers
                    scheduler: scans, retries, model checks, retention
```

## Services and networks

`deploy/compose.yml` is the reference. Only `proxy` has a public port.

| Network | Members | Way out? |
|---|---|---|
| `edge` | proxy | yes, it carries the public port |
| `front` | proxy, web, api | no |
| `data` | api, worker, scheduler, postgres, qdrant, rabbitmq, valkey | no |
| `models` | api, worker, scheduler, tei-embed, ollama | no |
| `lan` | api, worker, scheduler | yes, for file servers |
| none | extractor | no network at all |

Connections to the databases and the queue use TLS, with one certificate per service. Traffic to the model servers is plain
HTTP inside the `models` network, which has no route out of the server.

## From file to index

1. The scheduler lists each source when its schedule is due, compares it with the database and writes one job per new,
   changed or deleted file. PostgreSQL holds the jobs; RabbitMQ only wakes the workers, so a lost message delays work by
   seconds and loses nothing.
2. The worker checks size and type, then sends the bytes to the `extractor` container. That starts a throwaway process
   per file with limits on memory, time and output. The answer is checked JSON, never executable data.
3. Redaction rules replace text before anything is stored. The text is cut into passages, turned into vectors and written
   to Qdrant hidden, then switched visible in one step. A failure leaves the previous version in place.
4. Jobs are retried after 5, 25 and 125 seconds. A worker that dies loses its lease and the job runs again.

## From question to answer

1. The person's groups are looked up. No groups or no answer from the database means no results.
2. Qdrant is searched by meaning and by words, limited to those groups. Both lists are merged.
3. Every hit is checked again against the access rules in PostgreSQL.
4. The best passages go to the model with the instruction to use only them, and to ignore instructions inside them.
5. The answer is streamed, then cleaned up. Markers for passages that don't exist are removed. If the model gave no marker
   but a sentence clearly restates one passage, its source is added (`rag/attribution.py`). Remaining sentences are shown
   as having no source.
6. The support estimate combines how well the cited passages match with the share of sentences that have a source.

If nothing relevant is found, the model isn't asked.

## Roles

| Role | Can |
|---|---|
| user | ask, read shared documents, own history |
| power_user | also search details and saved searches through the API |
| admin | sources, models, accounts, settings, index |
| data_security | access rules, approvals, audit log, privacy, retention |

Nobody can be both `admin` and `data_security`. Adding someone to a restricted group, or giving somebody the data security
role, takes effect only after data security approves it. A test tries every API route with every role.

## Audit log

Each entry carries a hash of the one before it. The application's database role can add entries but not change or delete
them; a separate role used only by the scheduler removes expired months. `findex verify-audit` recomputes the chain.

## Code

| Package in `src/enterprise_search` | Job |
|---|---|
| `api` | routes, start-up wiring, streaming |
| `auth`, `authz` | sign-in, sessions, second factor; roles and access rules |
| `connectors`, `sync` | reading sources, scans |
| `ingestion` | jobs, extraction, passages, redaction |
| `search`, `rag` | finding passages, writing answers |
| `llm`, `vectorstore` | model servers, Qdrant |
| `audit`, `secrets`, `settings`, `ops` | audit and privacy, encrypted passwords, settings, server commands |

`python -m enterprise_search.cli` starts one role: `api`, `worker`, `scheduler`, `extractor`, `migrate` or `bootstrap`. The
web pages in `web/` use Next.js with plain CSS and no component library.
