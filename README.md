# Findex

Findex answers questions about your organisation's documents in plain language and shows the passage behind each answer.
Documents, search index and language models all stay on your own server. It uses open-source parts only and needs no
cloud service.

- **Ask and check.** Answers appear word by word with numbered sources. Select a number to read the passage.
- **Your folders.** Local folders, Windows shares (SMB), NFS and FTP. Findex scans them on a schedule and never changes them.
- **Your models.** Upload a language model as a GGUF file on the Models page. No graphics card needed.
- **Private by default.** A new source is visible to nobody until data security shares it with a group.
- **Two kinds of administrator.** One runs the system, the other decides who sees what. Restricted groups need the second one's approval.

Reads `.pdf` (with text), `.docx`, `.xlsx`, `.pptx`, `.txt`, `.md`, `.csv` and `.json`.

## Install on Ubuntu

You need Ubuntu 22.04 or newer, 8 GB of memory (6 GB at least), 20 GB of free disk space and internet access during the
installation. On the computer that has this folder:

```bash
scripts/package.sh
scp dist/findex-1.0.0.tar.gz you@your-server:
```

On the server:

```bash
tar -xzf findex-1.0.0.tar.gz
cd findex-1.0.0
sudo ./install.sh --host findex.example.com     # or without --host, to use the server's IP address
```

The script installs Docker if needed, creates all passwords and certificates, and starts Findex. At the end it says where
to find the first two sign-in names. **[docs/INSTALL.md](docs/INSTALL.md)** has the next steps, backups, updates and help
with problems.

## Documentation

| For | Read |
|---|---|
| Everyone who uses Findex | [User manual](docs/USER-MANUAL.md), also on the Help page in the app |
| The person who runs the server | [Installation and operation](docs/INSTALL.md) |
| Developers | [How it works](docs/ARCHITECTURE.md) |
| Before you rely on it | [Known limits](docs/LIMITATIONS.md) and [security review](docs/security-review.md) |
| Comparing with the original specification | [Changes from the specification](docs/CHANGES-FROM-SPEC.md) |

## Development

You need [uv](https://docs.astral.sh/uv/), Node 24 and PostgreSQL 16. Never use a database with real data: the tests empty it.

```bash
uv sync
export ES_TEST_DATABASE_URL=postgresql+psycopg://postgres:dev@localhost:5432/es_test
uv run pytest -q && uv run ruff check src tests && uv run mypy

cd web && npm ci
npm test && npm run lint && npm run typecheck && npm run build
npm run manual      # after changing lib/manual.ts: writes docs/USER-MANUAL.md
```

| Folder | Contents |
|---|---|
| `src/enterprise_search` | Backend (Python, FastAPI). The package keeps the project's original name |
| `web` | Web pages (Next.js) |
| `alembic` | Database migrations |
| `deploy` | Compose files, image recipes, proxy settings |
| `scripts` | The `findex` command, certificates, packaging |
| `tests` | Backend tests; web tests are in `web/__tests__` |
