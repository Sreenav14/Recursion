"""Persist bounded draft research and its replayable model results."""

from alembic import op

revision = "0024_research_rounds"
down_revision = "0023_development_reviews"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.draft_research (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            run_id uuid NOT NULL DEFAULT gen_random_uuid(),
            max_rounds integer NOT NULL CHECK (max_rounds BETWEEN 1 AND 3),
            rounds_completed integer NOT NULL DEFAULT 0 CHECK (rounds_completed BETWEEN 0 AND max_rounds),
            status text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'paused', 'completed', 'failed')),
            stop_reason text,
            results jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(results) = 'array'),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id),
            FOREIGN KEY (workspace_id, project_id, campaign_id)
                REFERENCES ar.campaigns (workspace_id, project_id, id),
            CHECK ((status IN ('running', 'paused')) = (stop_reason IS NULL))
        );
        CREATE TABLE ar.research_call_results (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            operation_key text NOT NULL,
            reservation_id uuid NOT NULL,
            request_sha256 ar.sha256 NOT NULL,
            value jsonb NOT NULL CHECK (jsonb_typeof(value) = 'object'),
            PRIMARY KEY (workspace_id, project_id, campaign_id, operation_key),
            FOREIGN KEY (workspace_id, project_id, campaign_id, reservation_id)
                REFERENCES ar.budget_reservations (workspace_id, project_id, campaign_id, id)
        );
        ALTER TABLE ar.draft_research ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.draft_research FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.research_call_results ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.research_call_results FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.draft_research TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        CREATE POLICY tenant_scope ON ar.research_call_results TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT, INSERT ON ar.draft_research, ar.research_call_results TO ar_control;
        GRANT UPDATE (rounds_completed, status, stop_reason, results) ON ar.draft_research TO ar_control
    """)


def downgrade():
    op.execute("DROP TABLE ar.research_call_results, ar.draft_research")
