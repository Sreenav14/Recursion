"""Persist scoped specialist identities, task claims and completed findings."""

from alembic import op

revision = "0005_research_tasks"
down_revision = "0004_job_leases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE ar.agents (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            parent_agent_id uuid,
            role text NOT NULL,
            objective text NOT NULL,
            model_provider text NOT NULL,
            model_id text NOT NULL,
            model_profile text NOT NULL,
            prompt_version text NOT NULL,
            policy_version text NOT NULL,
            validated_spec jsonb NOT NULL CHECK (jsonb_typeof(validated_spec) = 'object'),
            approved_grants jsonb NOT NULL CHECK (jsonb_typeof(approved_grants) = 'object'),
            spec_sha256 ar.sha256 NOT NULL,
            delegation_depth integer NOT NULL CHECK (delegation_depth >= 0),
            status text NOT NULL CHECK (status IN ('created', 'active', 'retired', 'failed')),
            created_at timestamptz NOT NULL DEFAULT now(),
            retired_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, parent_agent_id)
                REFERENCES ar.agents (workspace_id, project_id, campaign_id, id),
            CHECK (parent_agent_id IS NULL OR parent_agent_id <> id)
        );
        CREATE TABLE ar.tasks (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            agent_id uuid,
            parent_task_id uuid,
            task_type text NOT NULL,
            objective text NOT NULL,
            input_payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(input_payload) = 'object'),
            result_summary jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(result_summary) = 'object'),
            result_artifact_id uuid,
            operation_key text NOT NULL,
            status text NOT NULL CHECK (status IN ('pending', 'queued', 'running', 'succeeded', 'failed', 'cancelled')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, agent_id)
                REFERENCES ar.agents (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, parent_task_id)
                REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, result_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, operation_key),
            CHECK (parent_task_id IS NULL OR parent_task_id <> id)
        );
        CREATE INDEX specialist_tasks_by_run ON ar.tasks
            (workspace_id, project_id, campaign_id, (input_payload->>'run_id'), operation_key)
            WHERE task_type = 'specialist';
        CREATE TRIGGER agent_identity BEFORE UPDATE ON ar.agents FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'parent_agent_id', 'role', 'objective',
            'model_provider', 'model_id', 'model_profile', 'prompt_version', 'policy_version',
            'validated_spec', 'approved_grants', 'spec_sha256', 'delegation_depth'
        );
        CREATE TRIGGER task_identity BEFORE UPDATE ON ar.tasks FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'agent_id', 'parent_task_id',
            'task_type', 'objective', 'input_payload', 'operation_key'
        );
        CREATE TRIGGER completed_task_identity BEFORE UPDATE ON ar.tasks FOR EACH ROW
        WHEN (OLD.status = 'succeeded') EXECUTE FUNCTION ar.protect_columns('status', 'result_summary', 'result_artifact_id');
        GRANT USAGE ON SCHEMA ar TO ar_research;
        GRANT SELECT (workspace_id, project_id, id, status) ON ar.campaigns TO ar_research;
        GRANT SELECT ON ar.agents, ar.tasks TO ar_control;
        GRANT SELECT, INSERT ON ar.agents, ar.tasks TO ar_research;
        GRANT UPDATE (status, retired_at) ON ar.agents TO ar_research;
        GRANT UPDATE (status, result_summary, updated_at) ON ar.tasks TO ar_research
    """)
    for table in ("agents", "tasks"):
        op.execute(f"ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_scope ON ar.{table} USING (workspace_id = ar.workspace_context()) "
                   "WITH CHECK (workspace_id = ar.workspace_context())")


def downgrade() -> None:
    op.execute("""
        DROP TABLE ar.tasks, ar.agents;
        REVOKE SELECT (workspace_id, project_id, id, status) ON ar.campaigns FROM ar_research;
        REVOKE USAGE ON SCHEMA ar FROM ar_research
    """)
