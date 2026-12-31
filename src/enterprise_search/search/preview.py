"""The stored text of one document around a passage, with parts this person may not read removed."""
import json
from typing import Any

from sqlalchemy import text

from enterprise_search.common.errors import NotFound
from enterprise_search.common.ports.protocols import ObjectStore
from enterprise_search.common.ports.types import ExtractedText
from enterprise_search.ingestion.chunking import ChunkConfig, chunk_document
from enterprise_search.ingestion.policies import compile_all, may_see, passage_groups
from enterprise_search.search.service import SearchService

WINDOW = 60_000
HIDDEN = "[This part is restricted]"


class PreviewService:
    def __init__(self, search: SearchService, objects: ObjectStore) -> None:
        self.search, self.objects = search, objects

    async def preview(self, account_id: str, document_id: str, chunk: str | None) -> dict[str, Any]:
        import asyncio

        groups = await asyncio.to_thread(self.search.user_groups, account_id)
        with self.search.db.transaction() as c:
            d = c.execute(text("""SELECT d.file_name, d.path, d.extracted_text_key AS key, d.source_modified_at AS modified, s.name AS source,
                                  a.group_ids::text[] AS acl, s.chunk_target_tokens AS ct, s.chunk_overlap_pct AS co FROM document d
                                  JOIN document_acl a ON a.document_id = d.id JOIN data_source s ON s.id = d.data_source_id
                                  WHERE d.id = CAST(:i AS uuid) AND d.deleted_at IS NULL AND d.indexed_version IS NOT NULL
                                    AND d.status IN ('indexed', 'failed') AND a.group_ids && CAST(:g AS uuid[])"""),
                          {"i": document_id, "g": groups}).one_or_none()
            patterns = compile_all(c.execute(text("SELECT regex, group_id::text FROM sensitive_pattern")))
        if d is None or d.key is None:  # the same answer for "missing" and "not allowed"
            raise NotFound("This document is not available to you")
        stored = json.loads(await asyncio.to_thread(self.objects.get, d.key))
        body: str = stored["text"]
        highlight: dict[str, Any] | None = None
        iv = self.search.versions.active()
        if chunk and iv:
            found = await self.search.store.query_by_filter(iv.collection, {"chunk_ids": [chunk], "document_id": document_id}, 1)
            if found:
                p = found[0].payload
                highlight = {"start": int(p["char_start"]), "end": int(p["char_end"]), "page": p.get("page"),
                             "sheet": p.get("sheet"), "heading_path": p.get("heading_path")}
        hidden: list[tuple[int, int]] = []
        if patterns:
            for ch in chunk_document(ExtractedText(body, stored["locations"]), ChunkConfig(d.ct, d.co)):
                if not may_see(groups, d.acl, passage_groups(ch.text, d.acl, patterns)):
                    hidden.append((ch.char_start, ch.char_end))
        start = max(0, (highlight["start"] if highlight else 0) - WINDOW // 3)
        end = min(len(body), start + WINDOW)
        out, pos, marks = [], start, dict(highlight) if highlight else None
        for a, b in hidden:
            a, b = max(a, pos), min(b, end)
            if b <= a:
                continue
            out += [body[pos:a], HIDDEN]
            if marks and highlight and a < highlight["end"] and b > highlight["start"]:
                marks = None
            elif marks and highlight and b <= highlight["start"]:
                marks["start"] += len(HIDDEN) - (b - a)
                marks["end"] += len(HIDDEN) - (b - a)
            pos = b
        out.append(body[pos:end])
        if marks:
            marks["start"], marks["end"] = marks["start"] - start, marks["end"] - start
        return {"document_id": document_id, "title": d.file_name, "path": d.path, "source": d.source,
                "modified_at": d.modified and d.modified.isoformat(), "text": "".join(out), "highlight": marks,
                "truncated": start > 0 or end < len(body)}
