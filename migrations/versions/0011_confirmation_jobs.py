"""Grant the evaluator fenced access to confirmation jobs only."""

from alembic import op

revision = "0011_confirmation_jobs"
down_revision = "0010_holdout_input"
branch_labels = None
depends_on = None

ROUTINES = ("ar.claim_confirmation_job(uuid, uuid, text)",
            "ar.renew_confirmation_job(uuid, uuid, uuid, text, bigint)",
            "ar.finish_confirmation_job(uuid, uuid, uuid, text, bigint, boolean)")


def upgrade() -> None:
    op.execute("""
        ALTER TABLE ar.jobs ADD CONSTRAINT confirmation_requires_campaign
            CHECK (job_type <> 'private_confirmation' OR campaign_id IS NOT NULL);

        CREATE FUNCTION ar.claim_confirmation_job(w uuid, p uuid, owner text)
        RETURNS TABLE(job_id uuid, campaign_id uuid, fencing_token bigint)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF w IS NULL OR w IS DISTINCT FROM ar.workspace_context() OR p IS NULL THEN
                RAISE EXCEPTION 'missing or mismatched confirmation scope' USING ERRCODE = '42501';
            END IF;
            WITH expired AS (
                SELECT j.id FROM ar.jobs j
                WHERE (j.workspace_id, j.project_id) = (w, p)
                  AND j.job_type = 'private_confirmation' AND j.status = 'running'
                  AND j.lease_until <= clock_timestamp()
                ORDER BY j.lease_until, j.id LIMIT 100 FOR UPDATE SKIP LOCKED
            )
            UPDATE ar.jobs j SET status = CASE WHEN j.attempt_count < j.max_attempts THEN 'queued' ELSE 'failed' END,
                lease_owner = NULL, lease_until = NULL, fencing_token = j.fencing_token + 1,
                last_error_code = 'lease_expired', updated_at = clock_timestamp()
            FROM expired WHERE (j.workspace_id, j.project_id, j.id) = (w, p, expired.id);

            RETURN QUERY
                SELECT j.id, j.campaign_id, j.fencing_token
                FROM ar.claim_job(w, p, ARRAY['private_confirmation'], owner, 900) AS j;
        END;
        $$;

        CREATE FUNCTION ar.renew_confirmation_job(w uuid, p uuid, job uuid, owner text, fence bigint)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT CASE WHEN w = ar.workspace_context() AND EXISTS (
                SELECT FROM ar.jobs j WHERE (j.workspace_id, j.project_id, j.id) = (w, p, job)
                    AND j.job_type = 'private_confirmation'
            ) THEN ar.heartbeat_job(w, p, job, owner, fence, 900) ELSE false END
        $$;

        CREATE FUNCTION ar.finish_confirmation_job(w uuid, p uuid, job uuid, owner text, fence bigint, ok boolean)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT CASE WHEN w = ar.workspace_context() AND EXISTS (
                SELECT FROM ar.jobs j WHERE (j.workspace_id, j.project_id, j.id) = (w, p, job)
                    AND j.job_type = 'private_confirmation'
            ) THEN ar.finish_job(w, p, job, owner, fence,
                CASE WHEN ok THEN 'succeeded' ELSE 'failed' END,
                CASE WHEN ok THEN NULL ELSE 'confirmation_failed' END) ELSE false END
        $$
    """)
    routines = ", ".join(ROUTINES)
    op.execute(f"REVOKE ALL ON FUNCTION {routines} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {routines} TO ar_evaluator")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {', '.join(ROUTINES)}")
    op.execute("ALTER TABLE ar.jobs DROP CONSTRAINT confirmation_requires_campaign")
