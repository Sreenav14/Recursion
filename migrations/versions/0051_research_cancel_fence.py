"""Support cancellation receipts and fence specialist publication on draft controls."""

from alembic import op

revision = "0051_research_cancel_fence"
down_revision = "0050_staged_assets"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.draft_research DROP CONSTRAINT draft_research_status_check,
            ADD CONSTRAINT draft_research_status_check CHECK (status IN ('running', 'paused', 'completed', 'failed', 'cancelled'));
        ALTER TABLE ar.campaign_control_requests DROP CONSTRAINT campaign_control_requests_command_check,
            ADD CONSTRAINT campaign_control_requests_command_check CHECK (command IN (
                'start', 'pause', 'resume', 'cancel', 'budget_decision', 'research_pause', 'research_resume', 'research_cancel'));
        CREATE FUNCTION ar.guard_draft_task_commit(w uuid, p uuid, c uuid, expected bigint)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF w IS DISTINCT FROM ar.workspace_context() OR w IS NULL THEN
                RETURN false;
            END IF;
            PERFORM 1 FROM ar.draft_research r JOIN ar.campaigns campaign
                ON (campaign.workspace_id, campaign.project_id, campaign.id) = (r.workspace_id, r.project_id, r.campaign_id)
            WHERE (r.workspace_id, r.project_id, r.campaign_id) = (w, p, c)
                AND campaign.status = 'draft' AND r.status = 'running' AND r.control_version = expected
            FOR UPDATE OF campaign, r;
            RETURN FOUND;
        END $$;
        CREATE FUNCTION ar.cancel_draft_tasks(w uuid, p uuid, c uuid, expected bigint)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            UPDATE ar.tasks t SET status = 'cancelled', updated_at = clock_timestamp()
            WHERE (t.workspace_id, t.project_id, t.campaign_id) = (w, p, c) AND w = ar.workspace_context()
                AND t.task_type = 'specialist' AND t.status IN ('pending', 'running')
                AND EXISTS (SELECT FROM ar.draft_research r
                    WHERE (r.workspace_id, r.project_id, r.campaign_id) = (w, p, c)
                        AND r.status = 'cancelled' AND r.control_version = expected)
        $$;
        REVOKE ALL ON FUNCTION ar.guard_draft_task_commit(uuid, uuid, uuid, bigint),
            ar.cancel_draft_tasks(uuid, uuid, uuid, bigint) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.guard_draft_task_commit(uuid, uuid, uuid, bigint) TO ar_research;
        GRANT EXECUTE ON FUNCTION ar.cancel_draft_tasks(uuid, uuid, uuid, bigint) TO ar_control
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.cancel_draft_tasks(uuid, uuid, uuid, bigint);
        DROP FUNCTION ar.guard_draft_task_commit(uuid, uuid, uuid, bigint);
        ALTER TABLE ar.campaign_control_requests DROP CONSTRAINT campaign_control_requests_command_check,
            ADD CONSTRAINT campaign_control_requests_command_check CHECK (command IN (
                'start', 'pause', 'resume', 'cancel', 'budget_decision', 'research_pause', 'research_resume'));
        ALTER TABLE ar.draft_research DROP CONSTRAINT draft_research_status_check,
            ADD CONSTRAINT draft_research_status_check CHECK (status IN ('running', 'paused', 'completed', 'failed'))
    """)
