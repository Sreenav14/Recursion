"""Allow an owner to fence an exact registered Python phase before cleanup."""

from alembic import op

revision = "0113_registered_cancel"
down_revision = "0112_exact_runtime_rls"
branch_labels = None
depends_on = None


SQL = """
ALTER TABLE ar.research_runs ADD COLUMN registered_cancel_comparison_id uuid;
CREATE FUNCTION ar.registered_python_cancel_cleanup_pending(w uuid,p uuid,plan uuid,digest text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT coalesce(w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER') AND EXISTS (
        SELECT FROM ar.research_runs r
        JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
        JOIN ar.restricted_execution_phases ph
            ON (ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)=
               (r.workspace_id,r.project_id,r.plan_id,r.registered_cancel_comparison_id)
        JOIN ar.restricted_execution_bindings b ON (b.workspace_id,b.project_id,b.plan_id,b.id)
            =(ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
        JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(ph.workspace_id,ph.project_id,ph.execution_job_id)
        WHERE (r.workspace_id,r.project_id,r.plan_id)=($1,$2,$3)
          AND (r.plan_sha256,i.plan_sha256,b.plan_sha256)=($4,$4,$4)
          AND r.control_state='cancelled' AND b.execution_profile='research-python-v2'
          AND j.job_type='restricted_candidate_execute' AND j.status='reconciling'
    ),false)
$$;
REVOKE ALL ON FUNCTION ar.registered_python_cancel_cleanup_pending(uuid,uuid,uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.registered_python_cancel_cleanup_pending(uuid,uuid,uuid,text) TO ar_control;

CREATE FUNCTION ar.can_cancel_registered_python_phase(w uuid,p uuid,plan uuid,digest text,
    comparison uuid,expected_revision bigint,actor uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT coalesce(w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER') AND EXISTS (
        SELECT FROM ar.restricted_execution_phases ph
        JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
        JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
        JOIN ar.restricted_execution_bindings b ON (b.workspace_id,b.project_id,b.plan_id,b.id)
            =(ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
        JOIN ar.projects p0 ON (p0.workspace_id,p0.id)=(ph.workspace_id,ph.project_id)
        JOIN ar.workspaces w0 ON w0.id=ph.workspace_id
        JOIN ar.memberships m ON (m.workspace_id,m.user_id,m.role)=(ph.workspace_id,$7,'owner')
        JOIN ar.jobs e ON (e.workspace_id,e.project_id,e.id)=(ph.workspace_id,ph.project_id,ph.execution_job_id)
            AND e.job_type='restricted_candidate_execute'
        LEFT JOIN ar.restricted_execution_receipts a ON (a.workspace_id,a.project_id,a.execution_job_id)
            =(ph.workspace_id,ph.project_id,ph.execution_job_id)
        LEFT JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(ph.workspace_id,ph.project_id,a.evaluation_job_id)
            AND j.job_type='restricted_candidate_evaluate'
        WHERE (ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)=($1,$2,$3,$5)
          AND (r.plan_sha256,i.plan_sha256,b.plan_sha256)=($4,$4,$4)
          AND r.control_revision=$6 AND r.control_state IN ('running','paused') AND r.objective_review
          AND b.execution_profile='research-python-v2' AND p0.status='active' AND w0.status='active'
          AND (a.evaluation_job_id IS NULL OR j.id IS NOT NULL)
          AND (e.status IN ('queued','running','reconciling') OR j.status IN ('queued','running','reconciling'))
          AND NOT EXISTS (SELECT FROM ar.research_intakes s
              WHERE (s.workspace_id,s.project_id,s.supersedes_plan_id)=($1,$2,$3))
          AND NOT EXISTS (SELECT FROM ar.restricted_execution_phases newer
              WHERE (newer.workspace_id,newer.project_id,newer.plan_id)=($1,$2,$3)
                AND newer.iteration>ph.iteration)
    ),false)
$$;
REVOKE ALL ON FUNCTION ar.can_cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.can_cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid) TO ar_control;

CREATE FUNCTION ar.cancel_registered_python_phase(w uuid,p uuid,plan uuid,digest text,
    comparison uuid,expected_revision bigint,actor uuid)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE phase ar.restricted_execution_phases; e ar.jobs; scoring ar.jobs; run ar.research_runs; scoring_id uuid;
BEGIN
    IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_control','MEMBER')
        OR NOT EXISTS (SELECT FROM ar.memberships m WHERE (m.workspace_id,m.user_id,m.role)=(w,actor,'owner'))
    THEN RETURN 'forbidden'; END IF;
    SELECT ph.* INTO phase FROM ar.restricted_execution_phases ph
    JOIN ar.restricted_execution_bindings b ON (b.workspace_id,b.project_id,b.plan_id,b.id) =
        (ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
    WHERE (ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)=(w,p,$3,$5)
      AND b.plan_sha256=$4 AND b.execution_profile='research-python-v2';
    IF phase.execution_job_id IS NULL THEN RETURN 'unavailable'; END IF;

    -- Existing settlement takes a job row lock before reading scope/run fences.
    SELECT j.* INTO e FROM ar.jobs j WHERE (j.workspace_id,j.project_id,j.id)=(w,p,phase.execution_job_id)
        AND j.job_type='restricted_candidate_execute' FOR UPDATE;
    IF e.id IS NULL THEN RETURN 'unavailable'; END IF;
    SELECT a.evaluation_job_id INTO scoring_id FROM ar.restricted_execution_receipts a
    WHERE (a.workspace_id,a.project_id,a.execution_job_id)=(w,p,e.id);
    IF scoring_id IS NOT NULL THEN
        SELECT j.* INTO scoring FROM ar.jobs j WHERE (j.workspace_id,j.project_id,j.id)=(w,p,scoring_id)
            AND j.job_type='restricted_candidate_evaluate' FOR UPDATE;
        IF scoring.id IS NULL THEN RETURN 'unavailable'; END IF;
    END IF;
    IF NOT ar.sandbox_scope_active(w,p) THEN RETURN 'unavailable'; END IF;
    PERFORM 1 FROM ar.memberships m WHERE (m.workspace_id,m.user_id,m.role)=(w,actor,'owner') FOR SHARE;
    IF NOT FOUND THEN RETURN 'forbidden'; END IF;
    SELECT r.* INTO run FROM ar.research_runs r JOIN ar.research_intakes i
        ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
    WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,$3)
      AND r.plan_sha256=$4 AND i.plan_sha256=$4 AND r.objective_review
      AND NOT EXISTS (SELECT FROM ar.research_intakes s
          WHERE (s.workspace_id,s.project_id,s.supersedes_plan_id)=(w,p,$3))
      AND NOT EXISTS (SELECT FROM ar.restricted_execution_phases newer
          WHERE (newer.workspace_id,newer.project_id,newer.plan_id)=(w,p,$3)
            AND newer.iteration>phase.iteration)
    FOR UPDATE OF r;
    IF run.plan_id IS NULL THEN RETURN 'changed'; END IF;
    IF run.control_state='cancelled' AND run.control_revision=expected_revision+1
       AND run.registered_cancel_comparison_id=$5 THEN RETURN 'replayed'; END IF;
    IF run.control_revision IS DISTINCT FROM expected_revision THEN RETURN 'changed'; END IF;
    IF run.control_state NOT IN ('running','paused') OR
        (e.status NOT IN ('queued','running','reconciling')
          AND (scoring.id IS NULL OR scoring.status NOT IN ('queued','running','reconciling')))
    THEN RETURN 'unavailable'; END IF;

    UPDATE ar.research_runs SET control_state='cancelled',control_revision=control_revision+1,
        registered_cancel_comparison_id=$5
    WHERE (workspace_id,project_id,plan_id)=(w,p,$3);
    UPDATE ar.jobs SET
        status=CASE WHEN e.status='running' THEN 'reconciling' ELSE 'cancelled' END,
        last_error_code=CASE WHEN e.status='running' THEN 'owner_cancel_cleanup_pending' ELSE 'owner_cancelled' END,
        lease_owner=NULL,lease_until=NULL,fencing_token=fencing_token+1,updated_at=clock_timestamp()
    WHERE (workspace_id,project_id,id)=(w,p,e.id) AND status IN ('queued','running');
    UPDATE ar.jobs SET status='cancelled',last_error_code='owner_cancelled',lease_owner=NULL,lease_until=NULL,
        fencing_token=fencing_token+1,updated_at=clock_timestamp()
    WHERE (workspace_id,project_id,id)=(w,p,scoring.id) AND status IN ('queued','running','reconciling');
    RETURN 'accepted';
END $$;
REVOKE ALL ON FUNCTION ar.cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid) TO ar_control;

ALTER FUNCTION ar.finish_restricted_cleanup(uuid,uuid,uuid,text,bigint,boolean)
    RENAME TO finish_restricted_cleanup_original;
REVOKE ALL ON FUNCTION ar.finish_restricted_cleanup_original(uuid,uuid,uuid,text,bigint,boolean) FROM PUBLIC,ar_execution;
CREATE FUNCTION ar.finish_restricted_cleanup(w uuid,p uuid,job uuid,claimant text,recovery_fence bigint,destroyed boolean)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
    IF NOT ar.finish_restricted_cleanup_original(w,p,job,claimant,recovery_fence,destroyed) THEN RETURN false; END IF;
    IF destroyed THEN
        UPDATE ar.jobs j SET status='cancelled',last_error_code='owner_cancelled',updated_at=clock_timestamp()
        WHERE (j.workspace_id,j.project_id,j.id)=(w,p,job)
          AND j.job_type='restricted_candidate_execute' AND j.status='failed'
          AND EXISTS (SELECT FROM ar.restricted_execution_phases ph
              JOIN ar.research_runs r USING(workspace_id,project_id,plan_id)
              JOIN ar.restricted_execution_bindings b ON (b.workspace_id,b.project_id,b.plan_id,b.id)
                  =(ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
              WHERE (ph.workspace_id,ph.project_id,ph.execution_job_id)=(w,p,job)
                AND r.control_state='cancelled' AND r.registered_cancel_comparison_id=ph.comparison_id
                AND b.execution_profile='research-python-v2');
    END IF;
    RETURN true;
END $$;
REVOKE ALL ON FUNCTION ar.finish_restricted_cleanup(uuid,uuid,uuid,text,bigint,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.finish_restricted_cleanup(uuid,uuid,uuid,text,bigint,boolean) TO ar_execution;
"""

def upgrade():
    op.execute(SQL)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.research_runs WHERE registered_cancel_comparison_id IS NOT NULL) THEN
                RAISE EXCEPTION 'preserve registered experiment cancellation history';
            END IF;
        END $$;
        DROP FUNCTION ar.registered_python_cancel_cleanup_pending(uuid,uuid,uuid,text);
        DROP FUNCTION ar.can_cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid);
        DROP FUNCTION ar.cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid);
        DROP FUNCTION ar.finish_restricted_cleanup(uuid,uuid,uuid,text,bigint,boolean);
        ALTER FUNCTION ar.finish_restricted_cleanup_original(uuid,uuid,uuid,text,bigint,boolean)
            RENAME TO finish_restricted_cleanup;
        GRANT EXECUTE ON FUNCTION ar.finish_restricted_cleanup(uuid,uuid,uuid,text,bigint,boolean) TO ar_execution;
        ALTER TABLE ar.research_runs DROP COLUMN registered_cancel_comparison_id;
    """)
