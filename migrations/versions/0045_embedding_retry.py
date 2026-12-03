"""Keep known hosted embedding declines distinct from uncertain dispatches."""

from alembic import op

revision = "0045_embedding_retry"
down_revision = "0044_holdout_download"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.embedding_operations
            ADD COLUMN retry_parent ar.sha256,
            ADD COLUMN attempt_no smallint NOT NULL DEFAULT 1 CHECK (attempt_no BETWEEN 1 AND 3),
            ADD COLUMN declined_retry_at timestamptz,
            ADD CHECK ((retry_parent IS NULL) = (attempt_no = 1)),
            ADD CHECK (declined_retry_at IS NULL OR (settled_tokens = 0 AND settled_micros = 0));
        CREATE UNIQUE INDEX embedding_retry_parent_idx
            ON ar.embedding_operations (workspace_id, project_id, retry_parent, attempt_no)
            WHERE retry_parent IS NOT NULL;
        GRANT UPDATE (retry_parent, attempt_no, declined_retry_at) ON ar.embedding_operations TO ar_control
    """)


def downgrade():
    op.execute("""
        DROP INDEX ar.embedding_retry_parent_idx;
        ALTER TABLE ar.embedding_operations DROP COLUMN retry_parent, DROP COLUMN attempt_no,
            DROP COLUMN declined_retry_at
    """)
