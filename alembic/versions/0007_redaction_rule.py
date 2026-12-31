"""redaction_rule: text replaced before a document is stored, chunked and embedded

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "redaction_rule",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("pattern", sa.Text, nullable=False),
        sa.Column("replacement", sa.String(64), nullable=False, server_default="[REDACTED]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("pattern", name="uq_redaction_rule_pattern"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON redaction_rule TO es_app")


def downgrade() -> None:
    op.drop_table("redaction_rule")
