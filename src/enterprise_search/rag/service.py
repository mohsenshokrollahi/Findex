"""Answers a question from the person's own documents, as a stream of events (R1, R12)."""
import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import aclosing
from typing import Any

from enterprise_search.common.errors import AppError
from enterprise_search.common.tracing import current_trace_id
from enterprise_search.ingestion.chunking import count_tokens
from enterprise_search.llm.manager import LlmManager
from enterprise_search.llm.registry import ModelRecord
from enterprise_search.rag.attribution import find_source
from enterprise_search.rag.citations import validate_citations
from enterprise_search.rag.confidence import confidence_score
from enterprise_search.rag.context import ContextChunk, assemble_context, token_budget
from enterprise_search.rag.conversations import Cite, ConversationService
from enterprise_search.rag.prompt import (
    NOT_FOUND,
    RETRIEVAL_QUERY_MAX,
    SYSTEM_PROMPT,
    Turn,
    build_messages,
    clamp_query,
    condense_messages,
    history_window,
    rewrite_messages,
)
from enterprise_search.rag.tidy import tidy_answer
from enterprise_search.search.query import validate_query
from enterprise_search.search.service import Hit, SearchService
from enterprise_search.settings.service import SettingsService

log = logging.getLogger(__name__)
Event = tuple[str, dict[str, Any]]


def trim_history(history: Sequence[Turn], budget: int) -> list[Turn]:
    """The newest turns that fit the budget, so a long conversation never pushes the passages out."""
    kept: list[Turn] = []
    for t in reversed(history_window(history)):
        budget -= count_tokens(t.content)
        if budget < 0:
            break
        kept.insert(0, t)
    return kept


class RagService:
    def __init__(self, search: SearchService, llm: LlmManager, conversations: ConversationService, settings: SettingsService) -> None:
        self.search, self.llm, self.conversations, self.settings = search, llm, conversations, settings

    async def _query(self, rec: ModelRecord, question: str, history: Sequence[Turn], usage: list[int]) -> str:
        if not history and len(question) <= RETRIEVAL_QUERY_MAX:
            return question
        try:
            r = await self.llm.generate(rec, rewrite_messages(question, history) if history else condense_messages(question))
            usage[0] += r.prompt_tokens
            usage[1] += r.completion_tokens
            rewritten = clamp_query(r.text.strip().strip('"'))
        except AppError:
            rewritten = ""
        # small models sometimes drop the point of the question, so its own words always stay in the query
        return clamp_query(f"{question} {rewritten}") if rewritten and rewritten != question else clamp_query(question)

    async def ask(self, account_id: str, conversation_id: str, raw_question: object, model_id: str | None) -> AsyncIterator[Event]:
        question = validate_query(raw_question, "chat")
        conv = await asyncio.to_thread(self.conversations.owned, account_id, conversation_id)
        groups = await asyncio.to_thread(self.search.user_groups, account_id)
        rec, notice = await asyncio.to_thread(self.llm.choose, model_id or conv["model_id"], self.settings.get("generation.default_model_id"))
        if notice:
            yield "notice", {"notice": notice}
        history = await asyncio.to_thread(self.conversations.history, account_id, conversation_id, groups)
        usage = [0, 0]
        query = await self._query(rec, question, history, usage)
        found = await self.search.search(account_id, query, limit=30, mode="chat")
        hits = {h.chunk_id: h for h in found.hits}
        documents = _by_document(found.hits)
        yield "results", {"results": documents}
        cfg = rec.snapshot().config
        # small context windows cannot spare the usual 2000-token reserve; keep room for the longest possible answer
        window = cfg.context_window if cfg.context_window >= 8192 else cfg.context_window + 2000 - cfg.max_output_tokens - 200
        turns = trim_history(history, window // 6)
        # the budget counts words and punctuation; real tokens run about a quarter higher
        budget = int(token_budget(window, count_tokens(SYSTEM_PROMPT), sum(count_tokens(t.content) for t in turns)) * 0.75)
        chunks = assemble_context([ContextChunk(h.chunk_id, h.document_id, h.text, h.score, h.title, h.location or h.path)
                                   for h in found.hits], budget) if found.above_threshold else []
        trace = current_trace_id()
        if not chunks:  # nothing relevant: say so without asking the model
            mid = await asyncio.to_thread(lambda: self.conversations.save_exchange(
                conversation_id, question, NOT_FOUND, model_id=None, confidence=0, incomplete=False, trace_id=trace, cites=[],
                account_id=account_id, tokens=None))
            yield "token", {"text": NOT_FOUND}
            yield "done", {"message_id": mid, "text": NOT_FOUND, "citations": [], "confidence": 0, "model": None, "unsupported": [],
                           "usage": None, "incomplete": False}
            return
        parts: list[str] = []
        reported: tuple[int, int] | None = None
        saved = False

        def finish(incomplete: bool) -> dict[str, Any]:
            nonlocal saved
            v = validate_citations(tidy_answer("".join(parts)), len(chunks), lambda s: find_source(s, [c.text for c in chunks]))
            text = v.text or NOT_FOUND
            cited = v.cited_indexes
            factual = [s for s in v.statements if s.factual]
            score = confidence_score([hits[chunks[n - 1].chunk_id].relevance for n in cited], sum(s.supported for s in factual) or
                                     int(bool(cited)), len(factual) or 1)
            estimated = reported is None
            pt, ct = reported or (sum(count_tokens(m["content"]) for m in messages), count_tokens(text))
            tokens = (usage[0] + pt, usage[1] + ct, estimated)
            mid = self.conversations.save_exchange(
                conversation_id, question, text, model_id=rec.id, confidence=score, incomplete=incomplete, trace_id=trace,
                cites=[Cite(i, c.chunk_id, c.document_id, i in cited) for i, c in enumerate(chunks, 1)], account_id=account_id, tokens=tokens)
            saved = True
            return {"message_id": mid, "text": text, "citations": [_citation(n, hits[chunks[n - 1].chunk_id]) for n in cited],
                    "confidence": score, "model": rec.label, "unsupported": [s.text for s in v.unsupported],
                    "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1], "estimated": estimated}, "incomplete": incomplete}

        messages = build_messages(question, chunks, turns)
        try:
            async with aclosing(self.llm.stream(rec, messages, timeout_s=float(self.settings.get("generation.generation_timeout_seconds")))) as evs:  # type: ignore[type-var]
                async for ev in evs:
                    if ev.prompt_tokens is not None:
                        reported = (ev.prompt_tokens, ev.completion_tokens or 0)
                    if ev.text:
                        parts.append(ev.text)
                        yield "token", {"text": ev.text}
            yield "done", await asyncio.to_thread(finish, False)
        except (asyncio.CancelledError, GeneratorExit):
            if parts and not saved:  # stopped by the user: keep what was already shown
                finish(True)
            raise


def _citation(n: int, h: Hit) -> dict[str, Any]:
    return {"n": n, "chunk_id": h.chunk_id, "document_id": h.document_id, "title": h.title, "path": h.path, "location": h.location,
            "snippet": h.snippet, "source": h.source, "modified_at": h.modified_at}


def _by_document(hits: Sequence[Hit]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for h in hits:
        seen.setdefault(h.document_id, {**h.public(), "matches": 0})["matches"] += 1
    return list(seen.values())[:10]
