"""Add the scoped PostgreSQL job queue and fenced control operations."""

from alembic import op

revision = "0004_job_leases"
down_revision = "0003_evaluation_records"
branch_labels = None
depends_on = None

_ROUTINES = (
    "ar.enqueue_job(uuid, uuid, uuid, uuid, text, text, jsonb, integer, timestamptz, integer)",
    "ar.claim_job(uuid, uuid, text[], text, integer)",
    "ar.heartbeat_job(uuid, uuid, uuid, text, bigint, integer)",
    "ar.finish_job(uuid, uuid, uuid, text, bigint, text, text)",
    "ar.reconcile_expired_jobs(uuid, uuid, integer)",
    "ar.resolve_job(uuid, uuid, uuid, bigint, text, timestamptz)",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE ar.jobs (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            campaign_id uuid,
            attempt_id uuid,
            job_type text NOT NULL CHECK (job_type ~ '^[a-z][a-z0-9_]{0,63}$'),
            operation_key text NOT NULL CHECK (length(btrim(operation_key)) BETWEEN 1 AND 255),
            payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
            status text NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'reconciling')),
            priority integer NOT NULL DEFAULT 0,
            run_after timestamptz NOT NULL,
            lease_owner text,
            lease_until timestamptz,
            fencing_token bigint NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
            attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            max_attempts integer NOT NULL CHECK (max_attempts > 0),
            last_error_code text CHECK (last_error_code ~ '^[a-z][a-z0-9_]{0,63}$'),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, operation_key),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id)
                REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id),
            CHECK (campaign_id IS NOT NULL OR attempt_id IS NULL),
            CHECK (attempt_count <= max_attempts),
            CHECK ((status = 'running' AND lease_owner IS NOT NULL AND lease_until IS NOT NULL)
                OR (status <> 'running' AND lease_owner IS NULL AND lease_until IS NULL))
        );
        CREATE INDEX ready_jobs ON ar.jobs (workspace_id, project_id, priority DESC, run_after, id)
            WHERE status = 'queued';
        CREATE INDEX expired_job_leases ON ar.jobs (workspace_id, project_id, lease_until, id)
            WHERE status = 'running';
        ALTER TABLE ar.jobs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.jobs FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON ar.jobs USING (workspace_id = ar.workspace_context())
            WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT ON ar.jobs TO ar_control
    """)
    op.execute("""
        CREATE FUNCTION ar.enqueue_job(
            p_workspace uuid, p_project uuid, p_campaign uuid, p_attempt uuid, p_job_type text,
            p_operation_key text, p_payload jsonb, p_priority integer, p_run_after timestamptz, p_max_attempts integer
        ) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE existing ar.jobs;
        BEGIN
            IF p_workspace IS NULL OR p_workspace IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'job workspace context is missing or mismatched' USING ERRCODE = '42501';
            END IF;
            INSERT INTO ar.jobs (
                workspace_id, project_id, campaign_id, attempt_id, job_type, operation_key,
                payload, priority, run_after, max_attempts, status
            ) VALUES (
                p_workspace, p_project, p_campaign, p_attempt, p_job_type, p_operation_key,
                p_payload, p_priority, p_run_after, p_max_attempts, 'queued'
            ) ON CONFLICT (workspace_id, project_id, operation_key) DO NOTHING
            RETURNING * INTO existing;
            IF FOUND THEN
                RETURN existing.id;
            END IF;

            SELECT * INTO STRICT existing FROM ar.jobs
            WHERE workspace_id = p_workspace AND project_id = p_project AND operation_key = p_operation_key;
            IF ROW(existing.campaign_id, existing.attempt_id, existing.job_type, existing.payload,
                   existing.priority, existing.max_attempts)
               IS DISTINCT FROM ROW(p_campaign, p_attempt, p_job_type, p_payload, p_priority, p_max_attempts) THEN
                RAISE EXCEPTION 'operation key already belongs to a different job specification' USING ERRCODE = '23505';
            END IF;
            -- run_after is a scheduling value and can move during reconciliation.
            RETURN existing.id;
        END;
        $$;

        CREATE FUNCTION ar.claim_job(
            p_workspace uuid, p_project uuid, p_allowed_types text[], p_owner text, p_lease_seconds integer
        ) RETURNS SETOF ar.jobs
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE cutoff timestamptz := clock_timestamp();
        BEGIN
            IF p_owner IS NULL OR length(btrim(p_owner)) NOT BETWEEN 1 AND 128
                OR p_lease_seconds IS NULL OR p_lease_seconds NOT BETWEEN 1 AND 900
                OR COALESCE(cardinality(p_allowed_types), 0) NOT BETWEEN 1 AND 64 THEN
                RAISE EXCEPTION 'invalid job claim parameters' USING ERRCODE = '22023';
            END IF;
            RETURN QUERY
            WITH ready AS (
                SELECT job.id FROM ar.jobs AS job
                WHERE job.workspace_id = p_workspace AND job.project_id = p_project
                    AND job.job_type = ANY (p_allowed_types) AND job.status = 'queued'
                    AND job.run_after <= cutoff AND job.attempt_count < job.max_attempts
                ORDER BY job.priority DESC, job.run_after, job.id
                LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE ar.jobs AS job SET status = 'running', lease_owner = p_owner,
                lease_until = clock_timestamp() + make_interval(secs => p_lease_seconds),
                fencing_token = job.fencing_token + 1, attempt_count = job.attempt_count + 1,
                last_error_code = NULL, updated_at = clock_timestamp()
            FROM ready WHERE job.workspace_id = p_workspace AND job.project_id = p_project AND job.id = ready.id
            RETURNING job.*;
        END;
        $$;

        CREATE FUNCTION ar.heartbeat_job(
            p_workspace uuid, p_project uuid, p_job uuid, p_owner text, p_fence bigint, p_lease_seconds integer
        ) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE expiry timestamptz;
        BEGIN
            IF p_lease_seconds IS NULL OR p_lease_seconds NOT BETWEEN 1 AND 900 THEN
                RAISE EXCEPTION 'invalid lease duration' USING ERRCODE = '22023';
            END IF;
            SELECT lease_until INTO expiry FROM ar.jobs
            WHERE workspace_id = p_workspace AND project_id = p_project AND id = p_job
                AND status = 'running' AND lease_owner = p_owner AND fencing_token = p_fence
            FOR UPDATE;
            IF NOT FOUND OR expiry <= clock_timestamp() THEN
                RETURN false;
            END IF;
            UPDATE ar.jobs SET lease_until = GREATEST(expiry, clock_timestamp() + make_interval(secs => p_lease_seconds)),
                updated_at = clock_timestamp()
            WHERE workspace_id = p_workspace AND project_id = p_project AND id = p_job;
            RETURN FOUND;
        END;
        $$;

        CREATE FUNCTION ar.finish_job(
            p_workspace uuid, p_project uuid, p_job uuid, p_owner text, p_fence bigint,
            p_outcome text, p_error_code text
        ) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE expiry timestamptz;
        BEGIN
            IF p_outcome IS NULL OR p_outcome NOT IN ('succeeded', 'failed', 'cancelled', 'reconciling')
                OR (p_outcome = 'failed' AND p_error_code IS NULL)
                OR (p_outcome = 'succeeded' AND p_error_code IS NOT NULL) THEN
                RAISE EXCEPTION 'invalid job completion parameters' USING ERRCODE = '22023';
            END IF;
            SELECT lease_until INTO expiry FROM ar.jobs
            WHERE workspace_id = p_workspace AND project_id = p_project AND id = p_job
                AND status = 'running' AND lease_owner = p_owner AND fencing_token = p_fence
            FOR UPDATE;
            IF NOT FOUND OR expiry <= clock_timestamp() THEN
                RETURN false;
            END IF;
            UPDATE ar.jobs SET status = p_outcome, lease_owner = NULL, lease_until = NULL,
                last_error_code = p_error_code, fencing_token = fencing_token + 1, updated_at = clock_timestamp()
            WHERE workspace_id = p_workspace AND project_id = p_project AND id = p_job;
            RETURN FOUND;
        END;
        $$
    """)
    op.execute("""
        CREATE FUNCTION ar.reconcile_expired_jobs(p_workspace uuid, p_project uuid, p_limit integer)
        RETURNS SETOF ar.jobs
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE cutoff timestamptz := clock_timestamp();
        BEGIN
            IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100 THEN
                RAISE EXCEPTION 'invalid reconciliation batch size' USING ERRCODE = '22023';
            END IF;
            RETURN QUERY
            WITH expired AS (
                SELECT job.id FROM ar.jobs AS job
                WHERE job.workspace_id = p_workspace AND job.project_id = p_project
                    AND job.status = 'running' AND job.lease_until <= cutoff
                ORDER BY job.lease_until, job.id
                LIMIT p_limit FOR UPDATE SKIP LOCKED
            )
            UPDATE ar.jobs AS job SET status = 'reconciling', lease_owner = NULL, lease_until = NULL,
                fencing_token = job.fencing_token + 1, last_error_code = 'lease_expired', updated_at = clock_timestamp()
            FROM expired WHERE job.workspace_id = p_workspace AND job.project_id = p_project AND job.id = expired.id
            RETURNING job.*;
        END;
        $$;

        CREATE FUNCTION ar.resolve_job(
            p_workspace uuid, p_project uuid, p_job uuid, p_fence bigint, p_outcome text, p_retry_at timestamptz
        ) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF p_outcome IS NULL OR p_outcome NOT IN ('succeeded', 'failed', 'cancelled', 'queued')
                OR (p_outcome = 'queued') <> (p_retry_at IS NOT NULL) THEN
                RAISE EXCEPTION 'invalid reconciliation decision' USING ERRCODE = '22023';
            END IF;
            UPDATE ar.jobs SET status = p_outcome, run_after = COALESCE(p_retry_at, run_after),
                fencing_token = fencing_token + 1, updated_at = clock_timestamp(),
                last_error_code = CASE WHEN p_outcome = 'succeeded' THEN NULL ELSE last_error_code END
            WHERE workspace_id = p_workspace AND project_id = p_project AND id = p_job
                AND status = 'reconciling' AND fencing_token = p_fence
                AND (p_outcome <> 'queued' OR attempt_count < max_attempts);
            RETURN FOUND;
        END;
        $$
    """)
    routines = ", ".join(_ROUTINES)
    op.execute(f"REVOKE ALL ON FUNCTION {routines} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {routines} TO ar_control")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {', '.join(_ROUTINES)}")
    op.execute("DROP TABLE ar.jobs")
