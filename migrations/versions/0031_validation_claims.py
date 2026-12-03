"""Persist bounded evaluator claims independently of immutable scores."""

from alembic import op

revision = "0031_validation_claims"
down_revision = "0030_outbox_leases"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.validation_claims (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            attempt_id uuid NOT NULL,
            token uuid NOT NULL,
            attempt_count smallint NOT NULL CHECK (attempt_count BETWEEN 1 AND 3),
            available_at timestamptz NOT NULL,
            status text NOT NULL CHECK (status IN ('leased', 'retry', 'scored', 'failed')),
            last_error text CHECK (last_error IN ('invalid_input', 'storage_unavailable', 'lease_expired')),
            PRIMARY KEY (workspace_id, project_id, campaign_id, attempt_id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id)
                REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id)
        );
        ALTER TABLE ar.validation_claims ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.validation_claims FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.validation_claims TO ar_evaluator, ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT ON ar.validation_claims TO ar_control, ar_evaluator;
        GRANT INSERT ON ar.validation_claims TO ar_evaluator;
        GRANT UPDATE (token, attempt_count, available_at, status, last_error) ON ar.validation_claims TO ar_evaluator
    """)


def downgrade():
    op.execute("DROP TABLE ar.validation_claims")
