"""Data subject requests and retention (R21)."""
from typing import Any

from sqlalchemy import text

from enterprise_search.audit.service import AuditService
from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import NotFound


class PrivacyService:
    def __init__(self, db: Database, audit: AuditService) -> None:
        self.db, self.audit = db, audit

    def _subject(self, username: str) -> str:
        with self.db.transaction() as c:
            uid = c.execute(text("SELECT id::text FROM account WHERE username = :u"), {"u": username.strip()}).scalar_one_or_none()
        if uid is None:
            raise NotFound("No account with that username")
        return str(uid)

    def export(self, actor: str, username: str, ip: str | None = None) -> dict[str, Any]:
        uid = self._subject(username)
        q = {
            "account": "SELECT username, display_name, email, created_at::text FROM account WHERE id = CAST(:a AS uuid)",
            "roles": "SELECT role FROM role_assignment WHERE account_id = CAST(:a AS uuid)",
            "groups": "SELECT g.name FROM group_membership m JOIN acl_group g ON g.id = m.group_id WHERE m.account_id = CAST(:a AS uuid)",
            "messages": "SELECT v.title, m.role, m.content, m.created_at::text FROM message m JOIN conversation v ON "
                        "v.id = m.conversation_id WHERE v.account_id = CAST(:a AS uuid) ORDER BY m.created_at",
            "feedback": "SELECT f.rating, f.comment, f.created_at::text FROM feedback f JOIN message m ON m.id = f.message_id JOIN "
                        "conversation v ON v.id = m.conversation_id WHERE v.account_id = CAST(:a AS uuid)",
            "saved_searches": "SELECT name, query, filters FROM saved_search WHERE account_id = CAST(:a AS uuid)",
            "token_usage": "SELECT prompt_tokens, completion_tokens, created_at::text FROM token_usage WHERE account_id = CAST(:a AS uuid)",
            "activity": "SELECT ts_utc::text, action, target, outcome, client_ip FROM audit_log WHERE user_id = CAST(:a AS uuid) ORDER BY id",
        }
        with self.db.transaction() as c:
            data = {k: [dict(r) for r in c.execute(text(sql), {"a": uid}).mappings()] for k, sql in q.items()}
            self._log(c, actor, "access", uid, ip)
        return data

    def erase(self, actor: str, username: str, ip: str | None = None) -> dict[str, int]:
        """Conversations, feedback, saved searches and usage. The account itself and the audit log stay."""
        uid = self._subject(username)
        with self.db.transaction() as c:
            n = {t: c.execute(text(f"DELETE FROM {t} WHERE account_id = CAST(:a AS uuid)"), {"a": uid}).rowcount  # noqa: S608 (fixed names)
                 for t in ("token_usage", "saved_search", "conversation")}
            self._log(c, actor, "deletion", uid, ip)
        return n

    def _log(self, c: Any, actor: str, kind: str, uid: str, ip: str | None) -> None:
        c.execute(text("INSERT INTO dsr_request (type, subject_user_id, status, completed_at) VALUES (:t, CAST(:a AS uuid), 'completed', now())"),
                  {"t": kind, "a": uid})
        self.audit.record(actor, f"dsr.{kind}", uid, client_ip=ip, conn=c)

    def purge_conversations(self, days: int) -> int:
        with self.db.transaction() as c:
            return int(c.execute(text("""DELETE FROM conversation v WHERE COALESCE((SELECT max(created_at) FROM message WHERE
                                         conversation_id = v.id), v.created_at) < now() - make_interval(days => :d)"""), {"d": days}).rowcount)


def maintain_audit(maintenance: Database, days: int) -> int:
    """Adds upcoming monthly partitions and drops expired ones, through the only function this role may call."""
    with maintenance.transaction() as c:
        return int(c.execute(text("SELECT maintain_audit_log(:d)"), {"d": days}).scalar_one())
