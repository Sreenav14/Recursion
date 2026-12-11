"""Persist leased execution attempts for a fixed, trusted sandbox fixture."""

from alembic import op

revision = "0069_sandbox_fixture_attempts"
down_revision = "0068_objective_model_budget"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.sandbox_fixture_attempts (
            id uuid PRIMARY KEY,
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            status text NOT NULL DEFAULT 'queued' CHECK
                (status IN ('queued', 'running', 'reconciling', 'succeeded', 'failed', 'cancelled')),
            fence integer NOT NULL DEFAULT 0 CHECK (fence >= 0),
            lease_until timestamptz,
            cancel_requested boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            error_code text CHECK (error_code IN ('runtime_failure', 'worker_interrupted', 'deadline_exceeded')),
            receipt jsonb CHECK (jsonb_typeof(receipt) = 'object' AND octet_length(receipt::text) <= 30000),
            FOREIGN KEY (workspace_id, project_id, plan_id)
                REFERENCES ar.research_runs(workspace_id, project_id, plan_id),
            CHECK ((lease_until IS NOT NULL) = (status IN ('running', 'reconciling'))),
            CHECK ((receipt IS NOT NULL) = (status = 'succeeded'))
        );
        CREATE INDEX sandbox_fixture_scope ON ar.sandbox_fixture_attempts
            (workspace_id, project_id, plan_id, created_at DESC, id);
        CREATE INDEX sandbox_fixture_queue ON ar.sandbox_fixture_attempts (status, lease_until, created_at, id)
            WHERE status IN ('queued', 'running', 'reconciling');
        ALTER TABLE ar.sandbox_fixture_attempts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.sandbox_fixture_attempts FORCE ROW LEVEL SECURITY;
        REVOKE ALL ON ar.sandbox_fixture_attempts FROM PUBLIC;
        CREATE POLICY sandbox_fixture_project_read ON ar.sandbox_fixture_attempts TO ar_control
            USING (workspace_id = ar.workspace_context());
        CREATE POLICY sandbox_fixture_execution ON ar.sandbox_fixture_attempts TO ar_execution
            USING (true) WITH CHECK (true);
        GRANT SELECT ON ar.sandbox_fixture_attempts TO ar_execution, ar_control;
        GRANT INSERT (id, workspace_id, project_id, plan_id) ON ar.sandbox_fixture_attempts TO ar_execution;
        GRANT UPDATE (status, fence, lease_until, cancel_requested, updated_at, error_code, receipt)
            ON ar.sandbox_fixture_attempts TO ar_execution;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.sandbox_fixture_attempts IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.sandbox_fixture_attempts NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.sandbox_fixture_attempts) THEN
                RAISE EXCEPTION 'archive sandbox fixture attempts before downgrading';
            END IF;
        END $$;
        DROP TABLE ar.sandbox_fixture_attempts;
    """)
