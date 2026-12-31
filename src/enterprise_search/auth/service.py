"""Local sign-in: password, lockout, second factor for privileged accounts, sessions (R15)."""
import base64
import json
import secrets
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote

from sqlalchemy import text

from enterprise_search.audit.service import AuditService
from enterprise_search.auth import lockout
from enterprise_search.auth.passwords import (
    DUMMY_HASH,
    MAX_LEN,
    hash_password,
    matching_counter,
    validate_password,
    verify_password,
)
from enterprise_search.auth.sessions import SessionService
from enterprise_search.authz.defaults import join_everyone
from enterprise_search.authz.roles import Role, validate_role_assignment
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import Busy, Conflict, NotFound, Unauthenticated, ValidationFailed
from enterprise_search.common.ports.protocols import SecretStore

MFA_ROLES = frozenset({Role.ADMIN.value, Role.DATA_SECURITY.value})
SETUP_TTL_S = 600
_BAD_LOGIN = "The username or password is not correct"
_BAD_CODE = [{"field": "code", "reason": "invalid"}]


@dataclass(frozen=True)
class LoginResult:
    account_id: str
    token: str | None = None
    setup_token: str | None = None  # set when a second factor must be enrolled first
    mfa_secret: str | None = None
    otpauth_uri: str | None = None


