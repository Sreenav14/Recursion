\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE ar_research;
DO $$ BEGIN
    IF NOT has_table_privilege(current_user, 'ar.agents', 'INSERT')
       OR NOT has_column_privilege(current_user, 'ar.tasks', 'result_summary', 'UPDATE')
       OR NOT has_column_privilege(current_user, 'ar.campaigns', 'status', 'SELECT') THEN
        RAISE EXCEPTION 'research role cannot persist its scoped tasks';
    END IF;
    IF has_column_privilege(current_user, 'ar.agents', 'validated_spec', 'UPDATE')
       OR has_column_privilege(current_user, 'ar.tasks', 'operation_key', 'UPDATE')
       OR has_column_privilege(current_user, 'ar.campaigns', 'status', 'UPDATE')
       OR has_table_privilege(current_user, 'ar.evaluations', 'INSERT')
       OR has_schema_privilege(current_user, 'vault', 'USAGE') THEN
        RAISE EXCEPTION 'research role has authority outside its task lifecycle';
    END IF;
    IF EXISTS (SELECT FROM ar.agents) OR EXISTS (SELECT FROM ar.tasks) THEN
        RAISE EXCEPTION 'missing workspace context exposed research records';
    END IF;
END $$;

SET LOCAL ROLE ar_execution;
DO $$ BEGIN
    IF has_table_privilege(current_user, 'ar.agents', 'SELECT, INSERT, UPDATE')
       OR has_table_privilege(current_user, 'ar.tasks', 'SELECT, INSERT, UPDATE') THEN
        RAISE EXCEPTION 'execution role has access to the research task lifecycle';
    END IF;
END $$;
ROLLBACK;
\echo 'M3 research role checks passed'
