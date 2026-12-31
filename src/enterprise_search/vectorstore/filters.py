"""Backend-neutral filter language shared by every adapter.

Keys (all optional, combined with AND):
  visible: bool                   restricted: bool (absent counts as False)
  document_id, data_source_id, file_type, owner, index_version: str or list[str] (any-of)
  acl_groups_any: list[str]       chunk matches if its acl_groups intersects
  tags_any / tags_all: list[str]
  document_version: int           document_version_not: int
  modified_from / modified_to: ISO-8601 datetimes (inclusive / exclusive)
  chunk_ids: list[str]
  phrases: list[str]              each phrase must occur in the text (case-insensitive)
"""
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

KEYWORD_FIELDS = ("document_id", "data_source_id", "file_type", "owner", "index_version")
KNOWN = {"visible", "restricted", "acl_groups_any", "tags_any", "tags_all", "document_version", "document_version_not",
         "modified_from", "modified_to", "chunk_ids", "phrases", *KEYWORD_FIELDS}


def as_list(v: Any) -> list[Any]:
    return list(v) if isinstance(v, list | tuple | set | frozenset) else [v]


def validate_filter(flt: Mapping[str, Any]) -> None:
    unknown = set(flt) - KNOWN
    if unknown:
        raise ValueError(f"unknown filter keys: {sorted(unknown)}")


def _words(s: str) -> list[str]:
    return re.findall(r"\w+", s.lower())


def phrase_in(phrase: str, text: str) -> bool:
    p, t = _words(phrase), _words(text)
    return bool(p) and any(t[i:i + len(p)] == p for i in range(len(t) - len(p) + 1))


def matches(payload: Mapping[str, Any], text: str, chunk_id: str, flt: Mapping[str, Any]) -> bool:
    """Reference semantics. The in-memory store uses it directly; other adapters must agree with it."""
    validate_filter(flt)
    for k, v in flt.items():
        if k in KEYWORD_FIELDS:
            if payload.get(k) not in as_list(v):
                return False
        elif k == "visible":
            if bool(payload.get("visible", True)) != bool(v):
                return False
        elif k == "restricted":
            if bool(payload.get("restricted", False)) != bool(v):
                return False
        elif k == "acl_groups_any":
            if not set(payload.get("acl_groups", ())) & set(as_list(v)):
                return False
        elif k == "tags_any":
            if not set(payload.get("tags", ())) & set(as_list(v)):
                return False
        elif k == "tags_all":
            if not set(as_list(v)) <= set(payload.get("tags", ())):
                return False
        elif k == "document_version":
            if payload.get("document_version") != v:
                return False
        elif k == "document_version_not":
            if payload.get("document_version") == v:
                return False
        elif k == "modified_from":
            if datetime.fromisoformat(payload["modified_at"]) < datetime.fromisoformat(v):
                return False
        elif k == "modified_to":
            if datetime.fromisoformat(payload["modified_at"]) >= datetime.fromisoformat(v):
                return False
        elif k == "chunk_ids":
            if chunk_id not in as_list(v):
                return False
        elif k == "phrases" and not all(phrase_in(p, text) for p in as_list(v)):
            return False
    return True
