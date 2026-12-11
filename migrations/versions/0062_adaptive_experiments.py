"""Persist the adaptive candidate attempt separately from the first attempt."""

from alembic import op

revision = "0062_adaptive_experiments"
down_revision = "0061_repository_specialists"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_runs ADD COLUMN adaptive_job_id uuid,
            ADD COLUMN adaptive_evidence jsonb CHECK (jsonb_typeof(adaptive_evidence) = 'object'),
            ADD FOREIGN KEY (workspace_id, project_id, adaptive_job_id) REFERENCES ar.jobs(workspace_id, project_id, id),
            ADD UNIQUE (workspace_id, project_id, adaptive_job_id),
            ADD CHECK (adaptive_job_id IS NULL OR (fixture_sha256 IS NOT NULL AND confirmation_required
                AND adaptive_job_id NOT IN (experiment_job_id, investigation_job_id))),
            ADD CHECK (adaptive_evidence IS NULL OR adaptive_job_id IS NOT NULL);
        GRANT UPDATE (adaptive_job_id, adaptive_evidence) ON ar.research_runs TO ar_control;

        CREATE FUNCTION ar.adaptive_repository_candidate(w uuid, p uuid, p_job uuid, p_owner text, p_fence bigint)
        RETURNS text LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT r.adaptive_evidence->>'selected_candidate' FROM ar.research_runs r
            JOIN ar.jobs c ON (c.workspace_id, c.project_id, c.id) = (r.workspace_id, r.project_id, r.confirmation_job_id)
            JOIN ar.jobs a ON (a.workspace_id, a.project_id, a.id) = (r.workspace_id, r.project_id, r.adaptive_job_id)
            WHERE w = ar.workspace_context() AND (r.workspace_id, r.project_id, c.id) = (w, p, p_job)
                AND r.control_state <> 'cancelled' AND c.lease_owner = p_owner AND c.fencing_token = p_fence
                AND c.status = 'running' AND c.lease_until > clock_timestamp()
                AND a.status = 'succeeded' AND a.job_type = 'repository_fixture_experiment'
                AND r.adaptive_evidence->>'status' = 'awaiting_confirmation'
                AND r.adaptive_evidence->>'selected_candidate' = r.experiment_evidence->>'followup_candidate'
        $$;

        CREATE FUNCTION ar.cancel_repository_adaptive(w uuid, p uuid, plan uuid)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            UPDATE ar.jobs j SET status = 'cancelled', lease_owner = NULL, lease_until = NULL,
                fencing_token = fencing_token + 1, last_error_code = NULL, updated_at = clock_timestamp()
            FROM ar.research_runs r
            WHERE w = ar.workspace_context() AND (r.workspace_id, r.project_id, r.plan_id) = (w, p, plan)
                AND r.control_state = 'cancelled'
                AND (j.workspace_id, j.project_id, j.id) = (r.workspace_id, r.project_id, r.adaptive_job_id)
                AND j.job_type = 'repository_fixture_experiment' AND j.status IN ('queued', 'running', 'reconciling')
        $$;
        REVOKE ALL ON FUNCTION ar.adaptive_repository_candidate(uuid, uuid, uuid, text, bigint),
            ar.cancel_repository_adaptive(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.adaptive_repository_candidate(uuid, uuid, uuid, text, bigint) TO ar_evaluator;
        GRANT EXECUTE ON FUNCTION ar.cancel_repository_adaptive(uuid, uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_runs IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_runs NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.research_runs WHERE adaptive_job_id IS NOT NULL) THEN
                RAISE EXCEPTION 'archive adaptive experiments before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.research_runs FORCE ROW LEVEL SECURITY;
        DROP FUNCTION ar.adaptive_repository_candidate(uuid, uuid, uuid, text, bigint),
            ar.cancel_repository_adaptive(uuid, uuid, uuid);
        ALTER TABLE ar.research_runs DROP COLUMN adaptive_job_id, DROP COLUMN adaptive_evidence
    """)
