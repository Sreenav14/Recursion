\set ON_ERROR_STOP on
\set migration_password ''
\getenv migration_password RECURSION_MIGRATION_PASSWORD
SELECT length(:'migration_password') > 0 AS migration_password_configured \gset
\if :migration_password_configured
\else
  DO $$ BEGIN RAISE EXCEPTION 'Set RECURSION_MIGRATION_PASSWORD before bootstrapping roles.'; END; $$;
\endif

BEGIN;
SELECT 'CREATE ROLE ar_control NOLOGIN' WHERE NOT EXISTS (
    SELECT FROM pg_roles WHERE rolname = 'ar_control'
) \gexec
SELECT 'CREATE ROLE ar_ingestion NOLOGIN' WHERE NOT EXISTS (
    SELECT FROM pg_roles WHERE rolname = 'ar_ingestion'
) \gexec
SELECT format('CREATE ROLE %I NOLOGIN', requested.name)
FROM (VALUES ('ar_benchmark_importer'), ('ar_execution'), ('ar_evaluator'), ('ar_research'),
             ('ar_identity'), ('ar_runtime_approver')) AS requested(name)
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = requested.name) \gexec
SELECT format('CREATE ROLE recursion_migrator LOGIN PASSWORD %L', :'migration_password') WHERE NOT EXISTS (
    SELECT FROM pg_roles WHERE rolname = 'recursion_migrator'
) \gexec
DO $$ BEGIN
    IF EXISTS (
        SELECT FROM pg_roles
        WHERE rolname IN ('recursion_migrator', 'ar_control', 'ar_ingestion',
                          'ar_benchmark_importer', 'ar_execution', 'ar_evaluator', 'ar_research',
                          'ar_identity', 'ar_runtime_approver')
          AND (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls
               OR rolcanlogin <> (rolname = 'recursion_migrator'))
    ) THEN
        RAISE EXCEPTION 'Existing Recursion roles do not match the expected privileges.';
    END IF;
END $$;
GRANT CREATE ON DATABASE recursion TO recursion_migrator;
CREATE SCHEMA IF NOT EXISTS migration_meta AUTHORIZATION recursion_migrator;
COMMIT;
