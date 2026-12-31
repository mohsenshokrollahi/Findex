# Changes from the specification

The specification contains files to copy exactly. These were changed, with the owner's approval, because security, a bug or
Ubuntu deployment required it. The numbers refer to the [security review](security-review.md). The specification itself is
unchanged in `../Prompt`.

## Supplied source files

| File | Change | Reason |
|---|---|---|
| `secrets/store.py` | Reads the key file as raw bytes; ties each encrypted value to its name | L1, L5 |
| `auth/passwords.py` | Reports which code was used, so it can't be used twice | M3 |
| `authz/defaults.py` | New sources are private | M1, owner's decision |
| `settings/config.py` | New settings for passwords, folders and hosts; unused secret key removed | H1, H4, H6, M6 |
| `sync/schedule.py` | Looks back 30 days at most | L4 |
| `rag/citations.py`, `rag/tidy.py` | Long numbers and repeated markers are cheap to handle; clear restatements get their source | L2, L3, small models |
| `ingestion/admission.py` | Limits on size and unpacked size before reading | M10 |
| `ingestion/sandbox.py` | Rewritten: separate container without network, checked JSON instead of pickle, empty environment | H3 |
| `ingestion/extractors.py` | Works without Pillow, which is no longer installed | fewer image decoders to attack |
| `ingestion/tasks.py` | Names its own exchange for the job queues | every worker now listens on the same route the app publishes to |
| `api/bootstrap.py` | Creates the first data security account; skips model servers that aren't used | H5 |
| `common/errors.py` | Unknown errors reveal nothing and are logged; proper codes for wrong method and too large | hardening |

`rag/attribution.py`, the restricted-group approvals, the second-factor pages and migration 0009 are new.

## Web

Next.js 16, React 19 and Node 24 replace versions that no longer get security fixes (H7). The pages follow a new design, and
the manual and the Help page share one text.

## Deployment

| Specification | Now | Reason |
|---|---|---|
| Hand-edited `.env`, `up.sh`, `make-certs.sh`, systemd unit | `install.sh` and the `findex` command; Docker restarts the services | easy, repeatable installation |
| `compose.vm.yml`, GPU `compose.yml` and `compose.offline.yml` | `compose.yml` for every server, with `compose.gpu.yml` and `compose.extras.yml` on top | one tested base |
| One network, one shared key, authority's key in containers | Four separate networks, one key per service, authority's key never mounted | H2, H6 |
| Every service connects as the database owner | Limited roles; the owner's password reaches only the migration step | H1 |
| Containers with default rights | No capabilities, no new privileges, process limits, read-only where possible, not root except Ollama | M12 |
| Offline profile with egress gateway and TLS gates | Model network without a way out | same goal, fewer parts |
| Unencrypted zip backups | Encrypted backups, tested by a restore command | M11, L6 |
| Metrics on the public address | Only inside | M5 |
| Traefik 3.1, Ollama 0.5.4, RabbitMQ 3, vLLM 0.6.3 | Current versions, pinned by digest | H7 |

[Known limits](LIMITATIONS.md) lists what was left out.
