\set ON_ERROR_STOP on
-- Run against a disposable database after applying the current schema.
BEGIN;
SET LOCAL ROLE ar_control;
SELECT set_config('app.workspace_id', '5dad200a-f6b7-441f-b8c2-3a28eb93f96f', true);
INSERT INTO ar.workspaces (id, name, status)
VALUES ('5dad200a-f6b7-441f-b8c2-3a28eb93f96f', 'test workspace A', 'active');
INSERT INTO ar.projects (workspace_id, id, name, status)
VALUES ('5dad200a-f6b7-441f-b8c2-3a28eb93f96f', '75a40e15-1eb1-447e-ab1c-9d953ede032b', 'test project A', 'active');
SELECT set_config('app.workspace_id', '8b93eada-ab48-4d05-a896-9c4923f6909f', true);
INSERT INTO ar.workspaces (id, name, status)
VALUES ('8b93eada-ab48-4d05-a896-9c4923f6909f', 'test workspace B', 'active');
INSERT INTO ar.projects (workspace_id, id, name, status)
VALUES ('8b93eada-ab48-4d05-a896-9c4923f6909f', '364b913d-c0d8-40bc-9dfd-50d7b9de4697', 'test project B', 'active');
DO $$ BEGIN
    IF (SELECT count(*) FROM ar.projects WHERE id IN (
        '75a40e15-1eb1-447e-ab1c-9d953ede032b', '364b913d-c0d8-40bc-9dfd-50d7b9de4697'
    )) <> 1 THEN
        RAISE EXCEPTION 'cross-workspace project returned or authorized project missing';
    END IF;
    BEGIN
        INSERT INTO ar.artifacts (workspace_id, project_id, id, kind, bucket, object_key, object_version,
                                  sha256, size_bytes, media_type, status)
        VALUES ('8b93eada-ab48-4d05-a896-9c4923f6909f', '364b913d-c0d8-40bc-9dfd-50d7b9de4697',
                '8fa5d9cf-ec90-4cbd-8e4b-938a7090c878', 'raw', 'ar-sources', 'm1-test', 'test-version',
                repeat('0', 64), 0, 'text/plain', 'ready');
        RAISE EXCEPTION 'control role can register raw source artifacts without ingestion';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
SELECT set_config('app.workspace_id', '', true);
DO $$ BEGIN
    IF EXISTS (SELECT FROM ar.projects) THEN RAISE EXCEPTION 'unset workspace context exposed rows'; END IF;
END $$;

SET LOCAL ROLE ar_ingestion;
SELECT set_config('app.workspace_id', '8b93eada-ab48-4d05-a896-9c4923f6909f', true);
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.sources (workspace_id, project_id, name, kind, status)
        VALUES ('8b93eada-ab48-4d05-a896-9c4923f6909f', '75a40e15-1eb1-447e-ab1c-9d953ede032b',
                'mismatched project', 'document', 'active');
        RAISE EXCEPTION 'cross-workspace project reference accepted';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO ar.sources (workspace_id, project_id, name, kind, status)
        VALUES ('5dad200a-f6b7-441f-b8c2-3a28eb93f96f', '75a40e15-1eb1-447e-ab1c-9d953ede032b',
                'cross-workspace insert', 'document', 'active');
        RAISE EXCEPTION 'cross-workspace insert accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
INSERT INTO ar.artifacts (workspace_id, project_id, id, kind, bucket, object_key, object_version,
                          sha256, size_bytes, media_type, status)
VALUES ('8b93eada-ab48-4d05-a896-9c4923f6909f', '364b913d-c0d8-40bc-9dfd-50d7b9de4697',
        '8fa5d9cf-ec90-4cbd-8e4b-938a7090c878', 'raw', 'ar-sources', 'm1-test', 'test-version',
        repeat('0', 64), 0, 'text/plain', 'ready');
DO $$ BEGIN
    BEGIN
        UPDATE ar.artifacts SET sha256 = repeat('1', 64) WHERE id = '8fa5d9cf-ec90-4cbd-8e4b-938a7090c878';
        RAISE EXCEPTION 'ingestion role rewrote the artifact digest';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
ROLLBACK;
\echo 'M1 PostgreSQL scope and privileges verified'
