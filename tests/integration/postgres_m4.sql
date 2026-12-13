\set ON_ERROR_STOP on
-- Run against a disposable database after applying the M4 revision (0006).
BEGIN;
SET LOCAL ROLE ar_control;
SELECT set_config('app.workspace_id', 'a4000000-0000-4000-8000-000000000001', true);
INSERT INTO ar.workspaces (id, name, status)
VALUES ('a4000000-0000-4000-8000-000000000001', 'm4 workspace', 'active');
INSERT INTO ar.projects (workspace_id, id, name, status)
VALUES ('a4000000-0000-4000-8000-000000000001', 'a4000000-0000-4000-8000-000000000002', 'm4 project', 'active');
DO $$ BEGIN
    IF (SELECT count(*) FROM pg_trigger WHERE tgname = 'immutable_record'
          AND tgrelid IN ('ar.finding_sources'::regclass, 'ar.attempt_search_builds'::regclass)) <> 2
       OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgname = 'finding_identity'
                      AND tgrelid = 'ar.research_findings'::regclass) THEN
        RAISE EXCEPTION 'M4 immutability triggers are missing';
    END IF;
END $$;

SET LOCAL ROLE ar_ingestion;
SELECT set_config('app.workspace_id', 'a4000000-0000-4000-8000-000000000001', true);
INSERT INTO ar.search_builds (workspace_id, project_id, id, purpose, build_sha256, index_name,
                              mapping_version, embedding_model, embedding_dimension, status, document_count)
VALUES ('a4000000-0000-4000-8000-000000000001', 'a4000000-0000-4000-8000-000000000002',
        'a4000000-0000-4000-8000-000000000003', 'knowledge', repeat('a', 64), 'ar-kb-m4-test',
        'v1', 'test-model', 384, 'pending', 0);
UPDATE ar.search_builds SET status = 'building' WHERE id = 'a4000000-0000-4000-8000-000000000003';
INSERT INTO ar.outbox_events (workspace_id, project_id, event_type, aggregate_id,
                              aggregate_version, schema_version, status, attempt_count)
VALUES ('a4000000-0000-4000-8000-000000000001', 'a4000000-0000-4000-8000-000000000002',
        'search_build.requested', 'a4000000-0000-4000-8000-000000000003', 1, 1, 'pending', 0);
UPDATE ar.outbox_events SET status = 'published', published_at = now()
WHERE aggregate_id = 'a4000000-0000-4000-8000-000000000003';
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.search_builds (workspace_id, project_id, purpose, build_sha256, index_name,
                                      mapping_version, embedding_model, embedding_dimension, status, document_count)
        VALUES ('a4000000-0000-4000-8000-000000000001', 'a4000000-0000-4000-8000-000000000099',
                'knowledge', repeat('b', 64), 'ar-kb-m4-orphan', 'v1', 'test-model', 384, 'pending', 0);
        RAISE EXCEPTION 'search build accepted a missing project reference';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
    BEGIN
        UPDATE ar.search_builds SET build_sha256 = repeat('c', 64)
        WHERE id = 'a4000000-0000-4000-8000-000000000003';
        RAISE EXCEPTION USING MESSAGE = 'search build fingerprint was rewritten', ERRCODE = 'assert_failure';
    EXCEPTION WHEN raise_exception OR insufficient_privilege THEN NULL;
    END;
    BEGIN
        UPDATE ar.outbox_events SET payload = '{"tampered": true}'::jsonb
        WHERE aggregate_id = 'a4000000-0000-4000-8000-000000000003';
        RAISE EXCEPTION USING MESSAGE = 'outbox payload was rewritten', ERRCODE = 'assert_failure';
    EXCEPTION WHEN raise_exception OR insufficient_privilege THEN NULL;
    END;
END $$;

SET LOCAL ROLE ar_research;
SELECT set_config('app.workspace_id', '', true);
DO $$ BEGIN
    IF NOT has_table_privilege(current_user, 'ar.research_findings', 'INSERT')
       OR NOT has_column_privilege(current_user, 'ar.research_findings', 'status', 'UPDATE')
       OR NOT has_table_privilege(current_user, 'ar.finding_sources', 'INSERT')
       OR NOT has_table_privilege(current_user, 'ar.search_builds', 'SELECT')
       OR NOT has_table_privilege(current_user, 'ar.outbox_events', 'INSERT') THEN
        RAISE EXCEPTION 'research role cannot record and cite its findings';
    END IF;
    IF has_column_privilege(current_user, 'ar.research_findings', 'kind', 'UPDATE')
       OR has_table_privilege(current_user, 'ar.search_builds', 'INSERT')
       OR has_column_privilege(current_user, 'ar.outbox_events', 'payload', 'UPDATE')
       OR has_table_privilege(current_user, 'ar.evaluations', 'INSERT') THEN
        RAISE EXCEPTION 'research role has authority outside the knowledge lifecycle';
    END IF;
    IF EXISTS (SELECT FROM ar.research_findings) OR EXISTS (SELECT FROM ar.search_builds) THEN
        RAISE EXCEPTION 'missing workspace context exposed knowledge records';
    END IF;
END $$;

SET LOCAL ROLE ar_execution;
DO $$ BEGIN
    IF NOT has_table_privilege(current_user, 'ar.attempt_search_builds', 'INSERT')
       OR NOT has_table_privilege(current_user, 'ar.search_builds', 'INSERT') THEN
        RAISE EXCEPTION 'execution role cannot register the build an attempt used';
    END IF;
    IF has_table_privilege(current_user, 'ar.research_findings', 'INSERT')
       OR has_table_privilege(current_user, 'ar.outbox_events', 'UPDATE') THEN
        RAISE EXCEPTION 'execution role has access to findings or the outbox lifecycle';
    END IF;
END $$;
ROLLBACK;
\echo 'M4 knowledge checks passed'
