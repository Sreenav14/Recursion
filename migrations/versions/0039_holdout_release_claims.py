"""Bound evaluator-owned release attempts for each sealed finalization."""

from alembic import op

revision = "0039_holdout_claims"
down_revision = "0038_research_digest"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE vault.holdout_release_claims (
            workspace_id uuid NOT NULL, project_id uuid NOT NULL, campaign_id uuid NOT NULL,
            finalization_id uuid NOT NULL, token uuid NOT NULL,
            attempt_count integer NOT NULL CHECK (attempt_count BETWEEN 1 AND 3),
            eligible_at timestamptz NOT NULL,
            PRIMARY KEY (workspace_id, project_id, campaign_id, finalization_id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id)
                REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id)
        );
        ALTER TABLE vault.holdout_release_claims ENABLE ROW LEVEL SECURITY;
        ALTER TABLE vault.holdout_release_claims FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON vault.holdout_release_claims TO ar_evaluator
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT, INSERT ON vault.holdout_release_claims TO ar_evaluator;
        GRANT UPDATE (token, attempt_count, eligible_at) ON vault.holdout_release_claims TO ar_evaluator
    """)


def downgrade():
    op.execute("DROP TABLE vault.holdout_release_claims")
