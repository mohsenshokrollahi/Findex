"""Search quality on a set of questions with known relevant documents (R13). Scores search only, not answers."""
import json
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text

from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import Conflict, NotFound, ValidationFailed
from enterprise_search.search.service import SearchService


def r3(v: float) -> float:
    return round(v, 3)


def recall_at(found: Sequence[str], relevant: Sequence[str], k: int = 10) -> float:
    rel = set(relevant)
    return len(rel & set(found[:k])) / len(rel) if rel else 0.0


def reciprocal_rank(found: Sequence[str], relevant: Sequence[str]) -> float:
    return next((1 / i for i, d in enumerate(found, 1) if d in set(relevant)), 0.0)


class EvaluationService:
    def __init__(self, db: Database, search: SearchService) -> None:
        self.db, self.search = db, search

    async def run(self, account_id: str, name: str, queries: Sequence[tuple[str, Sequence[str]]]) -> str:
        """Uses the caller's own access rights, so it cannot reveal anything new."""
        if not 1 <= len(queries) <= 500 or not name.strip():
            raise ValidationFailed("Give the set a name and 1 to 500 questions", details=[{"field": "queries", "reason": "count"}])
        iv = self.search.versions.active()
        if iv is None:
            raise Conflict("There is no active index version")
        rows: list[dict[str, Any]] = []
        for q, relevant in queries:
            found = list(dict.fromkeys(h.document_id for h in (await self.search.search(account_id, q, limit=50)).hits))
            rows.append({"query": q, "recall_at_10": r3(recall_at(found, relevant)), "mrr": r3(reciprocal_rank(found, relevant))})
        overall = {"recall_at_10": r3(sum(r["recall_at_10"] for r in rows) / len(rows)), "mrr": r3(sum(r["mrr"] for r in rows) / len(rows)),
                   "citation_accuracy": 0.0, "groundedness": 0.0}
        with self.db.transaction() as c:
            sid = c.execute(text("INSERT INTO eval_query_set (name) VALUES (:n) ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name "
                                 "RETURNING id"), {"n": name.strip()[:255]}).scalar_one()
            rid = c.execute(text("INSERT INTO eval_run (query_set_id, index_version_id, started_at, ended_at) VALUES (:s, CAST(:v AS uuid), "
                                 "now(), now()) RETURNING id::text"), {"s": sid, "v": iv.id}).scalar_one()
            c.execute(text("INSERT INTO eval_result (run_id, metrics) VALUES (CAST(:r AS uuid), CAST(:m AS jsonb))"),
                      {"r": rid, "m": json.dumps({"overall": overall, "queries": rows})})
        return str(rid)

    def get(self, run_id: str) -> dict[str, Any]:
        with self.db.transaction() as c:
            m = c.execute(text("SELECT metrics FROM eval_result WHERE run_id = CAST(:r AS uuid)"), {"r": run_id}).scalar_one_or_none()
        if m is None:
            raise NotFound("Evaluation not found")
        return {"id": run_id, **m}
