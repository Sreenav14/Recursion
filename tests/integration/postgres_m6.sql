\set ON_ERROR_STOP on
-- Run as the database administrator against a disposable database after
-- applying migration 0015_workspace_discovery. Role checks use real database
-- privileges. All fixtures roll back. Requires ar_identity to exist
-- (bootstrap_roles.sql must provision it before the live gate).
BEGIN;

-- Operator-owned gateway rows (migration owner / administrator path).
INSERT INTO ar.model_rate_cards (id, provider_account_alias, provider, model_id, feature,
                                 pricing_version, currency, input_rate, output_rate, billable_units,
                                 effective_from, verified_at, evidence_ref, data_policy_ref)
VALUES ('a6000000-0000-4000-8000-000000000010', 'local-free', 'local', 'llama-local', 'chat',
        'free-v1', 'USD', 0, 0, '{"input": "per_1m_tokens", "output": "per_1m_tokens"}',
        now(), now(), 'operator-evidence-2026-11-29', 'data-policy-free-v1');
INSERT INTO ar.provider_quota_windows (id, scope_key, dimension, window_start, window_end, limit_units)
VALUES ('a6000000-0000-4000-8000-000000000011', 'local-free-account', 'requests',
        '2026-11-29 00:00:00+00', '2026-11-30 00:00:00+00', 1000);

DO $$ BEGIN
    IF (SELECT count(*) FROM information_schema.tables
        WHERE table_schema = 'ar' AND table_name IN (
            'users', 'sessions', 'memberships', 'task_dependencies', 'hypotheses',
            'approvals', 'audit_events', 'model_rate_cards', 'provider_quota_windows',
            'provider_quota_operations', 'provider_quota_operation_dimensions')) <> 11 THEN
        RAISE EXCEPTION 'M6/M3 revision tables are missing';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conname = 'budget_reservations_charge_amount')
       OR NOT EXISTS (SELECT FROM pg_constraint WHERE conname = 'usage_ledger_entry_signs')
       OR NOT EXISTS (SELECT FROM pg_constraint WHERE conname = 'campaigns_wait_state')
       OR NOT EXISTS (SELECT FROM pg_constraint WHERE conname = 'campaign_created_by_user_fk')
       OR NOT EXISTS (SELECT FROM pg_constraint WHERE conname = 'finding_hypothesis_fk') THEN
        RAISE EXCEPTION 'M6/M3 constraints are missing';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_trigger WHERE tgname = 'usage_ledger_zero_delta_provenance'
                   AND tgrelid = 'ar.usage_ledger'::regclass)
       OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgname = 'quota_dimension_window'
                      AND tgrelid = 'ar.provider_quota_operation_dimensions'::regclass)
       OR (SELECT count(*) FROM pg_trigger WHERE tgname = 'immutable_record'
             AND tgrelid IN ('ar.model_rate_cards'::regclass, 'ar.audit_events'::regclass)) <> 2 THEN
        RAISE EXCEPTION 'M6/M3 triggers are missing';
    END IF;
END $$;

-- Fixture chain (postgres_m2.sql patterns): workspace -> protocol -> campaign.
SET LOCAL ROLE ar_control;
SELECT set_config('app.workspace_id', 'a6000000-0000-4000-8000-000000000001', true);
INSERT INTO ar.workspaces (id, name, status)
VALUES ('a6000000-0000-4000-8000-000000000001', 'm6 workspace', 'active');
INSERT INTO ar.projects (workspace_id, id, name, status)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002', 'm6 project', 'active');

SET LOCAL ROLE ar_ingestion;
INSERT INTO ar.artifacts (workspace_id, project_id, id, kind, bucket, object_key, object_version,
                          sha256, size_bytes, media_type, status)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000003', 'manifest', 'ar-sources', 'm6/manifest',
        'manifest-version-1', repeat('a', 64), 1, 'application/json', 'ready'),
       (ar.workspace_context(), 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000015', 'raw', 'ar-sources', 'm6/source',
        'source-version-1', repeat('b', 64), 1, 'text/plain', 'ready');
