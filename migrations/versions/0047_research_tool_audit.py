"""Record the exact authorized tool context admitted for each specialist task."""

from alembic import op

revision = "0047_research_tool_audit"
down_revision = "0046_embedding_quota_windows"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.research_tool_audit (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            task_id uuid NOT NULL,
            tool_name text NOT NULL CHECK (tool_name IN ('get_baseline', 'get_experiment_history',
                'get_evaluation_failures', 'search_knowledge', 'get_source_excerpt', 'search_findings')),
            context_sha256 ar.sha256 NOT NULL,
            evidence_refs jsonb NOT NULL CHECK (jsonb_typeof(evidence_refs) = 'array'),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, task_id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, task_id)
                REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id)
        );
        ALTER TABLE ar.research_tool_audit ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.research_tool_audit FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.research_tool_audit TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT, INSERT ON ar.research_tool_audit TO ar_control
    """)


def downgrade():
    op.execute("DROP TABLE ar.research_tool_audit")
