"""Persist campaign command receipts and fence stopped work."""

from alembic import op

revision = "0020_campaign_controls"
down_revision = "0019_benchmark_imports"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.campaign_control_requests (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            actor_id uuid NOT NULL REFERENCES ar.users (id),
            command text NOT NULL CHECK (command IN ('start', 'pause', 'resume', 'cancel', 'budget_decision')),
            request_key text NOT NULL CHECK (length(request_key) BETWEEN 1 AND 128),
            request_sha256 ar.sha256 NOT NULL,
            snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot) = 'object'),
            PRIMARY KEY (workspace_id, project_id, campaign_id, actor_id, command, request_key),
            FOREIGN KEY (workspace_id, project_id, campaign_id)
                REFERENCES ar.campaigns (workspace_id, project_id, id)
        );
        ALTER TABLE ar.campaign_control_requests ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.campaign_control_requests FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.campaign_control_requests TO ar_control
            USING (workspace_id = ar.workspace_context())
            WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT, INSERT ON ar.campaign_control_requests TO ar_control;

        CREATE FUNCTION ar.fence_campaign_jobs(p_workspace uuid, p_project uuid, p_campaign uuid)
        RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE campaign_status text;
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'campaign workspace context is missing or mismatched' USING ERRCODE = '42501';
            END IF;
            SELECT status INTO campaign_status FROM ar.campaigns
            WHERE (workspace_id, project_id, id) = (p_workspace, p_project, p_campaign) FOR UPDATE;
            IF campaign_status IS NULL OR campaign_status NOT IN ('pausing', 'cancelling') THEN
                RAISE EXCEPTION 'campaign must be pausing or cancelling' USING ERRCODE = '22023';
            END IF;
            UPDATE ar.jobs SET status = 'cancelled', lease_owner = NULL, lease_until = NULL,
                fencing_token = fencing_token + 1, updated_at = clock_timestamp()
            WHERE (workspace_id, project_id, campaign_id) = (p_workspace, p_project, p_campaign)
                AND status IN ('queued', 'running', 'reconciling')
                AND (job_type = 'campaign_run' OR
                     (campaign_status = 'cancelling' AND job_type IN ('holdout_rank', 'private_confirmation')));
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.fence_campaign_jobs(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.fence_campaign_jobs(uuid, uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.fence_campaign_jobs(uuid, uuid, uuid);
        DROP TABLE ar.campaign_control_requests
    """)
