"""Fence stale restricted jobs for deterministic cleanup, never execution retry."""

from alembic import op

revision = "0079_restricted_cleanup"
down_revision = "0078_restricted_final_feedback"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.restricted_cleanup_leases (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            execution_job_id uuid NOT NULL,
            fence bigint NOT NULL CHECK (fence>0),
            owner text CHECK (length(btrim(owner)) BETWEEN 1 AND 128),
            ready_at timestamptz NOT NULL,
            destroyed_at timestamptz,
            PRIMARY KEY (workspace_id,project_id,execution_job_id),
            FOREIGN KEY (workspace_id,project_id,execution_job_id)
                REFERENCES ar.restricted_execution_phases (workspace_id,project_id,execution_job_id),
            CHECK (destroyed_at IS NULL OR owner IS NULL)
        );
        ALTER TABLE ar.restricted_cleanup_leases ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_cleanup_leases FORCE ROW LEVEL SECURITY;
        CREATE POLICY restricted_cleanup_definer ON ar.restricted_cleanup_leases TO CURRENT_USER
            USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
        REVOKE ALL ON ar.restricted_cleanup_leases FROM PUBLIC;

        CREATE FUNCTION ar.claim_restricted_cleanup(w uuid,p uuid,claimant text,seconds integer)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE selected record;
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context()
               OR claimant IS NULL OR length(btrim(claimant)) NOT BETWEEN 1 AND 128
               OR seconds IS NULL OR seconds NOT BETWEEN 5 AND 600
               OR NOT pg_has_role(session_user,'ar_execution','MEMBER') THEN RETURN NULL; END IF;
            SELECT j.id,phase.plan_id,phase.comparison_id,b.execution_profile,j.fencing_token+1 AS fence
            INTO selected FROM ar.restricted_execution_phases phase
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(phase.workspace_id,phase.project_id,phase.execution_job_id)
            JOIN ar.restricted_execution_bindings b
                ON (b.workspace_id,b.project_id,b.plan_id,b.id)=(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
            LEFT JOIN ar.restricted_cleanup_leases lease
                ON (lease.workspace_id,lease.project_id,lease.execution_job_id)=(j.workspace_id,j.project_id,j.id)
            WHERE (j.workspace_id,j.project_id)=(w,p) AND j.job_type='restricted_candidate_execute'
                AND j.attempt_count=1 AND j.max_attempts=1
                AND ((j.status='running' AND j.lease_until<=clock_timestamp())
                     OR (j.status='reconciling' AND lease.destroyed_at IS NULL
                         AND (lease.ready_at IS NULL OR lease.ready_at<=clock_timestamp())))
            ORDER BY j.updated_at,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
            IF NOT FOUND THEN RETURN NULL; END IF;
            UPDATE ar.jobs SET status='reconciling',lease_owner=NULL,lease_until=NULL,fencing_token=selected.fence,
                last_error_code='worker_interrupted',updated_at=clock_timestamp()
            WHERE (workspace_id,project_id,id)=(w,p,selected.id);
            INSERT INTO ar.restricted_cleanup_leases (workspace_id,project_id,execution_job_id,fence,owner,ready_at)
            VALUES (w,p,selected.id,selected.fence,claimant,clock_timestamp()+make_interval(secs=>seconds))
            ON CONFLICT (workspace_id,project_id,execution_job_id) DO UPDATE
                SET fence=EXCLUDED.fence,owner=EXCLUDED.owner,ready_at=EXCLUDED.ready_at;
            RETURN to_jsonb(selected);
        END;
        $$;

        CREATE FUNCTION ar.restricted_native_busy(w uuid,p uuid)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT coalesce(w=ar.workspace_context() AND pg_has_role(session_user,'ar_execution','MEMBER')
                AND NOT EXISTS (
                    SELECT FROM ar.restricted_execution_phases phase
                    JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)
                        =(phase.workspace_id,phase.project_id,phase.execution_job_id)
                    WHERE (j.workspace_id,j.project_id)=(w,p) AND j.job_type='restricted_candidate_execute'
                        AND j.status IN ('running','reconciling')
                ), false) IS NOT TRUE
        $$;

        CREATE FUNCTION ar.is_restricted_cleanup_active(w uuid,p uuid,job uuid,claimant text,recovery_fence bigint)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT w=ar.workspace_context() AND pg_has_role(session_user,'ar_execution','MEMBER') AND EXISTS (
                SELECT FROM ar.restricted_cleanup_leases lease
                JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(lease.workspace_id,lease.project_id,lease.execution_job_id)
                WHERE (lease.workspace_id,lease.project_id,lease.execution_job_id)=(w,p,job)
                    AND lease.owner=claimant AND lease.fence=recovery_fence AND lease.ready_at>clock_timestamp()
                    AND lease.destroyed_at IS NULL AND j.status='reconciling' AND j.fencing_token=recovery_fence
                    AND j.job_type='restricted_candidate_execute'
            )
        $$;
        CREATE FUNCTION ar.finish_restricted_cleanup(w uuid,p uuid,job uuid,claimant text,recovery_fence bigint,destroyed boolean)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context() OR destroyed IS NULL
                OR NOT pg_has_role(session_user,'ar_execution','MEMBER') THEN RETURN false; END IF;
            PERFORM 1 FROM ar.jobs j WHERE (j.workspace_id,j.project_id,j.id)=(w,p,job)
                AND j.status='reconciling' AND j.job_type='restricted_candidate_execute' AND j.fencing_token=recovery_fence
                FOR UPDATE;
            IF NOT FOUND OR NOT ar.is_restricted_cleanup_active(w,p,job,claimant,recovery_fence) THEN RETURN false; END IF;
            UPDATE ar.restricted_cleanup_leases SET owner=NULL,
                ready_at=clock_timestamp()+interval '15 seconds',
                destroyed_at=CASE WHEN destroyed THEN clock_timestamp() ELSE NULL END
                WHERE (workspace_id,project_id,execution_job_id)=(w,p,job);
            UPDATE ar.jobs SET status=CASE WHEN destroyed THEN 'failed' ELSE 'reconciling' END,
                fencing_token=fencing_token+1,
                last_error_code=CASE WHEN destroyed THEN 'worker_interrupted' ELSE 'cleanup_unverified' END,
                updated_at=clock_timestamp()
                WHERE (workspace_id,project_id,id)=(w,p,job);
            RETURN true;
        END;
        $$;

        CREATE FUNCTION ar.fail_expired_restricted_evaluations(w uuid,p uuid,batch_size integer)
        RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE changed integer;
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context()
               OR batch_size IS NULL OR batch_size NOT BETWEEN 1 AND 50
               OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER') THEN RETURN 0; END IF;
            WITH stale AS (
                SELECT j.id,j.status FROM ar.restricted_execution_receipts pair
                JOIN ar.restricted_execution_phases phase USING (workspace_id,project_id,execution_job_id)
                JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(pair.workspace_id,pair.project_id,pair.evaluation_job_id)
                WHERE (j.workspace_id,j.project_id)=(w,p) AND j.job_type='restricted_candidate_evaluate'
                    AND j.max_attempts=1 AND (
                        (j.status='running' AND j.lease_until<=clock_timestamp())
                        OR j.status='reconciling'
                        OR (j.status='queued' AND phase.deadline<=clock_timestamp())
                    )
                ORDER BY j.updated_at,j.id LIMIT batch_size FOR UPDATE OF j SKIP LOCKED
            )
            UPDATE ar.jobs j SET status='failed',lease_owner=NULL,lease_until=NULL,fencing_token=fencing_token+1,
                last_error_code=CASE WHEN stale.status='queued' THEN 'deadline_exceeded' ELSE 'worker_interrupted' END,
                updated_at=clock_timestamp()
            FROM stale WHERE (j.workspace_id,j.project_id,j.id)=(w,p,stale.id);
            GET DIAGNOSTICS changed = ROW_COUNT;
            RETURN changed;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.claim_restricted_cleanup(uuid,uuid,text,integer),
            ar.restricted_native_busy(uuid,uuid),
            ar.is_restricted_cleanup_active(uuid,uuid,uuid,text,bigint),
            ar.finish_restricted_cleanup(uuid,uuid,uuid,text,bigint,boolean),
            ar.fail_expired_restricted_evaluations(uuid,uuid,integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.claim_restricted_cleanup(uuid,uuid,text,integer),
            ar.restricted_native_busy(uuid,uuid),
            ar.is_restricted_cleanup_active(uuid,uuid,uuid,text,bigint),
            ar.finish_restricted_cleanup(uuid,uuid,uuid,text,bigint,boolean) TO ar_execution;
        GRANT EXECUTE ON FUNCTION ar.fail_expired_restricted_evaluations(uuid,uuid,integer) TO ar_evaluator;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.restricted_cleanup_leases IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.restricted_cleanup_leases NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.restricted_cleanup_leases) THEN
                RAISE EXCEPTION 'retain restricted cleanup history before downgrading';
            END IF;
        END $$;
        DROP FUNCTION ar.fail_expired_restricted_evaluations(uuid,uuid,integer),
            ar.finish_restricted_cleanup(uuid,uuid,uuid,text,bigint,boolean),
            ar.is_restricted_cleanup_active(uuid,uuid,uuid,text,bigint),
            ar.claim_restricted_cleanup(uuid,uuid,text,integer), ar.restricted_native_busy(uuid,uuid);
        DROP TABLE ar.restricted_cleanup_leases;
    """)
