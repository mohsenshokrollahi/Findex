"""document.status_reason

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document", sa.Column("status_reason", sa.Text))
    op.add_column("document", sa.Column("indexed_version", sa.Integer))


def downgrade() -> None:
    op.drop_column("document", "indexed_version")
    op.drop_column("document", "status_reason")
