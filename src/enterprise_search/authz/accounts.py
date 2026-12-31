"""Accounts for administrators. Anything that would widen document access waits for a Data_Security approval."""
import json
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection, text

from enterprise_search.audit.service import AuditService
from enterprise_search.auth.passwords import hash_password
from enterprise_search.auth.service import AuthService
from enterprise_search.authz.policy_service import as_uuid
from enterprise_search.authz.roles import PolicyCache, Role, validate_role_assignment
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import Conflict, Forbidden, NotFound, ValidationFailed

SECURITY = Role.DATA_SECURITY.value


class AccountService:
    def __init__(self, db: Database, auth: AuthService, audit: AuditService, cache: PolicyCache) -> None:
        self.db, self.auth, self.audit, self.cache = db, auth, audit, cache

    def list_accounts(self) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            rows = c.execute(text("""
                SELECT a.id::text, a.username, a.created_at, a.locked_until > now() AS locked, a.mfa_secret_ref IS NOT NULL AS mfa,
                  COALESCE((SELECT array_agg(role ORDER BY role) FROM role_assignment WHERE account_id = a.id), '{}') AS roles,
                  COALESCE((SELECT json_agg(json_build_object('id', g.id, 'name', g.name) ORDER BY g.name) FROM group_membership m
                            JOIN acl_group g ON g.id = m.group_id WHERE m.account_id = a.id), '[]') AS groups,
                  COALESCE((SELECT json_agg(json_build_object('kind', q.kind, 'name', COALESCE(g.name, q.role))) FROM access_request q
                            LEFT JOIN acl_group g ON g.id = q.group_id WHERE q.account_id = a.id AND q.state = 'pending'), '[]')
                    AS pending
                FROM account a WHERE a.status <> 'deleted' ORDER BY a.username""")).mappings().all()
        return [{**r, "created_at": r["created_at"].isoformat(), "locked": bool(r["locked"])} for r in rows]

    def _roles(self, c: Connection, account_id: str) -> list[str]:
        if c.execute(text("SELECT 1 FROM account WHERE id = CAST(:a AS uuid) FOR UPDATE"), {"a": account_id}).first() is None:
            raise NotFound("Account not found")
        return [r[0] for r in c.execute(text("SELECT role FROM role_assignment WHERE account_id = CAST(:a AS uuid)"),
                                        {"a": account_id})]

    def _request(self, c: Connection, actor: str, kind: str, account_id: str, *, group_id: str | None = None,
                 role: str | None = None, payload: dict[str, Any] | None = None) -> None:
        c.execute(text("DELETE FROM access_request WHERE state = 'pending' AND kind = :k AND account_id = CAST(:a AS uuid) "
                       "AND group_id IS NOT DISTINCT FROM CAST(:g AS uuid)"), {"k": kind, "a": account_id, "g": group_id})
        c.execute(text("INSERT INTO access_request (kind, account_id, group_id, role, payload, requested_by) VALUES (:k, "
                       "CAST(:a AS uuid), CAST(:g AS uuid), :r, CAST(:p AS jsonb), CAST(:b AS uuid))"),
                  {"k": kind, "a": account_id, "g": group_id, "r": role, "p": json.dumps(payload or {}), "b": actor})

    def create(self, actor: str, username: str, password: str, role: str, group_ids: Sequence[str],
               ip: str | None = None) -> dict[str, Any]:
        self._known_role(role)
        uid = self.auth.create_local_account(username, password, ["user" if role == SECURITY else role])
        self.audit.record(actor, "user.create", uid, client_ip=ip, details={"username": username, "role": role})
        pending: list[str] = []
        if role == SECURITY:
            pending += self.set_role(actor, uid, role, ip)
        with self.db.transaction() as c:
            current = [r[0] for r in c.execute(text("SELECT group_id::text FROM group_membership WHERE account_id = "
                                                    "CAST(:a AS uuid)"), {"a": uid})]
        pending += self.set_groups(actor, uid, [*current, *group_ids], ip)
        return {"id": uid, "pending": pending}

    @staticmethod
    def _known_role(role: str) -> None:
        if role not in set(Role):
            raise ValidationFailed("Unknown role", details=[{"field": "role", "reason": "unknown_role"}])

    def set_role(self, actor: str, account_id: str, role: str, ip: str | None = None) -> list[str]:
        account_id = as_uuid(account_id)
        self._known_role(role)
        with self.db.transaction() as c:
            c.execute(text("SELECT pg_advisory_xact_lock(7316203)"))
            current = self._roles(c, account_id)
            if current == [role]:
                return []
            if SECURITY in current:
                raise Forbidden("An administrator cannot change a data security account")
            if role == SECURITY:
                self._request(c, actor, "role", account_id, role=role)
                self.audit.record(actor, "role.request", account_id, client_ip=ip, details={"role": role}, conn=c)
                return [role]
            self._keep_one_admin(c, account_id, current, role)
            self._write_role(c, account_id, role)
            self.audit.record(actor, "role.assign", account_id, client_ip=ip, details={"role": role}, conn=c)
        self.cache.invalidate(account_id)
        self.auth.sessions.revoke_account(account_id)
        return []

    @staticmethod
    def _write_role(c: Connection, account_id: str, role: str) -> None:
        validate_role_assignment([], [role])
        c.execute(text("DELETE FROM role_assignment WHERE account_id = CAST(:a AS uuid)"), {"a": account_id})
        c.execute(text("INSERT INTO role_assignment (account_id, role) VALUES (CAST(:a AS uuid), :r)"), {"a": account_id, "r": role})

    @staticmethod
    def _keep_one_admin(c: Connection, account_id: str, current: Sequence[str], new_role: str | None) -> None:
        if "admin" in current and new_role != "admin":
            others = c.execute(text("SELECT count(*) FROM role_assignment WHERE role = 'admin' AND account_id <> "
                                    "CAST(:a AS uuid)"), {"a": account_id}).scalar_one()
            if others == 0:
                raise Conflict("This is the last administrator account")

    def set_groups(self, actor: str, account_id: str, group_ids: Sequence[str], ip: str | None = None) -> list[str]:
        """Removals and open groups apply at once; restricted groups become approval requests. Returns their names."""
        account_id = as_uuid(account_id)
        wanted = {as_uuid(g, "group_ids") for g in group_ids}
        with self.db.transaction() as c:
            self._roles(c, account_id)
            groups = {r[0]: (r[1], r[2]) for r in c.execute(text("SELECT id::text, name, restricted FROM acl_group"))}
            if wanted - set(groups):
                raise ValidationFailed("Unknown group", details=[{"field": "group_ids", "reason": "unknown_group"}])
            current = {r[0] for r in c.execute(text("SELECT group_id::text FROM group_membership WHERE account_id = "
                                                    "CAST(:a AS uuid)"), {"a": account_id})}
            pending = sorted(g for g in wanted - current if groups[g][1])
            c.execute(text("DELETE FROM group_membership WHERE account_id = CAST(:a AS uuid) AND NOT group_id = "
                           "ANY(CAST(:g AS uuid[]))"), {"a": account_id, "g": sorted(wanted)})
            for g in wanted - current - set(pending):
                self._join(c, account_id, g)
            c.execute(text("DELETE FROM access_request WHERE kind = 'group' AND state = 'pending' AND account_id = CAST(:a AS uuid)"),
                      {"a": account_id})
            for g in pending:
                self._request(c, actor, "group", account_id, group_id=g)
            self.audit.record(actor, "group.assign", account_id, client_ip=ip, conn=c, details={
                "added": sorted(wanted - current - set(pending)), "removed": sorted(current - wanted), "requested": pending})
        return [groups[g][0] for g in pending]

    @staticmethod
    def _join(c: Connection, account_id: str, group_id: str) -> None:
        c.execute(text("INSERT INTO group_membership (account_id, group_id) VALUES (CAST(:a AS uuid), CAST(:g AS uuid)) "
                       "ON CONFLICT DO NOTHING"), {"a": account_id, "g": group_id})

    def _sensitive_account(self, c: Connection, account_id: str) -> bool:
        return c.execute(text("SELECT 1 FROM group_membership m JOIN acl_group g ON g.id = m.group_id WHERE g.restricted "
                              "AND m.account_id = CAST(:a AS uuid)"), {"a": account_id}).first() is not None

    def reset_password(self, actor: str, account_id: str, password: str, ip: str | None = None) -> bool:
        """True when done, False when it waits for approval: otherwise an administrator could sign in as a member of a
        restricted group simply by setting that person's password."""
        account_id = as_uuid(account_id)
        hashed = hash_password(password)
        with self.db.transaction() as c:
            if SECURITY in self._roles(c, account_id):
                raise Forbidden("An administrator cannot reset the password of a data security account")
            if self._sensitive_account(c, account_id):
                self._request(c, actor, "password_reset", account_id, payload={"password_hash": hashed})
                self.audit.record(actor, "user.password_reset_request", account_id, client_ip=ip, conn=c)
                return False
            self.audit.record(actor, "user.password_reset", account_id, client_ip=ip, conn=c)
        self.auth.apply_password_hash(account_id, hashed)
        return True

    def delete(self, actor: str, account_id: str, ip: str | None = None) -> None:
        account_id = as_uuid(account_id)
        if account_id == actor:
            raise Conflict("You cannot delete your own account")
        with self.db.transaction() as c:
            c.execute(text("SELECT pg_advisory_xact_lock(7316203)"))
            roles = self._roles(c, account_id)
            if SECURITY in roles:
                raise Forbidden("An administrator cannot delete a data security account")
            self._keep_one_admin(c, account_id, roles, None)
            c.execute(text("DELETE FROM secret WHERE ref = :r"), {"r": f"mfa:{account_id}"})
            c.execute(text("DELETE FROM account WHERE id = CAST(:a AS uuid)"), {"a": account_id})
            self.audit.record(actor, "user.delete", account_id, client_ip=ip, conn=c)
        self.cache.invalidate(account_id)
        self.auth.sessions.revoke_account(account_id)

    # --- approvals ------------------------------------------------------------------------------
    def requests(self, state: str = "pending") -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            rows = c.execute(text("""SELECT q.id::text, q.kind, q.role, g.name AS group_name, a.username, b.username AS requested_by,
                                     q.state, q.created_at FROM access_request q JOIN account a ON a.id = q.account_id
                                     LEFT JOIN acl_group g ON g.id = q.group_id LEFT JOIN account b ON b.id = q.requested_by
                                     WHERE q.state = :s ORDER BY q.created_at LIMIT 500"""), {"s": state}).mappings().all()
        return [{**r, "created_at": r["created_at"].isoformat()} for r in rows]

    def decide(self, actor: str, request_id: str, approve: bool, ip: str | None = None) -> None:
        with self.db.transaction() as c:
            q = c.execute(text("SELECT kind, account_id::text AS aid, group_id::text AS gid, role, payload, "
                               "requested_by::text AS req FROM access_request WHERE id = CAST(:i AS uuid) AND state = 'pending' "
                               "FOR UPDATE"), {"i": as_uuid(request_id)}).one_or_none()
            if q is None:
                raise NotFound("This request was already decided or does not exist")
            if q.req == actor:
                raise Forbidden("Somebody else has to decide your own request")
            if approve and q.kind == "group":
                self._join(c, q.aid, q.gid)
            elif approve and q.kind == "role":
                self._keep_one_admin(c, q.aid, self._roles(c, q.aid), q.role)
                self._write_role(c, q.aid, q.role)
            c.execute(text("UPDATE access_request SET state = :s, decided_by = CAST(:b AS uuid), decided_at = now(), "
                           "payload = '{}'::jsonb WHERE id = CAST(:i AS uuid)"),
                      {"s": "approved" if approve else "rejected", "b": actor, "i": request_id})
            self.audit.record(actor, "approval." + ("approve" if approve else "reject"), q.aid, client_ip=ip, conn=c,
                              details={"kind": q.kind, "group_id": q.gid, "role": q.role, "requested_by": q.req})
        if approve and q.kind == "password_reset":
            self.auth.apply_password_hash(q.aid, q.payload["password_hash"])
        if approve and q.kind == "role":
            self.cache.invalidate(q.aid)
            self.auth.sessions.revoke_account(q.aid)
