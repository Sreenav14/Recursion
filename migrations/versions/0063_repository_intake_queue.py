"""Recover expired repository intake jobs without touching other job types."""

from alembic import op

revision = "0063_repository_intake_queue"
down_revision = "0062_adaptive_experiments"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION ar.requeue_repository_intake(w uuid, p uuid)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            WITH expired AS (
                SELECT j.id FROM ar.jobs j
                WHERE w = ar.workspace_context() AND (j.workspace_id, j.project_id) = (w, p)
                    AND j.job_type = 'repository_intake'
                    AND (j.status = 'reconciling' OR (j.status = 'running' AND j.lease_until <= clock_timestamp()))
                ORDER BY j.updated_at, j.id LIMIT 20 FOR UPDATE SKIP LOCKED
            ), recovered AS (
                UPDATE ar.jobs j SET status = CASE WHEN j.attempt_count < j.max_attempts THEN 'queued' ELSE 'failed' END,
                    lease_owner = NULL, lease_until = NULL, fencing_token = j.fencing_token + 1,
                    last_error_code = coalesce(j.last_error_code, 'lease_expired'), updated_at = clock_timestamp()
                FROM expired WHERE (j.workspace_id, j.project_id, j.id) = (w, p, expired.id)
                RETURNING j.status, j.payload
            )
            UPDATE ar.staged_assets s SET state = 'staging', expires_at = clock_timestamp()
            FROM recovered r
            WHERE r.status = 'failed' AND (s.workspace_id, s.project_id, s.bucket) = (w, p, 'ar-artifacts')
                AND s.state = 'registered'
                AND s.object_key = concat(w, '/', p, '/repository/', r.payload->>'archive_sha256')
                AND s.object_version = r.payload->>'version'
                AND NOT EXISTS (SELECT 1 FROM ar.repository_snapshots a
                    WHERE (a.workspace_id, a.project_id, a.archive_sha256) = (w, p, r.payload->>'archive_sha256'))
        $$;
        REVOKE ALL ON FUNCTION ar.requeue_repository_intake(uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.requeue_repository_intake(uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.jobs IN SHARE ROW EXCLUSIVE MODE;
        ALTER TABLE ar.jobs NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.jobs WHERE job_type = 'repository_intake'
                       AND status IN ('queued', 'running', 'reconciling')) THEN
                RAISE EXCEPTION 'settle repository intake jobs before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.jobs FORCE ROW LEVEL SECURITY;
        DROP FUNCTION ar.requeue_repository_intake(uuid, uuid)
    """)
