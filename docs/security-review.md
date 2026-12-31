# Findex: security review

## Status

Every finding below has been addressed in version 1.0.0, except the parts marked "you". This is the developer's own review,
not an independent one.

| Findings | How it was addressed | How it was checked |
|---|---|---|
| H1 | Limited database roles, chained audit entries | Test against PostgreSQL |
| H2, H6 | One key per service, passwords on Valkey and Qdrant, separate networks | Read from the resolved Compose file; TLS and passwords used in a run without Docker |
| H3 | Extractor without network, secrets or executable replies | Tests with hostile replies, time-outs and secrets |
| H4 | Folders only below the documents folder; links can't lead out | Tests |
| H5 | Approval by data security for restricted groups and the role itself | Tests |
| H7 | Current versions, lock files enforced, images pinned | Dependency audits, below |
| M1, M7, M8 | Private sources, access rechecked in history, safe CSV | Tests |
| M2, M3, M4 | Sign-in limits, second factor with single-use codes, origin check and browser headers | Tests, and sign-in through the proxy |
| M5 | Metrics not routed | Request through the proxy: 404 |
| M6 | Rules for source and model hosts | Tests |
| M9 | Links show their target; no remote images; raw HTML never rendered | Web tests |
| M10 | Limits before reading and unpacking | Tests |
| M11, L6 | Encrypted backups; no helper image | Rehearsed with a stand-in for Docker, including a wrong password |
| M12, M13 | Hardened containers, own Grafana password | Read from the resolved Compose file, **not run** |
| M14 | Model traffic stays on a network with no way out | Read. Disk encryption: **you**, see [INSTALL.md](INSTALL.md) |
| L1 to L5 | Fixed in the supplied files | Tests |

Dependency audits on 30 December 2026: no known vulnerabilities in the web pages' production packages. The Python audit found
one, in Pillow (CVE-2026-137940, no fix released). Findex never used the affected function, and Pillow has been removed.
Audits of development-only web packages report 22 entries; those packages are not in the installed app.

Still open: scanning the built container images (set up in CI, not run), running in Docker at all, and an
**independent penetration test** (**you**).

## The original review of the build prompt

Reviewed before any app code was written: the master prompt, its verbatim source files, requirements, design and tasks.
"Tested" means the prompt's own code was run. "Read" means the finding comes from the text or configuration; nothing
was attacked in a running system, because none exists yet. Line numbers refer to `SOURCEPOINT_REBUILD_PROMPT.md`.

A review lowers risk but cannot prove that no vulnerability remains. Each fix below needs an automated test, and the
finished app needs a dependency scan and an independent penetration test before it holds sensitive documents.

### High

| # | Problem | Evidence | Fix |
|---|---|---|---|
| H1 | Every app container receives the database **owner** URL, so a compromised API could alter or drop the "append-only" audit log. The bootstrap admin password is shared the same way. | Read, line 830 | Give each service only the settings it needs. Use a separate maintenance role, in the scheduler only. |
| H2 | The whole `tls` folder, including the internal CA's **private key**, is mounted into many containers, and one world-readable server key is shared by all. | Read, lines 848-972 and 1538 | Keep `ca.key` outside every mount. One certificate and key per service, readable only by it. |
| H3 | The text-extraction sandbox can be escaped. A hostile document that takes over the extractor can run code in the worker (results come back as pickle), and it inherits the worker's secrets. | Tested: both confirmed | Return size-limited JSON, start the child with an empty environment, and run it as a separate user with no network. |
| H4 | A local-folder source is only "normally" under `/data`. An admin could index the app's own extracted-text store and expose documents they may not see. | Read, sections 2.3 and 9 | Allow only configured roots, checked after resolving links, on save and on every read. |
| H5 | An admin can bypass the admin / data-security split by adding themselves to any group or creating a data-security account. | Read, section 15 | Restricted groups and the data-security role need approval by a data-security officer. The first officer is created at setup. |
| H6 | Valkey and Qdrant have no password and share one network with Ollama, which parses uploaded model files. Anything on that network could write itself an admin session. | Read, Compose file | Credentials on both, separate networks per tier, and no internet route for the model and data tiers. |
| H7 | Outdated components: Next.js 14, Node 20, Traefik 3.1, Ollama 0.5.4, vLLM 0.6.3. The app image also ignores `uv.lock`, so builds are not reproducible. | Web search; line 1302 | Use supported releases, install from the lockfile, pin digests, and fail CI on known vulnerabilities. |

