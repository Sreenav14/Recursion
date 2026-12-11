"""Persist approved research runs and fenced evidence for bundled fixture lanes."""

from alembic import op

revision = "0055_research_fixture_runs"
down_revision = "0054_research_intake"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.research_runs (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            approved_by uuid NOT NULL REFERENCES ar.users(id),
            plan_sha256 ar.sha256 NOT NULL,
            fixture_sha256 ar.sha256 NOT NULL,
            investigation_job_id uuid NOT NULL,
            experiment_job_id uuid NOT NULL,
            investigation_evidence jsonb CHECK (jsonb_typeof(investigation_evidence) = 'object'),
            experiment_evidence jsonb CHECK (jsonb_typeof(experiment_evidence) = 'object'),
            approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, project_id, plan_id),
            FOREIGN KEY (workspace_id, project_id, plan_id)
                REFERENCES ar.research_intakes(workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, investigation_job_id)
                REFERENCES ar.jobs(workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, experiment_job_id)
                REFERENCES ar.jobs(workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, investigation_job_id),
            UNIQUE (workspace_id, project_id, experiment_job_id),
            CHECK (investigation_job_id <> experiment_job_id)
        );
        ALTER TABLE ar.research_runs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.research_runs FORCE ROW LEVEL SECURITY;
        CREATE POLICY repository_fixture_scope ON ar.research_runs TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.research_runs FROM PUBLIC;
        GRANT SELECT, INSERT ON ar.research_runs TO ar_control;
        GRANT UPDATE (investigation_evidence, experiment_evidence) ON ar.research_runs TO ar_control
    """)
    op.execute("""
        CREATE FUNCTION ar.requeue_repository_fixture_jobs(p_workspace uuid, p_project uuid, p_type text)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context()
                OR p_type IS NULL OR p_type NOT IN ('repository_fixture_investigation', 'repository_fixture_experiment') THEN
                RAISE EXCEPTION 'invalid fixture reconciliation scope' USING ERRCODE = '42501';
            END IF;
            WITH expired AS (
                SELECT id FROM ar.jobs
                WHERE (workspace_id, project_id) = (p_workspace, p_project)
                    AND job_type = p_type AND (status = 'reconciling'
                        OR (status = 'running' AND lease_until <= clock_timestamp()))
                ORDER BY updated_at, id LIMIT 20 FOR UPDATE SKIP LOCKED
            )
            UPDATE ar.jobs j SET
                status = CASE WHEN j.attempt_count < j.max_attempts THEN 'queued' ELSE 'failed' END,
                lease_owner = NULL, lease_until = NULL, fencing_token = j.fencing_token + 1,
                last_error_code = 'lease_expired', updated_at = clock_timestamp()
            FROM expired WHERE (j.workspace_id, j.project_id, j.id) = (p_workspace, p_project, expired.id);
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.requeue_repository_fixture_jobs(uuid, uuid, text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.requeue_repository_fixture_jobs(uuid, uuid, text) TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_runs IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_runs NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.research_runs) THEN
                RAISE EXCEPTION 'archive repository fixture runs before downgrading';
            END IF;
        END $$;
        DROP FUNCTION ar.requeue_repository_fixture_jobs(uuid, uuid, text);
        DROP TABLE ar.research_runs
    """)
