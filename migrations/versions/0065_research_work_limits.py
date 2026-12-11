"""Fence queued and leased registered research on a pinned deadline."""

from alembic import op

revision = "0065_research_work_limits"
down_revision = "0064_research_lane_history"
branch_labels = None
depends_on = None


def _draft_guards(with_deadline):
    deadline = "AND (r.work_deadline IS NULL OR r.work_deadline > clock_timestamp())" if with_deadline else ""
    terminal = "OR (r.status = 'completed' AND r.stop_reason = 'wall_time_limit')" if with_deadline else ""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION ar.guard_draft_task_commit(w uuid, p uuid, c uuid, expected bigint)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF w IS DISTINCT FROM ar.workspace_context() OR w IS NULL THEN RETURN false; END IF;
            PERFORM 1 FROM ar.draft_research r JOIN ar.campaigns campaign
                ON (campaign.workspace_id, campaign.project_id, campaign.id) = (r.workspace_id, r.project_id, r.campaign_id)
            WHERE (r.workspace_id, r.project_id, r.campaign_id) = (w, p, c)
                AND campaign.status = 'draft' AND r.status = 'running' AND r.control_version = expected
                {deadline}
            FOR UPDATE OF campaign, r;
            RETURN FOUND;
        END;
        $$;
        CREATE OR REPLACE FUNCTION ar.cancel_draft_tasks(w uuid, p uuid, c uuid, expected bigint)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            UPDATE ar.tasks t SET status = 'cancelled', updated_at = clock_timestamp()
            WHERE (t.workspace_id, t.project_id, t.campaign_id) = (w, p, c) AND w = ar.workspace_context()
                AND t.task_type = 'specialist' AND t.status IN ('pending', 'running')
                AND EXISTS (SELECT FROM ar.draft_research r
                    WHERE (r.workspace_id, r.project_id, r.campaign_id) = (w, p, c)
                        AND (r.status = 'cancelled' {terminal}) AND r.control_version = expected)
        $$;
    """)


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_runs
            ADD COLUMN work_deadline timestamptz,
            ADD COLUMN stage_limit smallint CHECK (stage_limit BETWEEN 2 AND 4),
            ADD COLUMN admission_stop text CHECK (admission_stop IN ('stage_limit', 'wall_time_limit')),
            ADD CHECK ((work_deadline IS NULL) = (stage_limit IS NULL));
        GRANT INSERT (stage_limit, work_deadline) ON ar.research_runs TO ar_control;
        GRANT UPDATE (admission_stop) ON ar.research_runs TO ar_control;
        ALTER TABLE ar.draft_research ADD COLUMN work_deadline timestamptz;

        CREATE FUNCTION ar.expire_research_work(w uuid, p uuid, kind text)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF w IS NULL OR w IS DISTINCT FROM ar.workspace_context() OR kind IS NULL OR NOT (
                (kind IN ('repository_fixture_investigation', 'repository_fixture_experiment')
                    AND pg_has_role(session_user, 'ar_control', 'MEMBER'))
                OR (kind = 'repository_fixture_confirmation' AND pg_has_role(session_user, 'ar_evaluator', 'MEMBER'))
            ) THEN
                RAISE EXCEPTION 'invalid research work scope' USING ERRCODE = '42501';
            END IF;
            PERFORM 1 FROM ar.projects WHERE (workspace_id, id) = (w, p) FOR SHARE;
            WITH expired AS (
                SELECT j.id
                FROM ar.research_runs r JOIN ar.jobs j ON (j.workspace_id, j.project_id) = (r.workspace_id, r.project_id)
                    AND j.id IN (r.investigation_job_id, r.experiment_job_id, r.adaptive_job_id,
                                 r.specialist_job_id, r.confirmation_job_id)
                WHERE (r.workspace_id, r.project_id) = (w, p) AND r.work_deadline <= clock_timestamp()
                    AND j.job_type = kind AND j.status IN ('queued', 'running', 'reconciling')
                ORDER BY j.id LIMIT 20 FOR UPDATE OF j SKIP LOCKED
            )
            UPDATE ar.jobs j SET status = 'failed', lease_owner = NULL, lease_until = NULL,
                fencing_token = j.fencing_token + 1, last_error_code = 'wall_time_limit', updated_at = clock_timestamp()
            FROM expired WHERE (j.workspace_id, j.project_id, j.id) = (w, p, expired.id);
        END;
        $$;

        CREATE FUNCTION ar.enforce_research_deadline() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF NEW.status IN ('running', 'succeeded') AND NEW.job_type IN
                ('repository_fixture_investigation', 'repository_fixture_experiment', 'repository_fixture_confirmation')
                AND EXISTS (SELECT FROM ar.research_runs r
                    WHERE (r.workspace_id, r.project_id) = (NEW.workspace_id, NEW.project_id)
                        AND NEW.id IN (r.investigation_job_id, r.experiment_job_id, r.adaptive_job_id,
                                       r.specialist_job_id, r.confirmation_job_id)
                        AND r.work_deadline <= clock_timestamp())
            THEN
                RAISE EXCEPTION 'research deadline expired' USING ERRCODE = '57014';
            END IF;
            RETURN NEW;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.expire_research_work(uuid, uuid, text), ar.enforce_research_deadline() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.expire_research_work(uuid, uuid, text) TO ar_control, ar_evaluator;
        CREATE TRIGGER research_deadline BEFORE UPDATE OF status ON ar.jobs
            FOR EACH ROW EXECUTE FUNCTION ar.enforce_research_deadline()
    """)
    _draft_guards(True)


def downgrade():
    _draft_guards(False)
    op.execute("""
        LOCK TABLE ar.jobs IN SHARE ROW EXCLUSIVE MODE;
        ALTER TABLE ar.research_runs NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.draft_research NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.research_runs WHERE work_deadline IS NOT NULL)
               OR EXISTS (SELECT FROM ar.draft_research WHERE work_deadline IS NOT NULL) THEN
                RAISE EXCEPTION 'retain pinned research work limits before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.research_runs FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.draft_research FORCE ROW LEVEL SECURITY;
        DROP TRIGGER research_deadline ON ar.jobs;
        DROP FUNCTION ar.enforce_research_deadline(), ar.expire_research_work(uuid, uuid, text);
        ALTER TABLE ar.research_runs DROP COLUMN work_deadline, DROP COLUMN stage_limit, DROP COLUMN admission_stop;
        ALTER TABLE ar.draft_research DROP COLUMN work_deadline
    """)
