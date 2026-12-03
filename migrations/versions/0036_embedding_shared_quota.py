"""Record account quotas on each verified provider embedding operation."""

from alembic import op

revision = "0036_embedding_shared_quota"
down_revision = "0035_retrieval_constraints"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.embedding_account_receipts (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            operation_key ar.sha256 NOT NULL,
            account_alias text NOT NULL,
            route_id text NOT NULL,
            rate_card_id uuid NOT NULL REFERENCES ar.model_rate_cards(id),
            request_window uuid NOT NULL REFERENCES ar.provider_quota_windows(id),
            token_window uuid NOT NULL REFERENCES ar.provider_quota_windows(id),
            reserved_tokens bigint NOT NULL CHECK (reserved_tokens > 0),
            used_tokens bigint CHECK (used_tokens >= 0),
            PRIMARY KEY (workspace_id, project_id, operation_key),
            FOREIGN KEY (workspace_id, project_id, operation_key)
                REFERENCES ar.embedding_operations (workspace_id, project_id, operation_key) ON UPDATE CASCADE,
            CHECK (request_window <> token_window)
        );
        ALTER TABLE ar.embedding_account_receipts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.embedding_account_receipts FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.embedding_account_receipts TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT, INSERT ON ar.embedding_account_receipts TO ar_control;
        GRANT UPDATE (used_tokens) ON ar.embedding_account_receipts TO ar_control
    """)


def downgrade():
    op.execute("DROP TABLE ar.embedding_account_receipts")
