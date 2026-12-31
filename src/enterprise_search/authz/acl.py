"""Effective ACL resolution (R17): Document over folder over Data_Source; empty means invisible to all."""
from collections.abc import Collection, Iterable, Mapping

from sqlalchemy import Connection, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from enterprise_search.common.db import schema as s
from enterprise_search.common.errors import ValidationFailed

MAX_ACL_GROUPS = 100


def validate_group_count(groups: Collection[str]) -> None:
    if len(set(groups)) > MAX_ACL_GROUPS:
        raise ValidationFailed(f"An ACL may contain at most {MAX_ACL_GROUPS} groups",
                               details=[{"field": "groups", "reason": "too_many"}])


def _folders_of(path: str) -> list[str]:
    """Ancestor folders of a document path, most specific first. '/a/b/c.txt' -> ['/a/b', '/a']."""
    parts = [p for p in path.split("/") if p][:-1]
    return ["/" + "/".join(parts[:i]) for i in range(len(parts), 0, -1)]


def effective_acl(
    source_groups: Iterable[str],
    folder_groups: Mapping[str, Iterable[str]],
    document_groups: Iterable[str] | None,
    document_path: str,
) -> frozenset[str]:
    """Own assignment if present, else the nearest folder's, else the Data_Source's."""
    doc = frozenset(document_groups or ())
    if doc:
        return doc
    for folder in _folders_of(document_path):
        g = frozenset(folder_groups.get(folder, ()))
        if g:
            return g
    return frozenset(source_groups)


def can_view(user_groups: Iterable[str] | None, doc_acl: Iterable[str] | None) -> bool:
    """An empty or missing ACL is invisible to everyone, Admins included. Unknown user groups see nothing."""
    acl = frozenset(doc_acl or ())
    if not acl or user_groups is None:
        return False
    return bool(acl & frozenset(user_groups))


def materialize_document_acl(conn: Connection, document_id: object) -> list[str]:
    """Recompute and store `document_acl` for one document. Returns the group ids."""
    doc = conn.execute(select(s.document.c.data_source_id, s.document.c.path)
                       .where(s.document.c.id == document_id)).one()
    rows = conn.execute(select(s.acl_assignment.c.scope_type, s.acl_assignment.c.scope_ref,
                               s.acl_assignment.c.group_id)).all()
    src: set[str] = set()
    folders: dict[str, set[str]] = {}
    docs: set[str] = set()
    for scope, ref, gid in rows:
        g = str(gid)
        if scope == "source" and ref == str(doc.data_source_id):
            src.add(g)
        elif scope == "folder" and ref.startswith(f"{doc.data_source_id}:"):
            folders.setdefault(ref.split(":", 1)[1], set()).add(g)
        elif scope == "document" and ref == str(document_id):
            docs.add(g)
    groups = sorted(effective_acl(src, folders, docs, doc.path))
    validate_group_count(groups)
    stmt = pg_insert(s.document_acl).values(document_id=document_id, group_ids=groups, acl_version=1)
    stmt = stmt.on_conflict_do_update(
        index_elements=["document_id"],
        set_={"group_ids": groups, "acl_version": s.document_acl.c.acl_version + 1},
    )
    conn.execute(stmt)
    return groups


def clear_document_acl(conn: Connection, document_id: object) -> None:
    conn.execute(delete(s.document_acl).where(s.document_acl.c.document_id == document_id))
