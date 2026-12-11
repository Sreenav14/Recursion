"""Persist research run controls and fence cancellation of fixture jobs."""

from alembic import op

revision = "0057_research_run_controls"
down_revision = "0056_research_campaign_links"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_runs
            ADD COLUMN control_state text NOT NULL DEFAULT 'running'
                CHECK (control_state IN ('running', 'paused', 'cancelled')),
            ADD COLUMN control_revision bigint NOT NULL DEFAULT 0 CHECK (control_revision >= 0);
        GRANT UPDATE (control_state, control_revision) ON ar.research_runs TO ar_control;

        CREATE FUNCTION ar.cancel_repository_fixture_jobs(p_workspace uuid, p_project uuid, p_plan uuid)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'invalid fixture cancellation scope' USING ERRCODE = '42501';
            END IF;
            UPDATE ar.jobs j SET status = 'cancelled', lease_owner = NULL, lease_until = NULL,
                fencing_token = fencing_token + 1, last_error_code = NULL, updated_at = clock_timestamp()
            FROM ar.research_runs r
            WHERE (r.workspace_id, r.project_id, r.plan_id) = (p_workspace, p_project, p_plan)
                AND r.control_state = 'cancelled'
                AND (j.workspace_id, j.project_id) = (r.workspace_id, r.project_id)
                AND ((j.id = r.investigation_job_id AND j.job_type = 'repository_fixture_investigation')
                    OR (j.id = r.experiment_job_id AND j.job_type = 'repository_fixture_experiment'))
                AND j.status IN ('queued', 'running', 'reconciling');
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.cancel_repository_fixture_jobs(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.cancel_repository_fixture_jobs(uuid, uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_runs IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_runs NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.research_runs WHERE control_revision > 0) THEN
                RAISE EXCEPTION 'archive research run controls before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.research_runs FORCE ROW LEVEL SECURITY;
        DROP FUNCTION ar.cancel_repository_fixture_jobs(uuid, uuid, uuid);
        ALTER TABLE ar.research_runs DROP COLUMN control_state, DROP COLUMN control_revision
    """)