INSERT INTO ar.sources (workspace_id, project_id, id, name, kind, status)
VALUES (ar.workspace_context(), 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000016', 'm6 source', 'document', 'active');
INSERT INTO ar.source_versions (workspace_id, project_id, id, source_id, revision, raw_artifact_id,
                                parsed_artifact_id, content_sha256, parser_version, status, ready_at)
VALUES (ar.workspace_context(), 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000017', 'a6000000-0000-4000-8000-000000000016', 1,
        'a6000000-0000-4000-8000-000000000015', 'a6000000-0000-4000-8000-000000000015',
        repeat('b', 64), 'test-v1', 'ready', now());
INSERT INTO ar.corpus_versions (workspace_id, project_id, id, name, manifest_sha256, manifest_artifact_id, status)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000004', 'm6 corpus', repeat('a', 64),
        'a6000000-0000-4000-8000-000000000003', 'draft');
INSERT INTO ar.corpus_documents (workspace_id, project_id, corpus_version_id, source_id, source_version_id)
VALUES (ar.workspace_context(), 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000004', 'a6000000-0000-4000-8000-000000000016',
        'a6000000-0000-4000-8000-000000000017');
UPDATE ar.corpus_versions SET status = 'frozen', frozen_at = now()
WHERE id = 'a6000000-0000-4000-8000-000000000004';

SET LOCAL ROLE ar_benchmark_importer;
INSERT INTO ar.datasets (workspace_id, project_id, id, name)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000005', 'm6 benchmark');
INSERT INTO ar.dataset_versions (workspace_id, project_id, id, dataset_id, corpus_version_id, revision,
                                 manifest_sha256, status)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000006', 'a6000000-0000-4000-8000-000000000005',
        'a6000000-0000-4000-8000-000000000004', 1, repeat('c', 64), 'draft');
INSERT INTO ar.benchmark_splits (workspace_id, project_id, dataset_version_id, split, split_sha256, query_count)
SELECT ar.workspace_context(), 'a6000000-0000-4000-8000-000000000002',
       'a6000000-0000-4000-8000-000000000006', split, repeat('d', 64), 1
FROM (VALUES ('development'), ('validation'), ('holdout')) AS splits(split);
INSERT INTO vault.split_objects (workspace_id, project_id, split_id, kind, bucket, object_key,
                                 object_version, sha256, size_bytes)
SELECT b.workspace_id, b.project_id, b.id, k.kind, 'ar-benchmarks', 'm6/' || b.split || '/' || k.kind,
       'split-object-version-1', repeat('e', 64), 1
FROM ar.benchmark_splits b CROSS JOIN (VALUES ('queries'), ('qrels')) k(kind)
WHERE b.dataset_version_id = 'a6000000-0000-4000-8000-000000000006';
UPDATE ar.dataset_versions SET status = 'frozen', frozen_at = now()
WHERE id = 'a6000000-0000-4000-8000-000000000006';

SET LOCAL ROLE ar_control;
INSERT INTO ar.evaluation_protocols (workspace_id, project_id, id, dataset_version_id, name, operator_version,
                                     evaluator_version, primary_metric, direction, reporting_cutoff,
                                     minimum_gain, protocol_sha256)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000007', 'a6000000-0000-4000-8000-000000000006', 'm6 evaluation',
        'opensearch-bm25-v1', 'eval-v1', 'recall_at_10', 'maximize', 10, 0, repeat('3', 64));
INSERT INTO ar.campaigns (workspace_id, project_id, id, protocol_id, objective, status, graph_version,
                          max_experiments, max_parallel_experiments, experiments_admitted)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000007',
        'Evaluate lexical retrieval', 'running', 'm6-local-v1', 2, 1, 0);

-- Identity: ar_identity owns users/sessions, reads memberships by app.user_id,
-- and has no path into budget, gateway or campaign records.
SET LOCAL ROLE ar_identity;
DO $$ BEGIN
    IF NOT has_table_privilege(current_user, 'ar.users', 'INSERT')
       OR NOT has_table_privilege(current_user, 'ar.sessions', 'UPDATE')
       OR NOT has_table_privilege(current_user, 'ar.memberships', 'SELECT')
       OR NOT has_table_privilege(current_user, 'ar.workspaces', 'SELECT') THEN
        RAISE EXCEPTION 'identity role cannot run the identity path';
    END IF;
    IF has_table_privilege(current_user, 'ar.memberships', 'INSERT')
       OR has_table_privilege(current_user, 'ar.budget_reservations', 'INSERT')
       OR has_table_privilege(current_user, 'ar.model_rate_cards', 'SELECT')
       OR has_table_privilege(current_user, 'ar.usage_ledger', 'SELECT')
       OR has_table_privilege(current_user, 'ar.campaigns', 'SELECT') THEN
        RAISE EXCEPTION 'identity role has authority outside identity';
    END IF;
