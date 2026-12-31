"""model_upload: resumable uploads of model files

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_upload",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(128), nullable=False),
        sa.Column("licence", sa.String(255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("sha256", sa.String(64)),
        sa.Column("received_bytes", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("state", sa.String(16), nullable=False, server_default="uploading"),
        sa.Column("error", sa.Text),
        sa.Column("runtime_name", sa.String(255)),
        sa.Column("model_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("model.id", ondelete="SET NULL")),
        sa.Column("created_by", postgresql.UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("state IN ('uploading','verifying','importing','ready','failed')", name="ck_model_upload_state"),
        sa.CheckConstraint("received_bytes >= 0 AND received_bytes <= size_bytes", name="ck_model_upload_received"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON model_upload TO es_app")


def downgrade() -> None:
    op.drop_table("model_upload")
