"""Store supplemental provider quota windows for hosted embedding attempts."""

from alembic import op

revision = "0046_embedding_quota_windows"
down_revision = "0045_embedding_retry"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.embedding_quota_windows (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            operation_key ar.sha256 NOT NULL,
            dimension text NOT NULL CHECK (
                dimension IN ('requests_minute', 'requests_day', 'tokens_minute', 'tokens_day', 'concurrency')),
            quota_window_id uuid NOT NULL REFERENCES ar.provider_quota_windows(id),
            reserved_units bigint NOT NULL CHECK (reserved_units > 0),
            PRIMARY KEY (workspace_id, project_id, operation_key, dimension),
            FOREIGN KEY (workspace_id, project_id, operation_key)
                REFERENCES ar.embedding_account_receipts (workspace_id, project_id, operation_key) ON UPDATE CASCADE
        );
        ALTER TABLE ar.embedding_quota_windows ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.embedding_quota_windows FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.embedding_quota_windows TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT, INSERT ON ar.embedding_quota_windows TO ar_control
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.embedding_quota_windows extra
                JOIN ar.embedding_account_receipts receipt USING (workspace_id, project_id, operation_key)
                WHERE receipt.used_tokens IS NULL) THEN
                RAISE EXCEPTION 'Reconcile supplemental embedding quota receipts before downgrading.';
            END IF;
        END $$;
        DROP TABLE ar.embedding_quota_windows
    """)