END $$;
INSERT INTO ar.users (id, issuer, subject, display_name, email)
VALUES ('a6000000-0000-4000-8000-000000000009', 'https://idp.local/realms/recursion', 'user-1',
        'M6 User', 'm6@example.invalid');
INSERT INTO ar.sessions (user_id, token_hash, expires_at, idle_expires_at)
VALUES ('a6000000-0000-4000-8000-000000000009', repeat('b', 64),
        now() + interval '8 hours', now() + interval '1 hour');

SET LOCAL ROLE ar_control;
INSERT INTO ar.memberships (workspace_id, user_id, role)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000009', 'owner');
DO $$ BEGIN
    IF has_table_privilege(current_user, 'ar.users', 'SELECT')
       OR has_table_privilege(current_user, 'ar.sessions', 'SELECT') THEN
        RAISE EXCEPTION 'control role can read identity tables';
    END IF;
END $$;

SET LOCAL ROLE ar_identity;
SELECT set_config('app.workspace_id', '', true);
SELECT set_config('app.user_id', 'a6000000-0000-4000-8000-000000000009', true);
DO $$ BEGIN
    IF (SELECT count(*) FROM ar.memberships) <> 1
       OR (SELECT count(*) FROM ar.workspaces) <> 1 THEN
        RAISE EXCEPTION 'identity workspace discovery did not resolve the session user';
    END IF;
END $$;
SELECT set_config('app.user_id', 'a6000000-0000-4000-8000-000000000099', true);
DO $$ BEGIN
    IF EXISTS (SELECT FROM ar.memberships) OR EXISTS (SELECT FROM ar.workspaces) THEN
        RAISE EXCEPTION 'identity workspace discovery exposed another user';
    END IF;
END $$;

-- Zero-dollar budget semantics (handbook ch.09 SS3.1).
SET LOCAL ROLE ar_control;
SELECT set_config('app.workspace_id', 'a6000000-0000-4000-8000-000000000001', true);
INSERT INTO ar.budget_reservations (workspace_id, project_id, campaign_id, id, operation_key, category,
                                    reserved_amount_micros, status, rate_card_version, charge_class)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000012',
        'op-free-call', 'model', 0, 'reserved', 'free-v1', 'verified_zero');
INSERT INTO ar.budget_reservations (workspace_id, project_id, campaign_id, id, operation_key, category,
                                    reserved_amount_micros, status, rate_card_version, charge_class)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000013',
        'op-metered-call', 'model', 500, 'reserved', 'free-v1', 'metered');
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.budget_reservations (workspace_id, project_id, campaign_id, operation_key, category,
                                            reserved_amount_micros, status, rate_card_version, charge_class)
        VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
                'a6000000-0000-4000-8000-000000000008', 'op-metered-zero', 'model', 0,
                'reserved', 'free-v1', 'metered');
        RAISE EXCEPTION 'metered reservation accepted amount = 0';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;
INSERT INTO ar.usage_ledger (workspace_id, project_id, campaign_id, reservation_id, entry_key, entry_type,
                             reserved_delta_micros, spent_delta_micros, actual_charge_status)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000012',
        'free-reserve', 'reserve', 0, 0, 'confirmed_zero');
-- Fire the deferred provenance trigger now; the verified_zero entry must pass.
SET CONSTRAINTS ALL IMMEDIATE;
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.usage_ledger (workspace_id, project_id, campaign_id, reservation_id, entry_key,
                                     entry_type, reserved_delta_micros, spent_delta_micros, actual_charge_status)
        VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
                'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000013',
                'metered-zero-reserve', 'reserve', 0, 0, 'estimated');
        RAISE EXCEPTION 'zero-delta reserve was accepted on a metered reservation';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO ar.usage_ledger (workspace_id, project_id, campaign_id, reservation_id, entry_key,
                                     entry_type, reserved_delta_micros, spent_delta_micros, actual_charge_status)
        VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
                'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000012',
                'free-charged-settle', 'settle', 0, 25, 'confirmed_zero');
        RAISE EXCEPTION 'a charged settle was recorded as confirmed_zero';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;
INSERT INTO ar.usage_ledger (workspace_id, project_id, campaign_id, reservation_id, entry_key, entry_type,
                             reserved_delta_micros, spent_delta_micros, actual_charge_status)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000012',
        'free-settle', 'settle', 0, 0, 'confirmed_zero'),
       ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000013',
        'metered-reserve', 'reserve', 500, 0, 'estimated');
