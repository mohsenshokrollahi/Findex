"""Query validation, phrase parsing and the filter model (R1.1, R1.11, R11.2, R11.3, R11.8). Pure functions."""
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from enterprise_search.common.errors import ValidationFailed

SEARCH_MAX, CHAT_MAX = 1000, 2000
_QUOTED = re.compile(r'"([^"]*)"')


@dataclass(frozen=True)
class ParsedQuery:
    text: str  # trimmed original
    phrases: tuple[str, ...]
    terms: str  # the remaining free text with phrases removed

    @property
    def retrieval_text(self) -> str:
        """Text used for embedding and keyword matching: the query without its quote marks."""
        return " ".join(self.text.replace('"', " ").split())


def validate_query(raw: object, mode: str = "search") -> str:
    """Return the trimmed query or raise ValidationFailed naming the failed rule."""
    limit = SEARCH_MAX if mode == "search" else CHAT_MAX
    if not isinstance(raw, str):
        raise ValidationFailed("Query must be text", details=[{"field": "query", "reason": "not_text"}])
    q = raw.strip()
    if not q:
        raise ValidationFailed("Query must not be empty", details=[{"field": "query", "reason": "empty"}])
    if len(q) > limit:
        raise ValidationFailed(f"Query must be at most {limit} characters",
                               details=[{"field": "query", "reason": "too_long"}])
    if mode == "search" and q.count('"') % 2 != 0:
        raise ValidationFailed("Query has an unmatched double quote",
                               details=[{"field": "query", "reason": "unmatched_quote"}])
    return q


def parse_phrases(query: str) -> tuple[list[str], str]:
    """Quoted substrings (non-empty) and the remaining terms with whitespace normalized."""
    phrases = [m.strip() for m in _QUOTED.findall(query) if m.strip()]
    rest = _QUOTED.sub(" ", query)
    return phrases, " ".join(rest.split())


def parse_query(raw: object, mode: str = "search") -> ParsedQuery:
    q = validate_query(raw, mode)
    phrases, rest = parse_phrases(q) if mode == "search" else ([], " ".join(q.split()))
    return ParsedQuery(q, tuple(phrases), rest)


@dataclass(frozen=True)
class SearchFilters:
    data_source_ids: tuple[str, ...] = ()
    file_types: tuple[str, ...] = ()
    modified_from: date | None = None  # inclusive
    modified_to: date | None = None  # inclusive
    owners: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    def to_store_filter(self) -> dict[str, Any]:
        """Backend-neutral conditions. Every key narrows the result (logical AND)."""
        f: dict[str, Any] = {}
        if self.data_source_ids:
            f["data_source_id"] = list(self.data_source_ids)
        if self.file_types:
            f["file_type"] = [t.lower().lstrip(".") for t in self.file_types]
        if self.owners:
            f["owner"] = list(self.owners)
        if self.tags:
            f["tags_all"] = list(self.tags)
        if self.modified_from:
            f["modified_from"] = datetime.combine(self.modified_from, time.min, tzinfo=UTC).isoformat()
        if self.modified_to:  # inclusive end date: everything before the start of the next day
            f["modified_to"] = datetime.combine(self.modified_to + timedelta(days=1), time.min,
                                                tzinfo=UTC).isoformat()
        return f

    def validate(self) -> None:
        if self.modified_from and self.modified_to and self.modified_from > self.modified_to:
            raise ValidationFailed("Start date is after end date",
                                   details=[{"field": "modified_to", "reason": "before_start"}])


def filters_from_dict(d: dict[str, Any] | None) -> SearchFilters:
    d = d or {}

    def d_(v: Any) -> date | None:
        return None if v in (None, "") else date.fromisoformat(v) if isinstance(v, str) else v

    f = SearchFilters(tuple(d.get("data_source_ids", ())), tuple(d.get("file_types", ())), d_(d.get("modified_from")),
                      d_(d.get("modified_to")), tuple(d.get("owners", ())), tuple(d.get("tags", ())))
    f.validate()
    return f