class AuthService:
    def __init__(self, db: Database, sessions: SessionService, audit: AuditService, secret_store: SecretStore, *,
                 require_mfa: bool = True, ttl: Callable[[], int] | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC), max_parallel_hashes: int = 2) -> None:
        self.db, self.sessions, self.audit, self.secrets = db, sessions, audit, secret_store
        self.require_mfa, self._ttl, self._clock = require_mfa, ttl, clock
        self._hash_slots = threading.BoundedSemaphore(max_parallel_hashes)  # each Argon2 hash uses about 64 MB

    # --- accounts -------------------------------------------------------------------------------
    def create_local_account(self, username: str, password: str, roles: Iterable[str]) -> str:
        roles = sorted({Role(r).value for r in roles})
        validate_role_assignment([], roles)
        name = username.strip()
        if not 1 <= len(name) <= 255 or any(ord(ch) < 32 for ch in name):
            raise ValidationFailed("Username is not valid", details=[{"field": "username", "reason": "invalid"}])
        hashed = hash_password(password)
        with self.db.transaction() as c:
            uid = c.execute(text("INSERT INTO account (type, username, password_hash) VALUES ('local', :u, :p) "
                                 "ON CONFLICT (username) DO NOTHING RETURNING id::text"),
                            {"u": name, "p": hashed}).scalar_one_or_none()
            if uid is None:
                raise Conflict("That username is already taken", details=[{"field": "username", "reason": "taken"}])
            for r in roles:
                c.execute(text("INSERT INTO role_assignment (account_id, role) VALUES (CAST(:a AS uuid), :r)"),
                          {"a": uid, "r": r})
            join_everyone(c, uid)
        return str(uid)

    def load_roles(self, account_id: str) -> list[str]:
        with self.db.transaction() as c:
            return [r[0] for r in c.execute(text(
                "SELECT r.role FROM role_assignment r JOIN account a ON a.id = r.account_id "
                "WHERE a.id = CAST(:a AS uuid) AND a.status = 'active' ORDER BY 1"), {"a": account_id})]

    def load_groups(self, account_id: str) -> list[str]:
        with self.db.transaction() as c:
            return [r[0] for r in c.execute(text(
                "SELECT group_id::text FROM group_membership WHERE account_id = CAST(:a AS uuid) ORDER BY 1"),
                {"a": account_id})]

    def _issue(self, account_id: str, roles: list[str]) -> str:
        if self._ttl:
            self.sessions.ttl = self._ttl()
        return self.sessions.issue(account_id, roles, self.load_groups(account_id))

    # --- sign in --------------------------------------------------------------------------------
    def _verify(self, stored: str, password: str) -> bool:
        if not self._hash_slots.acquire(timeout=5):
            raise Busy("Sign-in is busy. Try again in a moment", retry_after_seconds=5)
        try:
            return verify_password(stored, password)
        finally:
            self._hash_slots.release()

    def login(self, username: str, password: str, code: str | None = None, client_ip: str | None = None) -> LoginResult:
        now = self._clock()
        with self.db.transaction() as c:
            row = c.execute(text("SELECT id::text, password_hash, failed_attempts, first_failure_at, locked_until, "
                                 "mfa_secret_ref FROM account WHERE username = :u AND type = 'local' AND status = 'active'"),
                            {"u": username.strip()}).one_or_none()
        # The hash is always computed, so a missing or locked account takes as long as a wrong password.
        ok = len(password) <= MAX_LEN and self._verify(row.password_hash if row else DUMMY_HASH, password)
        if row is None:
            self.audit.record(None, "auth.login", outcome="failure", client_ip=client_ip, details={"reason": "unknown"})
            raise Unauthenticated(_BAD_LOGIN)
        state = lockout.LoginState(row.failed_attempts, row.first_failure_at, row.locked_until)
        if state.is_locked(now):
            self.audit.record(row.id, "auth.login", outcome="failure", client_ip=client_ip, details={"reason": "locked"})
            raise Unauthenticated(_BAD_LOGIN)
        if not ok:
            self._failure(row.id, client_ip, "password")
            raise Unauthenticated(_BAD_LOGIN)
        roles = self.load_roles(row.id)
        if row.mfa_secret_ref:
            if not code:
                raise Unauthenticated("Enter the code from your authenticator app",
                                      details=[{"field": "code", "reason": "required"}])
            if not self._use_code(row.id, self.secrets.get(row.mfa_secret_ref), code):
                self._failure(row.id, client_ip, "code")
                raise Unauthenticated("That code is not correct or was already used", details=_BAD_CODE)
        elif self.require_mfa and MFA_ROLES & set(roles):
            return self._begin_setup(row.id, username.strip())
        return self._success(row.id, roles, client_ip)

    def _success(self, account_id: str, roles: list[str], client_ip: str | None) -> LoginResult:
        with self.db.transaction() as c:
            c.execute(text("UPDATE account SET failed_attempts = 0, first_failure_at = NULL, locked_until = NULL "
                           "WHERE id = CAST(:a AS uuid)"), {"a": account_id})
            self.audit.record(account_id, "auth.login", client_ip=client_ip, conn=c)
        return LoginResult(account_id, self._issue(account_id, roles))

    def _failure(self, account_id: str, client_ip: str | None, reason: str) -> None:
        with self.db.transaction() as c:  # the row lock counts parallel attempts one by one
            r = c.execute(text("SELECT failed_attempts, first_failure_at, locked_until FROM account "
                               "WHERE id = CAST(:a AS uuid) FOR UPDATE"), {"a": account_id}).one()
            st, locked = lockout.on_failure(lockout.LoginState(*r), self._clock())
            c.execute(text("UPDATE account SET failed_attempts = :n, first_failure_at = :f, locked_until = :l "
                           "WHERE id = CAST(:a AS uuid)"),
                      {"n": st.failed_attempts, "f": st.first_failure_at, "l": st.locked_until, "a": account_id})
            self.audit.record(account_id, "auth.login", outcome="failure", client_ip=client_ip,
                              details={"reason": reason, "locked": locked}, conn=c)

    # --- second factor --------------------------------------------------------------------------
    def _use_code(self, account_id: str, secret: str, code: str) -> bool:
        code = code.replace(" ", "")
        with self.db.transaction() as c:
            last = c.execute(text("SELECT mfa_last_counter FROM account WHERE id = CAST(:a AS uuid) FOR UPDATE"),
                             {"a": account_id}).scalar_one()
            step = matching_counter(secret, code, last, self._clock().timestamp())
            if step is None:
                return False
            c.execute(text("UPDATE account SET mfa_last_counter = :s WHERE id = CAST(:a AS uuid)"),
                      {"s": step, "a": account_id})
        return True

    def _begin_setup(self, account_id: str, username: str) -> LoginResult:
        secret = base64.b32encode(secrets.token_bytes(20)).decode()
        token = secrets.token_urlsafe(32)
        self.sessions.kv.set(f"mfa_setup:{token}", json.dumps({"a": account_id, "s": secret, "t": time.time()}), SETUP_TTL_S)
        uri = f"otpauth://totp/{quote('Findex:' + username)}?secret={secret}&issuer=Findex"
        return LoginResult(account_id, setup_token=token, mfa_secret=secret, otpauth_uri=uri)

    def complete_setup(self, setup_token: str, code: str, client_ip: str | None = None) -> LoginResult:
        raw = self.sessions.kv.get(f"mfa_setup:{setup_token}")
        if raw is None:
            raise Unauthenticated("This setup has expired. Sign in again")
        d = json.loads(raw)
        aid, secret = str(d["a"]), str(d["s"])
        with self.db.transaction() as c:
            r = c.execute(text("SELECT mfa_secret_ref, locked_until FROM account WHERE id = CAST(:a AS uuid)"),
                          {"a": aid}).one_or_none()
        if r is None or r.mfa_secret_ref or (r.locked_until and self._clock() < r.locked_until):
            raise Unauthenticated("This setup is no longer valid. Sign in again")
        if not self._use_code(aid, secret, code):
            self._failure(aid, client_ip, "code")
            raise Unauthenticated("That code is not correct", details=_BAD_CODE)
        self.sessions.kv.delete(f"mfa_setup:{setup_token}")
        ref = f"mfa:{aid}"
        self.secrets.put(ref, secret)
        with self.db.transaction() as c:
            c.execute(text("UPDATE account SET mfa_secret_ref = :r WHERE id = CAST(:a AS uuid)"), {"r": ref, "a": aid})
            self.audit.record(aid, "auth.mfa_enrolled", client_ip=client_ip, conn=c)
        return self._success(aid, self.load_roles(aid), client_ip)

    def reset_mfa(self, username: str) -> None:
        """Only from the server's command line: whoever can run it already controls the server."""
        with self.db.transaction() as c:
            uid = c.execute(text("UPDATE account SET mfa_secret_ref = NULL, mfa_last_counter = NULL WHERE username = :u "
                                 "RETURNING id::text"), {"u": username}).scalar_one_or_none()
            if uid is None:
                raise NotFound("No such account")
            c.execute(text("DELETE FROM secret WHERE ref = :r"), {"r": f"mfa:{uid}"})
            self.audit.record("command line", "auth.mfa_reset", uid, conn=c)
        self.sessions.revoke_account(uid)

    # --- passwords ------------------------------------------------------------------------------
    def change_password(self, account_id: str, current: str, new: str, client_ip: str | None = None) -> None:
        validate_password(new)
        with self.db.transaction() as c:
            stored = c.execute(text("SELECT password_hash FROM account WHERE id = CAST(:a AS uuid)"),
                               {"a": account_id}).scalar_one()
        if len(current) > MAX_LEN or not self._verify(stored, current):
            self._failure(account_id, client_ip, "password_change")
            raise ValidationFailed("The current password is not correct",
                                   details=[{"field": "current_password", "reason": "incorrect"}])
        self.apply_password_hash(account_id, hash_password(new))
        self.audit.record(account_id, "auth.password_change", account_id, client_ip=client_ip)

    def apply_password_hash(self, account_id: str, hashed: str) -> None:
        with self.db.transaction() as c:
            c.execute(text("UPDATE account SET password_hash = :p, failed_attempts = 0, first_failure_at = NULL, "
                           "locked_until = NULL WHERE id = CAST(:a AS uuid)"), {"p": hashed, "a": account_id})
        self.sessions.revoke_account(account_id)
