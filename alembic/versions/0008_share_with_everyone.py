"""Share with everyone by default: one-time backfill

Creates the "everyone" group if needed, puts every existing account in it, and shares every data source that has no
access policy at all with it. Sources and accounts that already have groups keep them, and their documents are not
touched. Changed documents get an acl_update job, which the scheduler publishes to the workers.

Revision ID: 0008
Revises: 0007
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("INSERT INTO acl_group (name) VALUES ('everyone') ON CONFLICT (name) DO NOTHING")
    op.execute("""INSERT INTO group_membership (account_id, group_id, source)
                  SELECT a.id, g.id, 'platform' FROM account a CROSS JOIN acl_group g WHERE g.name = 'everyone'
                  ON CONFLICT DO NOTHING""")
    op.execute("""CREATE TEMP TABLE unshared ON COMMIT DROP AS
                  SELECT s.id FROM data_source s WHERE NOT EXISTS (
                      SELECT 1 FROM acl_assignment x WHERE (x.scope_type = 'source' AND x.scope_ref = s.id::text)
                         OR (x.scope_type = 'folder' AND x.scope_ref LIKE s.id::text || ':%')
                         OR (x.scope_type = 'document' AND x.scope_ref IN (
                                SELECT d.id::text FROM document d WHERE d.data_source_id = s.id)))""")
    op.execute("""INSERT INTO acl_assignment (scope_type, scope_ref, group_id)
                  SELECT 'source', u.id::text, g.id FROM unshared u CROSS JOIN acl_group g WHERE g.name = 'everyone'
                  ON CONFLICT DO NOTHING""")
    op.execute("""INSERT INTO document_acl (document_id, group_ids, acl_version)
                  SELECT d.id, ARRAY[g.id], 1 FROM document d JOIN unshared u ON u.id = d.data_source_id
                  CROSS JOIN acl_group g WHERE g.name = 'everyone'
                  ON CONFLICT (document_id) DO UPDATE SET group_ids = EXCLUDED.group_ids,
                                                          acl_version = document_acl.acl_version + 1""")
    op.execute("""INSERT INTO ingestion_job (kind, data_source_id, document_id)
                  SELECT 'acl_update', d.data_source_id, d.id FROM document d JOIN unshared u ON u.id = d.data_source_id
                  WHERE d.deleted_at IS NULL""")


def downgrade() -> None:
    pass  # a data backfill: memberships and policies are left as they are
