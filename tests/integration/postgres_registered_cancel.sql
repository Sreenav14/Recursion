\set ON_ERROR_STOP on
-- Opt-in only, after 0113. Use the existing isolated acceptance database.
-- Supply workspace_id, project_id, plan_id and owner_id via psql -v.
-- Fixture precondition: a fresh, inert approved research-python-v2 phase at
-- iteration 1, already claimed exactly once, no runner or evaluator process.
-- The test simulates interruption/teardown; it never launches a guest.
BEGIN;
SET LOCAL statement_timeout = '5s';
SET LOCAL lock_timeout = '2s';
DO $$
BEGIN
    IF current_database() <> 'recursion_acceptance_072'
       OR NOT pg_has_role(session_user, 'ar_control', 'MEMBER')
       OR NOT pg_has_role(session_user, 'ar_execution', 'MEMBER') THEN
        RAISE EXCEPTION 'Use the disposable acceptance DB and existing fixture operator role';
    END IF;
END
$$;
SELECT set_config('app.workspace_id', :'workspace_id', true),
       set_config('test.cancel_project', :'project_id', true),
       set_config('test.cancel_plan', :'plan_id', true),
       set_config('test.cancel_owner', :'owner_id', true);

DO $$
DECLARE
    w uuid := ar.workspace_context();
    p uuid := current_setting('test.cancel_project')::uuid;
    plan uuid := current_setting('test.cancel_plan')::uuid;
    actor uuid := current_setting('test.cancel_owner')::uuid;
    phase ar.restricted_execution_phases;
    original ar.jobs;
    observed ar.jobs;
    run ar.research_runs;
    recovery jsonb;
    replacement bigint;
BEGIN
    SELECT ph.* INTO STRICT phase FROM ar.restricted_execution_phases ph
    WHERE (ph.workspace_id,ph.project_id,ph.plan_id,ph.iteration)=(w,p,plan,1);
    SELECT j.* INTO STRICT original FROM ar.jobs j
    WHERE (j.workspace_id,j.project_id,j.id)=(w,p,phase.execution_job_id);
    SELECT r.* INTO STRICT run FROM ar.research_runs r
    WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,plan);
    IF original.status <> 'running' OR original.attempt_count <> 1 OR original.max_attempts <> 1
       OR original.lease_owner IS NULL OR original.lease_until <= clock_timestamp()
       OR EXISTS (SELECT FROM ar.restricted_execution_receipts rr
                  WHERE (rr.workspace_id,rr.project_id,rr.execution_job_id)=(w,p,original.id))
       OR NOT ar.can_cancel_registered_python_phase(w,p,plan,run.plan_sha256,phase.comparison_id,
                                                    run.control_revision,actor)
       OR ar.object_handoff_lease(w,p,original.id,original.lease_owner,original.fencing_token) IS NULL THEN
        RAISE EXCEPTION 'The prepared disposable fixture has no cancellable active Python lease';
    END IF;

    IF ar.cancel_registered_python_phase(w,p,plan,run.plan_sha256,phase.comparison_id,
                                         run.control_revision,actor) IS DISTINCT FROM 'accepted' THEN
        RAISE EXCEPTION 'Owner cancellation did not fence the active lease';
    END IF;
    SELECT j.* INTO STRICT observed FROM ar.jobs j
    WHERE (j.workspace_id,j.project_id,j.id)=(w,p,original.id);
    IF observed.status <> 'reconciling' OR observed.last_error_code <> 'owner_cancel_cleanup_pending'
       OR observed.lease_owner IS NOT NULL OR observed.fencing_token <> original.fencing_token+1
       OR ar.object_handoff_lease(w,p,original.id,original.lease_owner,original.fencing_token) IS NOT NULL
       OR ar.cancel_registered_python_phase(w,p,plan,run.plan_sha256,phase.comparison_id,
                                            run.control_revision,actor) IS DISTINCT FROM 'replayed' THEN
        RAISE EXCEPTION 'Cancellation lost its fence, cleanup wait or replay identity';
    END IF;

    recovery := ar.claim_restricted_cleanup(w,p,'native-test-cleanup',60);
    replacement := (recovery->>'fence')::bigint;
    IF recovery->>'id' IS DISTINCT FROM original.id::text OR replacement IS DISTINCT FROM original.fencing_token+2
       OR ar.finish_restricted_cleanup(w,p,original.id,'native-test-cleanup',original.fencing_token, true) THEN
        RAISE EXCEPTION 'Cleanup did not enforce a distinct recovery lease';
    END IF;
    -- In this inert fixture, no guest was ever started. Acknowledge teardown
    -- using the same cleanup callback the real worker uses after destroy.
    IF NOT ar.finish_restricted_cleanup(w,p,original.id,'native-test-cleanup',replacement,true) THEN
        RAISE EXCEPTION 'Current cleanup lease could not settle cancellation';
    END IF;
    SELECT j.* INTO STRICT observed FROM ar.jobs j
    WHERE (j.workspace_id,j.project_id,j.id)=(w,p,original.id);
    IF observed.status <> 'cancelled' OR observed.last_error_code <> 'owner_cancelled'
       OR observed.attempt_count <> 1
       OR EXISTS (SELECT FROM ar.restricted_execution_receipts rr
                  WHERE (rr.workspace_id,rr.project_id,rr.execution_job_id)=(w,p,original.id))
       OR EXISTS (SELECT FROM ar.restricted_execution_phases ph
                  WHERE (ph.workspace_id,ph.project_id,ph.plan_id)=(w,p,plan) AND ph.iteration>1) THEN
        RAISE EXCEPTION 'Cancelled execution scored, reran or admitted a successor';
    END IF;
END
$$;
ROLLBACK;
