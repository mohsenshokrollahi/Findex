"""Stored conversations (R1.6, R12.9). Always read as their owner, and re-checked against today's access rights."""
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import NotFound
from enterprise_search.rag.prompt import Turn

WITHHELD = "This answer used a document that is no longer available to you, so it is hidden."


@dataclass(frozen=True)
class Cite:
    n: int
    chunk_id: str
    document_id: str
    cited: bool


class ConversationService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def create(self, account_id: str, model_id: str | None = None) -> dict[str, Any]:
        with self.db.transaction() as c:
            r = c.execute(text("INSERT INTO conversation (account_id, selected_model_id) VALUES (CAST(:a AS uuid), CAST(:m AS uuid)) "
                               "RETURNING id::text, created_at"), {"a": account_id, "m": model_id}).one()
        return {"id": r[0], "title": None, "created_at": r[1].isoformat(), "model_id": model_id}

    def list_all(self, account_id: str) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            rows = c.execute(text("""SELECT v.id::text, v.title, v.created_at, COALESCE(max(m.created_at), v.created_at) AS last_used
                                     FROM conversation v LEFT JOIN message m ON m.conversation_id = v.id
                                     WHERE v.account_id = CAST(:a AS uuid) GROUP BY v.id HAVING count(m.id) > 0
                                     ORDER BY last_used DESC LIMIT 500"""), {"a": account_id}).mappings().all()
        return [{**r, "created_at": r["created_at"].isoformat(), "last_used": r["last_used"].isoformat()} for r in rows]

    def owned(self, account_id: str, conversation_id: str) -> dict[str, Any]:
        with self.db.transaction() as c:
            r = c.execute(text("SELECT id::text, title, selected_model_id::text AS model_id, created_at FROM conversation "
                               "WHERE id = CAST(:c AS uuid) AND account_id = CAST(:a AS uuid)"),
                          {"c": conversation_id, "a": account_id}).mappings().one_or_none()
        if r is None:
            raise NotFound("Conversation not found")
        return {**r, "created_at": r["created_at"].isoformat()}

    def messages(self, account_id: str, conversation_id: str, groups: Sequence[str]) -> list[dict[str, Any]]:
        self.owned(account_id, conversation_id)
        with self.db.transaction() as c:
            msgs = c.execute(text("""SELECT m.id::text, m.role, m.content, m.confidence, m.incomplete, m.created_at,
                                     COALESCE(o.config->>'display_name', o.identifier) AS model,
                                     (SELECT f.rating FROM feedback f WHERE f.message_id = m.id ORDER BY f.created_at DESC LIMIT 1) AS rating
                                     FROM message m LEFT JOIN model o ON o.id = m.model_id WHERE m.conversation_id = CAST(:c AS uuid)
                                     ORDER BY m.created_at, m.role DESC"""), {"c": conversation_id}).mappings().all()
            cites = c.execute(text("""
                SELECT x.message_id::text AS mid, x.ordinal AS n, x.chunk_id::text AS chunk_id, x.document_id::text AS document_id,
                       x.supported AS cited, d.file_name AS title, d.path,
                       d.id IS NOT NULL AND d.deleted_at IS NULL AS present,
                       COALESCE(a.group_ids && CAST(:g AS uuid[]), false) AND d.status NOT IN ('excluded','quarantined') AS allowed
                FROM citation x JOIN message m ON m.id = x.message_id LEFT JOIN document d ON d.id = x.document_id
                LEFT JOIN document_acl a ON a.document_id = d.id WHERE m.conversation_id = CAST(:c AS uuid)
                ORDER BY x.ordinal"""), {"c": conversation_id, "g": list(groups)}).all()
        by_msg: dict[str, list[Any]] = {}
        for r in cites:
            by_msg.setdefault(r.mid, []).append(r)
        out = []
        for m in msgs:
            used = by_msg.get(m["id"], [])
            # every passage the model was given counts, not only the cited ones; a deleted file hides answers that cite it
            hidden = any((r.present and not r.allowed) or (r.cited and not r.present) for r in used)
            out.append({**m, "created_at": m["created_at"].isoformat(), "content": WITHHELD if hidden else m["content"], "withheld": hidden,
                        "citations": [] if hidden else [{"n": r.n, "chunk_id": r.chunk_id, "document_id": r.document_id, "title": r.title,
                                                         "path": r.path} for r in used if r.cited]})
        return out

    def history(self, account_id: str, conversation_id: str, groups: Sequence[str]) -> list[Turn]:
        msgs = self.messages(account_id, conversation_id, groups)
        return [Turn(m["role"], m["content"]) for m in msgs if not m["withheld"] and m["content"].strip()]

    def save_exchange(self, conversation_id: str, question: str, answer: str, *, model_id: str | None, confidence: int | None,
                      incomplete: bool, trace_id: str, cites: Sequence[Cite], account_id: str, tokens: tuple[int, int, bool] | None) -> str:
        """Question, answer, citations and token count are stored together or not at all."""
        with self.db.transaction() as c:
            p: dict[str, Any] = {"c": conversation_id, "q": question, "t": trace_id}
            c.execute(text("INSERT INTO message (conversation_id, role, content, trace_id, created_at) VALUES "
                           "(CAST(:c AS uuid), 'user', :q, :t, clock_timestamp())"), p)
            mid = str(c.execute(text("INSERT INTO message (conversation_id, role, content, model_id, confidence, incomplete, trace_id, "
                                     "created_at) VALUES (CAST(:c AS uuid), 'assistant', :a, CAST(:m AS uuid), :s, :i, :t, "
                                     "clock_timestamp()) RETURNING id::text"),
                                {**p, "a": answer, "m": model_id, "s": confidence, "i": incomplete}).scalar_one())
            for x in cites:
                c.execute(text("INSERT INTO citation (message_id, chunk_id, document_id, supported, ordinal) SELECT CAST(:m AS uuid), "
                               "CAST(:k AS uuid), (SELECT id FROM document WHERE id = CAST(:d AS uuid)), :s, :n ON CONFLICT DO NOTHING"),
                          {"m": mid, "k": x.chunk_id, "d": x.document_id, "s": x.cited, "n": x.n})
            c.execute(text("UPDATE conversation SET title = COALESCE(title, :q) WHERE id = CAST(:c AS uuid)"),
                      {"q": " ".join(question.split())[:80], "c": conversation_id})
            if tokens:
                c.execute(text("INSERT INTO token_usage (account_id, model_id, message_id, prompt_tokens, completion_tokens, estimated) "
                               "VALUES (CAST(:a AS uuid), CAST(:m AS uuid), CAST(:i AS uuid), :p, :o, :e)"),
                          {"a": account_id, "m": model_id, "i": mid, "p": tokens[0], "o": tokens[1], "e": tokens[2]})
        return mid

    def delete(self, account_id: str, conversation_id: str | None = None) -> int:
        with self.db.transaction() as c:
            n = c.execute(text("DELETE FROM conversation WHERE account_id = CAST(:a AS uuid) AND (CAST(:c AS uuid) IS NULL "
                               "OR id = CAST(:c AS uuid))"), {"a": account_id, "c": conversation_id}).rowcount
        if conversation_id and n == 0:
            raise NotFound("Conversation not found")
        return int(n)

    def owned_message(self, account_id: str, message_id: str) -> str:
        """The conversation of an answer that belongs to this account."""
        with self.db.transaction() as c:
            v = c.execute(text("SELECT v.id::text FROM message m JOIN conversation v ON v.id = m.conversation_id WHERE m.id = "
                               "CAST(:m AS uuid) AND m.role = 'assistant' AND v.account_id = CAST(:a AS uuid)"),
                          {"m": message_id, "a": account_id}).scalar_one_or_none()
        if v is None:
            raise NotFound("Answer not found")
        return str(v)

    def feedback(self, account_id: str, message_id: str, rating: int, comment: str | None) -> None:
        self.owned_message(account_id, message_id)
        with self.db.transaction() as c:
            c.execute(text("DELETE FROM feedback WHERE message_id = CAST(:m AS uuid)"), {"m": message_id})
            c.execute(text("INSERT INTO feedback (message_id, rating, comment) VALUES (CAST(:m AS uuid), :r, :c)"),
                      {"m": message_id, "r": rating, "c": comment})
