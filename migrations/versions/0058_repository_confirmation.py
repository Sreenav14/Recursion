"""Queue and publish repository confirmation with the existing evaluator role."""

from alembic import op

revision = "0058_repository_confirmation"
down_revision = "0057_research_run_controls"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_runs
            ADD COLUMN confirmation_required boolean NOT NULL DEFAULT false,
            ADD COLUMN confirmation_job_id uuid,
            ADD COLUMN confirmation_evidence jsonb CHECK (jsonb_typeof(confirmation_evidence) = 'object'),
            ADD FOREIGN KEY (workspace_id, project_id, confirmation_job_id)
                REFERENCES ar.jobs(workspace_id, project_id, id),
            ADD UNIQUE (workspace_id, project_id, confirmation_job_id),
            ADD CHECK (confirmation_job_id IS NULL OR confirmation_required),
            ADD CHECK (confirmation_evidence IS NULL OR confirmation_job_id IS NOT NULL);
        GRANT UPDATE (confirmation_job_id) ON ar.research_runs TO ar_control;
        REVOKE INSERT ON ar.research_runs FROM ar_control;
        GRANT INSERT (workspace_id, project_id, plan_id, approved_by, plan_sha256, fixture_sha256,
            investigation_job_id, experiment_job_id, confirmation_required) ON ar.research_runs TO ar_control;

        CREATE FUNCTION ar.claim_repository_confirmation(p_workspace uuid, p_project uuid, p_owner text)
        RETURNS TABLE (job_id uuid, fence bigint, fixture_digest text, fixture_id text, candidate text, project_active boolean)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE project_state text;
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'invalid repository evaluator scope' USING ERRCODE = '42501';
            END IF;
            SELECT p.status INTO project_state FROM ar.projects p
                WHERE (p.workspace_id, p.id) = (p_workspace, p_project) FOR SHARE;
            IF project_state IS NULL OR project_state NOT IN ('active', 'archived') THEN RETURN; END IF;

            WITH expired AS (
                SELECT j.id FROM ar.jobs j
                WHERE (j.workspace_id, j.project_id) = (p_workspace, p_project)
                    AND j.job_type = 'repository_fixture_confirmation'
                    AND (j.status = 'reconciling' OR (j.status = 'running' AND j.lease_until <= clock_timestamp()))
                ORDER BY j.updated_at, j.id LIMIT 20 FOR UPDATE SKIP LOCKED
            )
            UPDATE ar.jobs j SET
                status = CASE WHEN j.attempt_count < j.max_attempts THEN 'queued' ELSE 'failed' END,
                lease_owner = NULL, lease_until = NULL, fencing_token = j.fencing_token + 1,
                last_error_code = 'lease_expired', updated_at = clock_timestamp()
            FROM expired WHERE (j.workspace_id, j.project_id, j.id) = (p_workspace, p_project, expired.id);

            IF project_state = 'active' AND EXISTS (
                SELECT 1 FROM ar.research_runs r JOIN ar.jobs j
                  ON (j.workspace_id, j.project_id, j.id) = (r.workspace_id, r.project_id, r.confirmation_job_id)
                WHERE (r.workspace_id, r.project_id) = (p_workspace, p_project) AND r.control_state = 'paused'
                    AND j.status IN ('queued', 'running', 'reconciling')
            ) THEN RETURN; END IF;

            RETURN QUERY SELECT claimed.id, claimed.fencing_token, r.fixture_sha256::text,
                i.plan->>'fixture', r.experiment_evidence->>'selected_candidate', project_state = 'active'
            FROM ar.claim_job(p_workspace, p_project, ARRAY['repository_fixture_confirmation'], p_owner, 60) claimed
            JOIN ar.research_runs r ON (r.workspace_id, r.project_id, r.confirmation_job_id) =
                (claimed.workspace_id, claimed.project_id, claimed.id)
            JOIN ar.research_intakes i ON (i.workspace_id, i.project_id, i.id) = (r.workspace_id, r.project_id, r.plan_id);
        END;
        $$;

        CREATE FUNCTION ar.finish_repository_confirmation(p_workspace uuid, p_project uuid, p_job uuid,
            p_owner text, p_fence bigint, p_error text, p_receipt jsonb)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE project_state text;
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'invalid repository evaluator scope' USING ERRCODE = '42501';
            END IF;
            SELECT p.status INTO project_state FROM ar.projects p
                WHERE (p.workspace_id, p.id) = (p_workspace, p_project) FOR SHARE;
            IF project_state IS DISTINCT FROM 'active' THEN p_error := 'project_unavailable'; END IF;
            IF NOT EXISTS (
                SELECT 1 FROM ar.research_runs r JOIN ar.jobs j
                  ON (j.workspace_id, j.project_id, j.id) = (r.workspace_id, r.project_id, r.confirmation_job_id)
                WHERE (r.workspace_id, r.project_id, r.confirmation_job_id) = (p_workspace, p_project, p_job)
                    AND j.job_type = 'repository_fixture_confirmation' AND r.control_state <> 'cancelled'
            ) THEN RETURN false; END IF;
            IF p_error IS NULL AND (jsonb_typeof(p_receipt) IS DISTINCT FROM 'object' OR pg_column_size(p_receipt) > 262144) THEN
                RAISE EXCEPTION 'invalid repository confirmation receipt' USING ERRCODE = '22023';
            END IF;
            IF NOT ar.finish_job(p_workspace, p_project, p_job, p_owner, p_fence,
                CASE WHEN p_error IS NULL THEN 'succeeded' ELSE 'failed' END, p_error) THEN RETURN false; END IF;
            IF p_error IS NULL THEN
                UPDATE ar.research_runs r SET confirmation_evidence = p_receipt
                WHERE (r.workspace_id, r.project_id, r.confirmation_job_id) = (p_workspace, p_project, p_job)
                    AND r.confirmation_evidence IS NULL;
                IF NOT FOUND THEN RAISE EXCEPTION 'repository confirmation receipt already exists'; END IF;
            END IF;
            RETURN true;
        END;
        $$;

        CREATE FUNCTION ar.cancel_repository_confirmation(p_workspace uuid, p_project uuid, p_plan uuid)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'invalid repository cancellation scope' USING ERRCODE = '42501';
            END IF;
            UPDATE ar.jobs j SET status = 'cancelled', lease_owner = NULL, lease_until = NULL,
                fencing_token = j.fencing_token + 1, last_error_code = NULL, updated_at = clock_timestamp()
            FROM ar.research_runs r
            WHERE (r.workspace_id, r.project_id, r.plan_id) = (p_workspace, p_project, p_plan)
                AND r.control_state = 'cancelled'
                AND (j.workspace_id, j.project_id, j.id) = (r.workspace_id, r.project_id, r.confirmation_job_id)
                AND j.job_type = 'repository_fixture_confirmation' AND j.status IN ('queued', 'running', 'reconciling');
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.claim_repository_confirmation(uuid, uuid, text),
            ar.finish_repository_confirmation(uuid, uuid, uuid, text, bigint, text, jsonb),
            ar.cancel_repository_confirmation(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.claim_repository_confirmation(uuid, uuid, text),
            ar.finish_repository_confirmation(uuid, uuid, uuid, text, bigint, text, jsonb) TO ar_evaluator;
        GRANT EXECUTE ON FUNCTION ar.cancel_repository_confirmation(uuid, uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_runs IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_runs NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.research_runs WHERE confirmation_required) THEN
                RAISE EXCEPTION 'archive repository confirmation runs before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.research_runs FORCE ROW LEVEL SECURITY;
        DROP FUNCTION ar.claim_repository_confirmation(uuid, uuid, text),
            ar.finish_repository_confirmation(uuid, uuid, uuid, text, bigint, text, jsonb),
            ar.cancel_repository_confirmation(uuid, uuid, uuid);
        ALTER TABLE ar.research_runs DROP COLUMN confirmation_evidence,
            DROP COLUMN confirmation_job_id, DROP COLUMN confirmation_required;
        GRANT INSERT ON ar.research_runs TO ar_control
    """)
