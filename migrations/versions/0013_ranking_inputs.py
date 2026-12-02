"""Expose validation queries for scoped durable campaign ranking."""

from alembic import op

revision = "0013_ranking_inputs"
down_revision = "0012_report_projection"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION ar.campaign_validation_queries(w uuid, p uuid, c uuid)
        RETURNS TABLE(corpus_id uuid, question_count integer, bucket text, object_key text,
                      object_version text, sha256 text, size_bytes bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT d.corpus_version_id, s.query_count, obj.bucket, obj.object_key,
                   obj.object_version, obj.sha256::text, obj.size_bytes
            FROM ar.campaigns campaign
            JOIN ar.evaluation_protocols protocol ON (protocol.workspace_id, protocol.project_id, protocol.id)
                = (campaign.workspace_id, campaign.project_id, campaign.protocol_id)
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id)
                = (protocol.workspace_id, protocol.project_id, protocol.dataset_version_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id)
                = (d.workspace_id, d.project_id, d.id)
            JOIN vault.split_objects obj ON (obj.workspace_id, obj.project_id, obj.split_id)
                = (s.workspace_id, s.project_id, s.id)
            WHERE (campaign.workspace_id, campaign.project_id, campaign.id) = (w, p, c)
                AND w = ar.workspace_context() AND campaign.status = 'running'
                AND d.status = 'frozen' AND s.split = 'validation' AND obj.kind = 'queries'
        $$;
        REVOKE ALL ON FUNCTION ar.campaign_validation_queries(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.campaign_validation_queries(uuid, uuid, uuid) TO ar_control;

        CREATE FUNCTION ar.recover_ranking_jobs(w uuid, p uuid)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            WITH expired AS (
                SELECT j.id FROM ar.jobs j WHERE (j.workspace_id, j.project_id) = (w, p)
                  AND w = ar.workspace_context() AND j.job_type = 'campaign_run'
                  AND j.status = 'running' AND j.lease_until <= clock_timestamp()
                ORDER BY j.lease_until, j.id LIMIT 100 FOR UPDATE SKIP LOCKED
            )
            UPDATE ar.jobs j SET
                status = CASE WHEN j.attempt_count < j.max_attempts THEN 'queued' ELSE 'reconciling' END,
                lease_owner = NULL, lease_until = NULL, fencing_token = j.fencing_token + 1,
                last_error_code = 'lease_expired', updated_at = clock_timestamp()
            FROM expired WHERE (j.workspace_id, j.project_id, j.id) = (w, p, expired.id)
        $$;
        REVOKE ALL ON FUNCTION ar.recover_ranking_jobs(uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.recover_ranking_jobs(uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("DROP FUNCTION ar.recover_ranking_jobs(uuid, uuid)")
    op.execute("DROP FUNCTION ar.campaign_validation_queries(uuid, uuid, uuid)")
