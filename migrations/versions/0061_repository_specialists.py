"""Store one evidence-triggered, fenced specialist follow-up per static review."""

from alembic import op

revision = "0061_repository_specialists"
down_revision = "0060_repository_static_review"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_runs
            ADD COLUMN specialist_job_id uuid,
            ADD COLUMN specialist_evidence jsonb CHECK (jsonb_typeof(specialist_evidence) = 'object'),
            ADD CONSTRAINT repository_specialist_job_fk FOREIGN KEY (workspace_id, project_id, specialist_job_id)
                REFERENCES ar.jobs(workspace_id, project_id, id),
            ADD UNIQUE (workspace_id, project_id, specialist_job_id),
            ADD CHECK (specialist_job_id IS NULL OR (analysis_sha256 IS NOT NULL
                AND specialist_job_id NOT IN (investigation_job_id, experiment_job_id))),
            ADD CHECK (specialist_evidence IS NULL OR specialist_job_id IS NOT NULL);
        GRANT UPDATE (specialist_job_id, specialist_evidence) ON ar.research_runs TO ar_control;

        CREATE FUNCTION ar.cancel_repository_specialists(p_workspace uuid, p_project uuid, p_plan uuid)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'invalid repository specialist scope' USING ERRCODE = '42501';
            END IF;
            UPDATE ar.jobs j SET status = 'cancelled', lease_owner = NULL, lease_until = NULL,
                fencing_token = fencing_token + 1, last_error_code = NULL, updated_at = clock_timestamp()
            FROM ar.research_runs r
            WHERE (r.workspace_id, r.project_id, r.plan_id) = (p_workspace, p_project, p_plan)
                AND r.control_state = 'cancelled' AND (j.workspace_id, j.project_id, j.id) =
                    (r.workspace_id, r.project_id, r.specialist_job_id)
                AND j.job_type = 'repository_fixture_investigation' AND j.status IN ('queued', 'running', 'reconciling');
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.cancel_repository_specialists(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.cancel_repository_specialists(uuid, uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_runs IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_runs NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.research_runs WHERE specialist_job_id IS NOT NULL) THEN
                RAISE EXCEPTION 'archive specialist follow-ups before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.research_runs FORCE ROW LEVEL SECURITY;
        DROP FUNCTION ar.cancel_repository_specialists(uuid, uuid, uuid);
        ALTER TABLE ar.research_runs DROP COLUMN specialist_job_id, DROP COLUMN specialist_evidence
    """)
