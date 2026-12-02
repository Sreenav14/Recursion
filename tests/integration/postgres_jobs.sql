\set ON_ERROR_STOP on
-- Run after 0004. All database fixtures roll back.
BEGIN;
SET LOCAL ROLE ar_control;
SELECT set_config('app.workspace_id', '56a5e171-d7e4-410d-8faa-b2c5dc0a0001', true);
INSERT INTO ar.workspaces (id, name, status)
VALUES (ar.workspace_context(), 'job test workspace', 'active');
INSERT INTO ar.projects (workspace_id, id, name, status)
VALUES (ar.workspace_context(), '56a5e171-d7e4-410d-8faa-b2c5dc0a0002', 'job test project', 'active'),
       (ar.workspace_context(), '56a5e171-d7e4-410d-8faa-b2c5dc0a0003', 'other job project', 'active');

DO $$
DECLARE
    scope_id uuid := ar.workspace_context();
    project uuid := '56a5e171-d7e4-410d-8faa-b2c5dc0a0002';
    other_project uuid := '56a5e171-d7e4-410d-8faa-b2c5dc0a0003';
    due timestamptz := statement_timestamp();
    low_priority uuid;
    high_priority uuid;
    other_job uuid;
    claimed ar.jobs;
    expired ar.jobs;
    retried ar.jobs;
