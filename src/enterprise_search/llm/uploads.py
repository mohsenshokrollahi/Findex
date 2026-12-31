"""Resumable upload of GGUF model files and import into Ollama (R3.10)."""
import asyncio
import hashlib
import logging
import os
import re
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import psutil
from sqlalchemy import text

from enterprise_search.audit.service import AuditService
from enterprise_search.authz.policy_service import as_uuid
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import AppError, Conflict, NotFound, ValidationFailed
from enterprise_search.llm.adapters import OllamaAdmin
from enterprise_search.llm.manager import LlmManager

log = logging.getLogger(__name__)
CHUNK_MAX = 32 * 1024 * 1024
MAX_ACTIVE = 2
RAM_FACTOR, RAM_RESERVE = 1.3, 512 * 1024 * 1024
CONTEXT, MAX_OUTPUT = 4096, 512
STALE_HOURS = 24

_SYS = "{{ if .System }}"
# marker found in the file's own chat template: (Ollama template, stop words)
CHAT_FORMATS: list[tuple[bytes, str, list[str]]] = [
    (b"<|im_start|>", "{{ range .Messages }}<|im_start|>{{ .Role }}\n{{ .Content }}<|im_end|>\n{{ end }}<|im_start|>assistant\n",
     ["<|im_start|>", "<|im_end|>"]),
    (b"<|start_header_id|>", "{{ range .Messages }}<|start_header_id|>{{ .Role }}<|end_header_id|>\n\n{{ .Content }}<|eot_id|>{{ end }}"
     "<|start_header_id|>assistant<|end_header_id|>\n\n", ["<|eot_id|>", "<|start_header_id|>"]),
    (b"<start_of_turn>", "{{ range .Messages }}<start_of_turn>{{ if eq .Role \"assistant\" }}model{{ else }}user{{ end }}\n"
     "{{ .Content }}<end_of_turn>\n{{ end }}<start_of_turn>model\n", ["<end_of_turn>", "<start_of_turn>"]),
    (b"<|assistant|>", "{{ range .Messages }}<|{{ .Role }}|>\n{{ .Content }}<|end|>\n{{ end }}<|assistant|>\n",
     ["<|end|>", "<|user|>", "<|assistant|>"]),
    (b"[INST]", "[INST] " + _SYS + "{{ .System }}\n\n{{ end }}{{ .Prompt }} [/INST]", ["[INST]", "[/INST]"]),
]


def chat_format(head: bytes) -> tuple[str | None, list[str]]:
    """Pick the template from markers near the start of the file, where GGUF keeps its metadata."""
    at = head.find(b"tokenizer.chat_template")
    for area in ([head[at:at + 20_000]] if at >= 0 else []) + [head]:
        for marker, template, stop in CHAT_FORMATS:
            if marker in area:
                return template, stop
    return None, []


def fits_memory(size: int, available: int) -> bool:
    return size * RAM_FACTOR + RAM_RESERVE <= available


