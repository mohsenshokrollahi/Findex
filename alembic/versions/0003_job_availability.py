"""ingestion_job.available_at for retry delays

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ingestion_job", sa.Column("available_at", sa.DateTime(timezone=True), nullable=False,
                                             server_default=sa.func.now()))
    op.add_column("ingestion_job", sa.Column("worker_id", sa.String(128)))
    op.add_column("ingestion_job", sa.Column("not_retryable", sa.Boolean, nullable=False, server_default="false"))
    op.create_index("ix_ingestion_job_queue", "ingestion_job", ["state", "available_at"])


def downgrade() -> None:
    op.drop_index("ix_ingestion_job_queue", "ingestion_job")
    op.drop_column("ingestion_job", "not_retryable")
    op.drop_column("ingestion_job", "worker_id")
    op.drop_column("ingestion_job", "available_at")
