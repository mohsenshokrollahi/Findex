"""Findex hardening: approvals for restricted groups, second factor replay guard, narrow audit maintenance role

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("account", sa.Column("mfa_last_counter", sa.BigInteger))
    # Every group is restricted (membership needs a Data_Security approval) except the one everybody is in.
    op.add_column("acl_group", sa.Column("restricted", sa.Boolean, nullable=False, server_default="true"))
    op.execute("UPDATE acl_group SET restricted = false WHERE name = 'everyone'")
    op.add_column("data_source", sa.Column("last_scan_at", sa.DateTime(timezone=True)))
    op.add_column("data_source", sa.Column("last_error", sa.Text))
    op.add_column("citation", sa.Column("ordinal", sa.Integer))
    op.create_table(
        "access_request",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("account.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("group_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("acl_group.id", ondelete="CASCADE")),
        sa.Column("role", sa.String(16)),
        sa.Column("payload", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True)),
        sa.Column("decided_by", postgresql.UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('group','role','password_reset')", name="ck_access_request_kind"),
        sa.CheckConstraint("state IN ('pending','approved','rejected')", name="ck_access_request_state"),
    )
    op.create_index("ix_access_request_state", "access_request", ["state", "created_at"])
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON access_request TO es_app")

    # The scheduler needs to add and expire audit partitions. It gets exactly that, not the owner role.
    op.execute("""
        CREATE FUNCTION maintain_audit_log(retention_days int) RETURNS int LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
        DECLARE
            p record; dropped int := 0; cutoff date;
        BEGIN
            IF retention_days IS NULL OR retention_days < 1 THEN RAISE EXCEPTION 'retention_days must be at least 1'; END IF;
            FOR i IN 0..2 LOOP
                PERFORM ensure_audit_partition((date_trunc('month', now()) + make_interval(months => i))::date);
            END LOOP;
            cutoff := (now() - make_interval(days => retention_days))::date;
            FOR p IN SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
                     WHERE i.inhparent = 'public.audit_log'::regclass AND c.relname ~ '^audit_log_[0-9]{4}_[0-9]{2}$' LOOP
                IF to_date(right(p.relname, 7), 'YYYY_MM') + interval '1 month' <= cutoff THEN
                    EXECUTE format('DROP TABLE %I', p.relname); dropped := dropped + 1;
                END IF;
            END LOOP;
            RETURN dropped;
        END $$
    """)
    op.execute("REVOKE ALL ON FUNCTION maintain_audit_log(int) FROM PUBLIC")
    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'es_maintenance') THEN CREATE ROLE es_maintenance NOLOGIN; END IF;
        END $$
    """)
    op.execute("GRANT EXECUTE ON FUNCTION maintain_audit_log(int) TO es_maintenance")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS maintain_audit_log(int)")
    op.drop_table("access_request")
    op.drop_column("citation", "ordinal")
    op.drop_column("data_source", "last_error")
    op.drop_column("data_source", "last_scan_at")
    op.drop_column("acl_group", "restricted")
    op.drop_column("account", "mfa_last_counter")