DO $$ BEGIN
    BEGIN
        UPDATE ar.campaigns SET wait_reason = 'free_quota_exhausted'
        WHERE id = 'a6000000-0000-4000-8000-000000000008';
        RAISE EXCEPTION 'campaign entered a quota wait without wait_started_at';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;
UPDATE ar.campaigns SET wait_reason = 'free_quota_exhausted', wait_started_at = now(),
    next_eligible_at = '2026-11-30 00:00:00+00', final_earmark_micros = 0
WHERE id = 'a6000000-0000-4000-8000-000000000008';

-- Durable provider operations: identity, uniqueness, dimension/window match.
INSERT INTO ar.provider_quota_operations (workspace_id, project_id, campaign_id, id, logical_operation_key,
                                          provider_attempt_no, provider_account_alias, route_id, rate_card_id,
                                          pricing_version, request_digest, reservation_id, status)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000014',
        'campaign-step-1', 1, 'local-free', 'local/llama-local/chat',
        'a6000000-0000-4000-8000-000000000010', 'free-v1', repeat('d', 64),
        'a6000000-0000-4000-8000-000000000012', 'admitted');
INSERT INTO ar.provider_quota_operation_dimensions (workspace_id, project_id, campaign_id, operation_id,
                                                    dimension, quota_window_id, reserved_units)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000014',
        'requests', 'a6000000-0000-4000-8000-000000000011', 1);
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.provider_quota_operations (workspace_id, project_id, campaign_id, logical_operation_key,
                                                  provider_attempt_no, provider_account_alias, route_id,
                                                  rate_card_id, pricing_version, request_digest,
                                                  reservation_id, status)
        VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
                'a6000000-0000-4000-8000-000000000008', 'campaign-step-1', 1, 'local-free',
                'local/llama-local/chat', 'a6000000-0000-4000-8000-000000000010', 'free-v1',
                repeat('e', 64), 'a6000000-0000-4000-8000-000000000012', 'admitted');
        RAISE EXCEPTION 'duplicate provider operation was admitted';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO ar.provider_quota_operation_dimensions (workspace_id, project_id, campaign_id, operation_id,
                                                            dimension, quota_window_id, reserved_units)
        VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
                'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000014',
                'tokens', 'a6000000-0000-4000-8000-000000000011', 100);
        RAISE EXCEPTION 'quota dimension row accepted a window of another dimension';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;

-- Approvals: the decision is status + decided_by + decided_at, kept consistent.
INSERT INTO ar.approvals (workspace_id, project_id, campaign_id, requested_by, action_type,
                          action_sha256, status, expires_at)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000009',
        'campaign.start', repeat('f', 64), 'pending', now() + interval '1 hour');
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.approvals (workspace_id, project_id, campaign_id, requested_by, action_type,
                                  action_sha256, status, expires_at)
        VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
                'a6000000-0000-4000-8000-000000000008', 'a6000000-0000-4000-8000-000000000009',
                'campaign.start', repeat('1', 64), 'approved', now() + interval '1 hour');
        RAISE EXCEPTION 'approval was decided without a decider';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;
INSERT INTO ar.audit_events (workspace_id, project_id, actor_user_id, actor_kind, actor_ref, action,
                             target_type, target_id, outcome)
VALUES ('a6000000-0000-4000-8000-000000000001', 'a6000000-0000-4000-8000-000000000002',
        'a6000000-0000-4000-8000-000000000009', 'user', 'user-1', 'approval.requested',
        'campaign', 'a6000000-0000-4000-8000-000000000008', 'recorded');

SET LOCAL ROLE ar_research;
DO $$ BEGIN
    IF NOT has_table_privilege(current_user, 'ar.hypotheses', 'INSERT')
       OR NOT has_table_privilege(current_user, 'ar.task_dependencies', 'INSERT') THEN
        RAISE EXCEPTION 'research role cannot record hypotheses or task edges';
    END IF;
    IF has_table_privilege(current_user, 'ar.model_rate_cards', 'SELECT')
       OR has_table_privilege(current_user, 'ar.usage_ledger', 'INSERT')
       OR has_table_privilege(current_user, 'ar.users', 'SELECT')
       OR has_table_privilege(current_user, 'ar.provider_quota_operations', 'INSERT') THEN
        RAISE EXCEPTION 'research role has authority outside the research lifecycle';
    END IF;
END $$;
ROLLBACK;
\echo 'M6 gateway and identity checks passed'
