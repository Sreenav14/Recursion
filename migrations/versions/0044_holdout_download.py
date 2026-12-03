"""Release exact-version download capabilities only to the fenced ranking job."""

from alembic import op

revision = "0044_holdout_download"
down_revision = "0043_draft_control_receipts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE vault.holdout_query_releases
            ADD COLUMN download_url text CHECK (length(download_url) BETWEEN 1 AND 8192),
            ADD COLUMN download_until timestamptz,
            ADD CHECK ((download_url IS NULL) = (download_until IS NULL));
        GRANT UPDATE (download_url, download_until) ON vault.holdout_query_releases TO ar_evaluator;

        CREATE FUNCTION ar.holdout_download_ready(w uuid, p uuid, c uuid, f uuid)
        RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT w = ar.workspace_context() AND EXISTS (
                SELECT FROM vault.holdout_query_releases release
                WHERE (release.workspace_id, release.project_id, release.campaign_id, release.finalization_id) =
                    (w, p, c, f) AND release.download_until > clock_timestamp() + interval '15 seconds'
            )
        $$;
        REVOKE ALL ON FUNCTION ar.holdout_download_ready(uuid, uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.holdout_download_ready(uuid, uuid, uuid, uuid) TO ar_control;

        CREATE FUNCTION ar.active_holdout_download(w uuid, p uuid, c uuid, j uuid, claimed_by text, lease_fence bigint)
        RETURNS TABLE(corpus_id uuid, question_count integer, bucket text, object_key text,
                      object_version text, sha256 text, size_bytes bigint, download_url text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT source.*, release.download_url
            FROM ar.released_holdout_queries(w, p, c) AS source
            JOIN ar.jobs job ON (job.workspace_id, job.project_id, job.campaign_id, job.id) = (w, p, c, j)
            JOIN ar.projects project ON (project.workspace_id, project.id) = (w, p) AND project.status = 'active'
            JOIN ar.finalizations f ON (f.workspace_id, f.project_id, f.campaign_id) = (w, p, c)
            JOIN vault.holdout_query_releases release ON
                (release.workspace_id, release.project_id, release.campaign_id, release.finalization_id) =
                (w, p, c, f.id)
            WHERE w = ar.workspace_context()
                AND job.job_type = 'holdout_rank' AND job.status = 'running'
                AND job.lease_owner = claimed_by AND job.fencing_token = lease_fence
                AND job.lease_until > clock_timestamp()
                AND job.payload->>'finalization_id' = f.id::text
                AND job.payload->>'baseline_experiment_id' = f.baseline_experiment_id::text
                AND job.payload->'candidate_experiment_ids' = jsonb_build_array(f.candidate_experiment_id::text)
                AND release.download_until > clock_timestamp() + interval '15 seconds'
        $$;
        REVOKE ALL ON FUNCTION ar.active_holdout_download(uuid, uuid, uuid, uuid, text, bigint) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.active_holdout_download(uuid, uuid, uuid, uuid, text, bigint) TO ar_control
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.active_holdout_download(uuid, uuid, uuid, uuid, text, bigint);
        DROP FUNCTION ar.holdout_download_ready(uuid, uuid, uuid, uuid);
        ALTER TABLE vault.holdout_query_releases DROP COLUMN download_url, DROP COLUMN download_until
    """)