BEGIN
    low_priority := ar.enqueue_job(scope_id, project, NULL, NULL, 'evaluate', 'operation-low', '{}', 1, due, 2);
    high_priority := ar.enqueue_job(scope_id, project, NULL, NULL, 'evaluate', 'operation-high', '{}', 2, due, 2);
    other_job := ar.enqueue_job(scope_id, other_project, NULL, NULL, 'evaluate', 'operation-high', '{}', 5, due, 2);
    PERFORM ar.enqueue_job(scope_id, project, NULL, NULL, 'evaluate', 'operation-delay', '{}', 99, due + interval '1 hour', 2);
    PERFORM ar.enqueue_job(scope_id, project, NULL, NULL, 'ingest', 'operation-ingest', '{}', 99, due, 2);
    IF high_priority IS NOT DISTINCT FROM other_job OR high_priority IS DISTINCT FROM
        ar.enqueue_job(scope_id, project, NULL, NULL, 'evaluate', 'operation-high', '{}', 2, due, 2) THEN
        RAISE EXCEPTION 'queue operation replay or project scope failed';
    END IF;
    BEGIN
        PERFORM ar.enqueue_job(scope_id, project, NULL, NULL, 'evaluate', 'operation-high', '{"changed":true}', 2, due, 2);
        RAISE EXCEPTION 'reused an operation key with changed inputs';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
    BEGIN
        UPDATE ar.jobs SET status = 'succeeded' WHERE id = high_priority;
        RAISE EXCEPTION 'control updated queue state outside the routines';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM ar.enqueue_job('56a5e171-d7e4-410d-8faa-b2c5dc0a0099', project, NULL, NULL,
                               'evaluate', 'wrong-scope', '{}', 0, due, 1);
        RAISE EXCEPTION 'enqueue accepted mismatched workspace';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;

    SELECT * INTO STRICT claimed FROM ar.claim_job(scope_id, project, ARRAY['evaluate'], 'worker-a', 60);
    IF claimed.id IS DISTINCT FROM high_priority OR claimed.attempt_count <> 1 OR claimed.fencing_token <= 0 THEN
        RAISE EXCEPTION 'claim selected the wrong job or failed to increment its lease counters';
    END IF;
    IF ar.heartbeat_job(scope_id, project, claimed.id, 'worker-b', claimed.fencing_token, 60) IS DISTINCT FROM false
       OR ar.heartbeat_job(scope_id, project, claimed.id, 'worker-a', claimed.fencing_token - 1, 60) IS DISTINCT FROM false
       OR ar.finish_job(scope_id, other_project, claimed.id, 'worker-a', claimed.fencing_token, 'succeeded', NULL)
           IS DISTINCT FROM false THEN
        RAISE EXCEPTION 'owner, fence or project guard failed';
    END IF;
    IF ar.heartbeat_job(scope_id, project, claimed.id, 'worker-a', claimed.fencing_token, 60) IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'a current lease could not be renewed';
    END IF;
    IF ar.finish_job(scope_id, project, claimed.id, 'worker-a', claimed.fencing_token, 'succeeded', NULL)
           IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'a current lease could not be completed';
    END IF;

    SELECT * INTO STRICT claimed FROM ar.claim_job(scope_id, project, ARRAY['evaluate'], 'worker-a', 1);
    IF claimed.id IS DISTINCT FROM low_priority THEN RAISE EXCEPTION 'wrong second claim'; END IF;
    PERFORM pg_sleep_until(claimed.lease_until + interval '100 milliseconds');
    IF ar.heartbeat_job(scope_id, project, claimed.id, 'worker-a', claimed.fencing_token, 60) IS DISTINCT FROM false
       OR ar.finish_job(scope_id, project, claimed.id, 'worker-a', claimed.fencing_token, 'succeeded', NULL)
           IS DISTINCT FROM false
       OR EXISTS (SELECT FROM ar.claim_job(scope_id, project, ARRAY['evaluate'], 'worker-b', 60)) THEN
        RAISE EXCEPTION 'an expired lease was renewed, finished or retried without reconciliation';
    END IF;
    SELECT * INTO STRICT expired FROM ar.reconcile_expired_jobs(scope_id, project, 1);
    IF expired.id IS DISTINCT FROM low_priority OR expired.status <> 'reconciling'
       OR expired.fencing_token <= claimed.fencing_token OR expired.lease_owner IS NOT NULL
       OR ar.resolve_job(scope_id, project, expired.id, claimed.fencing_token, 'queued', due) IS DISTINCT FROM false
       OR ar.resolve_job(scope_id, project, expired.id, expired.fencing_token, 'queued', due) IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'reconciliation did not invalidate the old fence or require the current one';
    END IF;
    SELECT * INTO STRICT retried FROM ar.claim_job(scope_id, project, ARRAY['evaluate'], 'worker-b', 60);
    IF retried.id IS DISTINCT FROM low_priority OR retried.attempt_count <> 2
       OR ar.finish_job(scope_id, project, retried.id, 'worker-b', retried.fencing_token, 'reconciling', 'uncertain')
           IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'retry did not keep the logical job or reach explicit reconciliation';
    END IF;
    SELECT * INTO STRICT expired FROM ar.jobs WHERE id = retried.id;
    IF ar.resolve_job(scope_id, project, expired.id, expired.fencing_token, 'queued', due) IS DISTINCT FROM false
       OR ar.resolve_job(scope_id, project, expired.id, expired.fencing_token, 'failed', NULL) IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'retry exhaustion did not require terminal reconciliation';
    END IF;

    PERFORM set_config('app.workspace_id', '', true);
    IF EXISTS (SELECT FROM ar.jobs) OR EXISTS (SELECT FROM ar.claim_job(scope_id, other_project, ARRAY['evaluate'], 'worker-b', 60)) THEN
        RAISE EXCEPTION 'queue returned jobs without a workspace context';
    END IF;
    PERFORM set_config('app.workspace_id', scope_id::text, true);
END;
$$;

SET LOCAL ROLE ar_execution;
DO $$ BEGIN
    BEGIN
        PERFORM * FROM ar.claim_job(ar.workspace_context(), '56a5e171-d7e4-410d-8faa-b2c5dc0a0002', ARRAY['evaluate'], 'worker-a', 60);
        RAISE EXCEPTION 'execution role claimed a job directly';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
ROLLBACK;
\echo 'M2 job lease, authority and reconciliation checks passed'
