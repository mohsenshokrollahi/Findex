"""token_usage: tokens used by each answered question

Kept apart from message, so deleting a conversation does not change the usage totals. Rows go when the account is
deleted, or with a data subject deletion request.

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "token_usage",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("account.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("model_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("model.id", ondelete="SET NULL")),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("message.id", ondelete="SET NULL")),
        sa.Column("prompt_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("estimated", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("prompt_tokens >= 0 AND completion_tokens >= 0", name="ck_token_usage_non_negative"),
    )
    op.create_index("ix_token_usage_created_at", "token_usage", ["created_at"])
    op.create_index("ix_token_usage_account_created", "token_usage", ["account_id", "created_at"])
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON token_usage TO es_app")


def downgrade() -> None:
    op.drop_table("token_usage")
