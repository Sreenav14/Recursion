\set ON_ERROR_STOP on
BEGIN;

INSERT INTO ar.workspaces (id, name, status)
VALUES ('b2100000-0000-0000-0000-000000000001', 'V1 metering fixture', 'active');
INSERT INTO ar.projects (workspace_id, id, name, status)
VALUES ('b2100000-0000-0000-0000-000000000001', 'b2100000-0000-0000-0000-000000000002',
        'V1 metering fixture', 'active');

SET LOCAL ROLE ar_control;
SELECT set_config('app.workspace_id', 'b2100000-0000-0000-0000-000000000001', true);

DO $$
DECLARE
    workspace uuid := 'b2100000-0000-0000-0000-000000000001';
    project uuid := 'b2100000-0000-0000-0000-000000000002';
    route ar.sha256 := repeat('a', 64);
    first_call ar.sha256 := repeat('b', 64);
    second_call ar.sha256 := repeat('c', 64);
BEGIN
    IF NOT ar.reserve_embedding(workspace, project, first_call, NULL, route, 20, 4, 200000, 2, 20, 4) THEN
        RAISE EXCEPTION 'First embedding request must be admitted';
    END IF;
    IF ar.reserve_embedding(workspace, project, second_call, NULL, route, 1, 1, 200000, 2, 20, 4) THEN
        RAISE EXCEPTION 'An open reservation must block over-budget requests';
    END IF;
    IF NOT ar.settle_embedding(workspace, project, first_call, 10, 2, 'provider', NULL, NULL) THEN
        RAISE EXCEPTION 'An open embedding reservation must settle';
    END IF;
    IF ar.settle_embedding(workspace, project, first_call, 10, 2, 'provider', NULL, NULL) THEN
        RAISE EXCEPTION 'An embedding reservation must not settle twice';
    END IF;
    IF NOT ar.reserve_embedding(workspace, project, second_call, NULL, route, 5, 1, 200000, 2, 20, 4) THEN
        RAISE EXCEPTION 'Settling actual usage must free the unused budget';
    END IF;
    IF (SELECT input_micros_per_million FROM ar.embedding_operations
        WHERE (workspace_id, project_id, operation_key) = (workspace, project, second_call)) <> 200000 THEN
        RAISE EXCEPTION 'An embedding operation must retain the approved rate';
    END IF;
    IF has_table_privilege(current_user, 'ar.embedding_daily_quota', 'UPDATE') THEN
        RAISE EXCEPTION 'The control role must use the guarded quota functions';
    END IF;
END;
$$;

ROLLBACK;
