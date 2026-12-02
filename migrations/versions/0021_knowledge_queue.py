"""Recover knowledge leases without claiming or mutating other jobs."""

from alembic import op

revision = "0021_knowledge_queue"
down_revision = "0020_campaign_controls"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE INDEX knowledge_job_build ON ar.jobs
            (workspace_id, project_id, (payload->>'build_sha256'), created_at DESC, id DESC)
            WHERE job_type = 'knowledge_index';

        CREATE FUNCTION ar.reconcile_knowledge_jobs(p_workspace uuid, p_project uuid)
        RETURNS SETOF ar.jobs
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'job workspace context is missing or mismatched' USING ERRCODE = '42501';
            END IF;
            RETURN QUERY
                WITH expired AS (
                    SELECT j.id FROM ar.jobs j
                    WHERE (j.workspace_id, j.project_id) = (p_workspace, p_project)
                        AND j.job_type = 'knowledge_index' AND j.status = 'running'
                        AND j.lease_until <= clock_timestamp()
                    ORDER BY j.lease_until, j.id LIMIT 20 FOR UPDATE SKIP LOCKED
                )
                UPDATE ar.jobs j SET status = 'reconciling', lease_owner = NULL, lease_until = NULL,
                    last_error_code = 'lease_expired', fencing_token = j.fencing_token + 1,
                    updated_at = clock_timestamp()
                FROM expired WHERE (j.workspace_id, j.project_id, j.id) = (p_workspace, p_project, expired.id)
                RETURNING j.*;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.reconcile_knowledge_jobs(uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.reconcile_knowledge_jobs(uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.reconcile_knowledge_jobs(uuid, uuid);
        DROP INDEX ar.knowledge_job_build
    """)