class UploadService:
    def __init__(self, db: Database, audit: AuditService, llm: LlmManager, directory: str, ollama_url: str, max_gb: int = 20,
                 available_memory: Callable[[], int] = lambda: int(psutil.virtual_memory().available)) -> None:
        self.db, self.audit, self.llm, self.dir, self.ollama_url = db, audit, llm, Path(directory), ollama_url
        self.max_bytes, self._memory = max_gb * 1024**3, available_memory
        self._tasks: set[asyncio.Task[None]] = set()
        self._locks: dict[str, asyncio.Lock] = {}

    def limits(self) -> dict[str, int]:
        free = self._memory()
        return {"max_bytes": self.max_bytes, "chunk_bytes": CHUNK_MAX, "max_active": MAX_ACTIVE,
                "fits_bytes": max(0, int((free - RAM_RESERVE) / RAM_FACTOR))}

    def _path(self, uid: str) -> Path:
        return self.dir / f"{as_uuid(uid)}.gguf"

    @staticmethod
    def _public(r: Any) -> dict[str, Any]:
        return {**r, "created_at": r["created_at"].isoformat()}

    _COLS = "id::text, filename, display_name, licence, size_bytes, received_bytes, state, error, model_id::text, created_at"

    def list_uploads(self) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            return [self._public(r) for r in c.execute(text(f"SELECT {self._COLS} FROM model_upload ORDER BY created_at DESC LIMIT 50")  # noqa: S608
                                                       ).mappings()]

    def get(self, uid: str) -> dict[str, Any]:
        with self.db.transaction() as c:
            r = c.execute(text(f"SELECT {self._COLS} FROM model_upload WHERE id = CAST(:i AS uuid)"),  # noqa: S608
                          {"i": as_uuid(uid)}).mappings().one_or_none()
        if r is None:
            raise NotFound("Upload not found")
        return self._public(r)

    def create(self, actor: str, filename: str, display_name: str, licence: str, size_bytes: int, ip: str | None = None) -> dict[str, Any]:
        errs = []
        if not filename.lower().endswith(".gguf") or len(filename) > 255 or re.search(r"[/\\\x00-\x1f]", filename):
            errs.append({"field": "filename", "reason": "must_be_a_gguf_file"})
        if not 1 <= len(display_name.strip()) <= 128:
            errs.append({"field": "display_name", "reason": "length_1_to_128"})
        if not 1 <= len(licence.strip()) <= 255:
            errs.append({"field": "licence", "reason": "length_1_to_255"})
        if not 1024 <= size_bytes <= self.max_bytes:
            errs.append({"field": "size_bytes", "reason": "too_large" if size_bytes > self.max_bytes else "too_small"})
        elif not fits_memory(size_bytes, self._memory()):
            errs.append({"field": "size_bytes", "reason": "not_enough_memory"})
        if errs:
            raise ValidationFailed("This file cannot be uploaded", details=errs)
        self.dir.mkdir(parents=True, exist_ok=True)
        if psutil.disk_usage(str(self.dir)).free < size_bytes * 2.2:  # the import keeps a second copy for a while
            raise ValidationFailed("There is not enough free disk space", details=[{"field": "size_bytes", "reason": "not_enough_disk"}])
        with self.db.transaction() as c:
            c.execute(text("SELECT pg_advisory_xact_lock(7316205)"))
            if c.execute(text("SELECT count(*) FROM model_upload WHERE state IN ('uploading','verifying','importing')")).scalar_one() >= MAX_ACTIVE:
                raise Conflict("Two uploads are already in progress. Finish or cancel one first")
            uid = str(c.execute(text("INSERT INTO model_upload (filename, display_name, licence, size_bytes, created_by) VALUES "
                                     "(:f, :d, :l, :s, CAST(:u AS uuid)) RETURNING id::text"),
                                {"f": filename, "d": display_name.strip(), "l": licence.strip(), "s": size_bytes, "u": actor}).scalar_one())
            self.audit.record(actor, "model.upload_start", uid, client_ip=ip, details={"filename": filename, "size": size_bytes}, conn=c)
        self._path(uid).touch(mode=0o600)
        return self.get(uid)

    async def append(self, uid: str, offset: int, data: bytes) -> dict[str, Any]:
        lock = self._locks.setdefault(as_uuid(uid), asyncio.Lock())
        async with lock:
            return await asyncio.to_thread(self._append, uid, offset, data)

    def _append(self, uid: str, offset: int, data: bytes) -> dict[str, Any]:
        up = self.get(uid)
        if up["state"] != "uploading":
            raise Conflict("This upload is not accepting data")
        if offset != up["received_bytes"]:
            raise Conflict("Unexpected position; continue from the received size",
                           details=[{"field": "offset", "reason": str(up["received_bytes"])}])
        if not data or len(data) > CHUNK_MAX or offset + len(data) > up["size_bytes"]:
            raise ValidationFailed("Invalid chunk size", details=[{"field": "chunk", "reason": "size"}])
        if offset == 0 and data[:4] != b"GGUF":
            raise ValidationFailed("This is not a GGUF model file", details=[{"field": "file", "reason": "not_gguf"}])
        with open(self._path(uid), "r+b") as f:
            f.seek(offset)
            f.write(data)
            f.truncate()
        with self.db.transaction() as c:
            c.execute(text("UPDATE model_upload SET received_bytes = :r, updated_at = now() WHERE id = CAST(:i AS uuid)"),
                      {"r": offset + len(data), "i": uid})
        return self.get(uid)

    def _state(self, uid: str, state: str, **cols: Any) -> None:
        sets = "".join(f", {k} = " + (f"CAST(:{k} AS uuid)" if k == "model_id" else f":{k}") for k in cols)
        with self.db.transaction() as c:
            c.execute(text(f"UPDATE model_upload SET state = :s, updated_at = now(){sets} WHERE id = CAST(:i AS uuid)"),  # noqa: S608
                      {"s": state, "i": uid, **cols})

    def complete(self, actor: str, uid: str) -> dict[str, Any]:
        up = self.get(uid)
        if up["state"] != "uploading" or up["received_bytes"] != up["size_bytes"]:
            raise Conflict("The upload is not complete yet")
        self._state(uid, "verifying")
        t = asyncio.get_running_loop().create_task(self._import(actor, up))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return self.get(uid)

    async def _import(self, actor: str, up: dict[str, Any]) -> None:
        uid, path = up["id"], self._path(up["id"])
        try:
            digest, head = await asyncio.to_thread(self._hash, path)
            self._state(uid, "importing", sha256=digest)
            name = f"upload-{uid[:8]}-" + (re.sub(r"[^a-z0-9.-]+", "-", up["display_name"].lower()).strip("-.")[:60] or "model")
            admin = OllamaAdmin(self.ollama_url, self.llm.http())
            await admin.push_blob(digest, self._read(path), path.stat().st_size)
            template, stop = chat_format(head)
            await admin.create(name, "model.gguf", digest, template, CONTEXT, stop)
            rec = await self.llm.registry.register(
                provider="ollama", endpoint=self.ollama_url, identifier=name, type="generation", concurrency_limit=1, actor=actor,
                display_name=up["display_name"], config={"context_window": CONTEXT, "max_output_tokens": MAX_OUTPUT})
            self._state(uid, "ready", runtime_name=name, model_id=rec.id)
        except Exception as e:
            log.warning("model import failed", exc_info=True)
            self._state(uid, "failed", error=e.message[:500] if isinstance(e, AppError) else f"Import failed ({type(e).__name__})")
        finally:
            path.unlink(missing_ok=True)

    @staticmethod
    def _hash(path: Path) -> tuple[str, bytes]:
        h, head = hashlib.sha256(), b""
        with open(path, "rb") as f:
            while part := f.read(8 * 1024 * 1024):
                h.update(part)
                if len(head) < 32 * 1024 * 1024:
                    head += part
        return h.hexdigest(), head

    @staticmethod
    async def _read(path: Path) -> AsyncIterator[bytes]:
        with open(path, "rb") as f:
            while part := await asyncio.to_thread(f.read, 4 * 1024 * 1024):
                yield part

    def cancel(self, actor: str, uid: str, ip: str | None = None) -> None:
        up = self.get(uid)
        if up["state"] in ("verifying", "importing"):
            raise Conflict("The file is being imported. Wait until that finishes")
        with self.db.transaction() as c:
            c.execute(text("DELETE FROM model_upload WHERE id = CAST(:i AS uuid)"), {"i": uid})
            self.audit.record(actor, "model.upload_cancel", uid, client_ip=ip, conn=c)
        self._path(uid).unlink(missing_ok=True)

    def recover(self) -> None:
        """At start-up: imports that were interrupted cannot continue, and forgotten uploads free their disk space."""
        with self.db.transaction() as c:
            c.execute(text("UPDATE model_upload SET state = 'failed', error = 'Interrupted by a restart. Upload the file again' "
                           "WHERE state IN ('verifying','importing') OR (state = 'uploading' AND updated_at < now() - make_interval(hours => :h))"),
                      {"h": STALE_HOURS})
            live = {r[0] for r in c.execute(text("SELECT id::text FROM model_upload WHERE state = 'uploading'"))}
        if self.dir.is_dir():
            for f in os.scandir(self.dir):
                if f.name.endswith(".gguf") and f.name[:-5] not in live:
                    Path(f.path).unlink(missing_ok=True)
