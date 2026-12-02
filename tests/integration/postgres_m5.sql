\set ON_ERROR_STOP on
-- Run against a disposable database migrated through 0012_report_projection.
-- Budget, event and report rows hang off a campaign, whose full fixture chain
-- (frozen corpus, dataset, protocol) is seeded by postgres_m2.sql patterns;
-- here the campaign-scoped inserts are exercised as FK rejections, and the
-- append-only triggers are asserted directly, in the postgres_m3.sql style.
BEGIN;
DO $$ BEGIN
    IF (SELECT count(*) FROM pg_trigger WHERE tgname = 'immutable_record'
          AND tgrelid IN ('ar.usage_ledger'::regclass, 'ar.campaign_events'::regclass,
                          'ar.reports'::regclass, 'vault.holdout_consumptions'::regclass,
                          'vault.final_scores'::regclass)) <> 5 THEN
        RAISE EXCEPTION 'M5/M6 append-only triggers are missing';
    END IF;
END $$;

SET LOCAL ROLE ar_control;
SELECT set_config('app.workspace_id', 'a5000000-0000-4000-8000-000000000001', true);
INSERT INTO ar.workspaces (id, name, status)
VALUES ('a5000000-0000-4000-8000-000000000001', 'm5 workspace', 'active');
INSERT INTO ar.projects (workspace_id, id, name, status)
VALUES ('a5000000-0000-4000-8000-000000000001', 'a5000000-0000-4000-8000-000000000002', 'm5 project', 'active');
DO $$ BEGIN
    IF NOT has_column_privilege(current_user, 'ar.campaigns', 'event_sequence', 'UPDATE')
       OR NOT has_column_privilege(current_user, 'ar.campaigns', 'reserved_micros', 'UPDATE')
       OR NOT has_column_privilege(current_user, 'ar.campaigns', 'spent_micros', 'UPDATE')
       OR NOT has_table_privilege(current_user, 'ar.budget_reservations', 'INSERT')
       OR NOT has_table_privilege(current_user, 'ar.usage_ledger', 'INSERT')
       OR NOT has_table_privilege(current_user, 'ar.campaign_events', 'INSERT')
       OR NOT has_table_privilege(current_user, 'ar.reports', 'INSERT')
       OR NOT has_table_privilege(current_user, 'ar.finalizations', 'INSERT') THEN
        RAISE EXCEPTION 'control role cannot run budget, events, finalization or reports';
    END IF;
    IF has_schema_privilege(current_user, 'vault', 'USAGE')
       OR has_table_privilege(current_user, 'ar.usage_ledger', 'UPDATE')
       OR has_table_privilege(current_user, 'ar.campaign_events', 'DELETE') THEN
        RAISE EXCEPTION 'control role can read final scores or rewrite append-only records';
    END IF;
    IF NOT has_function_privilege(current_user, 'ar.confirmation_report_inputs(uuid,uuid,uuid)', 'EXECUTE') THEN
        RAISE EXCEPTION 'control role cannot read the approved confirmation projection';
    END IF;
    BEGIN
        INSERT INTO ar.budget_reservations (workspace_id, project_id, campaign_id, operation_key,
                                            category, reserved_amount_micros, status, rate_card_version)
        VALUES ('a5000000-0000-4000-8000-000000000001', 'a5000000-0000-4000-8000-000000000002',
                'a5000000-0000-4000-8000-000000000099', 'op-missing-campaign', 'model', 100, 'reserved', 'v1');
        RAISE EXCEPTION 'budget reservation accepted a missing campaign reference';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO ar.campaign_events (workspace_id, project_id, campaign_id, sequence, event_type, schema_version)
        VALUES ('a5000000-0000-4000-8000-000000000001', 'a5000000-0000-4000-8000-000000000002',
                'a5000000-0000-4000-8000-000000000099', 1, 'campaign.started', 1);
        RAISE EXCEPTION 'campaign event accepted a missing campaign reference';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
END $$;

SET LOCAL ROLE ar_evaluator;
SELECT set_config('app.workspace_id', '', true);
DO $$ BEGIN
    IF NOT has_table_privilege(current_user, 'vault.final_scores', 'INSERT')
       OR NOT has_table_privilege(current_user, 'vault.holdout_consumptions', 'INSERT')
       OR NOT has_table_privilege(current_user, 'ar.finalizations', 'SELECT') THEN
        RAISE EXCEPTION 'evaluator role cannot record protected final scores';
    END IF;
    IF has_table_privilege(current_user, 'ar.reports', 'INSERT')
       OR has_table_privilege(current_user, 'ar.usage_ledger', 'INSERT')
       OR has_table_privilege(current_user, 'ar.campaign_events', 'INSERT')
       OR has_table_privilege(current_user, 'ar.budget_reservations', 'UPDATE') THEN
        RAISE EXCEPTION 'evaluator role has authority outside protected scoring';
    END IF;
    IF has_function_privilege(current_user, 'ar.confirmation_report_inputs(uuid,uuid,uuid)', 'EXECUTE') THEN
        RAISE EXCEPTION 'the evaluator can invoke the control report projection';
    END IF;
    IF EXISTS (SELECT FROM ar.finalizations) OR EXISTS (SELECT FROM vault.final_scores) THEN
        RAISE EXCEPTION 'missing workspace context exposed finalization records';
    END IF;
END $$;

SET LOCAL ROLE ar_research;
DO $$ BEGIN
    IF has_table_privilege(current_user, 'ar.usage_ledger', 'SELECT')
       OR has_table_privilege(current_user, 'ar.budget_reservations', 'INSERT')
       OR has_table_privilege(current_user, 'ar.campaign_events', 'INSERT')
       OR has_table_privilege(current_user, 'ar.reports', 'INSERT') THEN
        RAISE EXCEPTION 'research role has access to budget, event or report writes';
    END IF;
END $$;
ROLLBACK;
\echo 'M5 campaign execution checks passed'