### Medium

| # | Problem | Fix |
|---|---|---|
| M1 | New sources are visible to everyone by default. | Start private. Sharing is an explicit choice. |
| M2 | Sign-in has no per-address limit. Password hashing uses a lot of memory, so a flood could exhaust the 512 MB API; lockout can also be used to block a victim. | Limit by address and by account, and cap concurrent hashing. |
| M3 | One-time codes exist but are hidden, so admins have only a password. | Require a second factor for admin and data-security accounts. Reject reused codes. |
| M4 | No cross-site request protection or browser security headers are specified. | Check `Origin` on every change; `SameSite`; strict content security policy, HSTS and frame blocking. |
| M5 | `/api/v1/metrics` is public through the proxy. | Internal network only. |
| M6 | Admin-supplied model, SMB and FTP addresses can reach internal services or send document text outside. | Allowlist of hosts; block loopback, link-local and platform addresses; recheck after name lookup. |
| M7 | Old conversations still show passages after access is withdrawn. | Recheck access when opening or exporting history, and hide passages no longer allowed. |
| M8 | Spreadsheet formulas can be injected through CSV export. | Neutralise cells that start with `=`, `+`, `-`, `@`, tab or carriage return. |
| M9 | A malicious document could make the model emit phishing or data-leaking links. | Show only safe `http(s)` links with the destination visible. Never load remote images. |
| M10 | File size is checked after the whole file is in memory. | Check size first, then read with a hard limit. Limit unpacked size too. |
| M11 | Backup scripts write passwords, keys and documents to an unencrypted zip, in `/tmp` by default. | Encrypt by default and keep the key separate. |
| M12 | Containers have no hardening options. | Drop capabilities, `no-new-privileges`, read-only filesystem, process limits, non-root where supported. |
| M13 | The GPU stack uses the database password as the Grafana admin password. | Separate secret. |
| M14 | Encryption at rest is required but not provided by the stack; TEI and Ollama traffic is plain HTTP. | Require disk encryption in the install guide; isolate or encrypt model traffic. |

### Low: bugs in the supplied code

| # | Problem | Evidence |
|---|---|---|
| L1 | About 1 in 21 newly generated encryption keys is rejected at start-up, because whitespace-like bytes are stripped from a random key. | Tested: 4.77% of 20,000 keys |
| L2 | A very long number in an answer's citation marker crashes citation checking. | Tested |
| L3 | Answer clean-up slows sharply on repeated markers. Normal output limits make this unlikely. | Tested: 7.5 s at 16,000 markers |
| L4 | A schedule check after a long gap is slow and repeats every 30 s. | Tested: about 1 s per source after a one-year gap |
| L5 | Encrypted secrets are not bound to their name, so someone with database write access could swap two. | Read |
| L6 | Backup scripts use an unpinned `alpine` image. | Read |

### Already sound

Argon2id password hashing, hashed session tokens, parameterised SQL in the supplied code, access checks in both the
search index and the database, denial by default, encrypted credentials, and the ban on raw HTML in answers.

### Checks required before release

1. One regression test per finding above.
2. Every route tested against every role, plus attempts to open another user's conversations, exports and previews.
3. Dependency, container-image and secret scans in CI.
4. Hostile-file tests: archive bombs, malformed documents, links that leave the source folder.
5. Independent penetration test.
