"""login-failure window and envelope-encrypted secret table

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("account", sa.Column("first_failure_at", sa.DateTime(timezone=True)))
    op.create_table(
        "secret",
        sa.Column("ref", sa.String(255), primary_key=True),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("wrapped_dek", sa.LargeBinary, nullable=False),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False),
        sa.Column("prev_wrapped_dek", sa.LargeBinary),
        sa.Column("prev_ciphertext", sa.LargeBinary),
        sa.Column("rotated_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON secret TO es_app")


def downgrade() -> None:
    op.drop_table("secret")
    op.drop_column("account", "first_failure_at")
