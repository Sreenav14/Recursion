\set ON_ERROR_STOP on
-- Run as the database administrator after applying the current migration head.
-- Role checks use real database privileges. All fixtures roll back.
BEGIN;
SET LOCAL ROLE ar_control;
SELECT set_config('app.workspace_id', '34e25150-28f3-45db-9080-0f2ead6e0001', true);
INSERT INTO ar.workspaces (id, name, status)
VALUES ('34e25150-28f3-45db-9080-0f2ead6e0001', 'M2 test workspace', 'active');
INSERT INTO ar.projects (workspace_id, id, name, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', 'M2 test project', 'active');

SET LOCAL ROLE ar_ingestion;
-- These are synthetic metadata references. S3 object IO is tested separately.
INSERT INTO ar.artifacts (workspace_id, project_id, id, kind, bucket, object_key, object_version,
                          sha256, size_bytes, media_type, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0003',
        'manifest', 'ar-sources', 'm2-test/manifest', 'manifest-version-1', repeat('a', 64), 1, 'application/json', 'ready'),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0004',
        'raw', 'ar-sources', 'm2-test/raw', 'raw-version-1', repeat('b', 64), 1, 'text/plain', 'ready');
INSERT INTO ar.sources (workspace_id, project_id, id, name, kind, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0005',
        'First document', 'document', 'active'),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0006',
        'Second document', 'document', 'active');
INSERT INTO ar.source_versions (workspace_id, project_id, id, source_id, revision, raw_artifact_id,
                                parsed_artifact_id, content_sha256, parser_version, status, ready_at)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0007',
        '34e25150-28f3-45db-9080-0f2ead6e0005', 1, '34e25150-28f3-45db-9080-0f2ead6e0004',
        '34e25150-28f3-45db-9080-0f2ead6e0004', repeat('b', 64), 'test-v1', 'ready', now()),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0008',
        '34e25150-28f3-45db-9080-0f2ead6e0006', 1, '34e25150-28f3-45db-9080-0f2ead6e0004',
        '34e25150-28f3-45db-9080-0f2ead6e0004', repeat('b', 64), 'test-v1', 'ready', now());
INSERT INTO ar.corpus_versions (workspace_id, project_id, id, name, manifest_sha256, manifest_artifact_id, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0009',
        'M2 corpus', repeat('a', 64), '34e25150-28f3-45db-9080-0f2ead6e0003', 'draft');
INSERT INTO ar.corpus_documents (workspace_id, project_id, corpus_version_id, source_id, source_version_id)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0009',
        '34e25150-28f3-45db-9080-0f2ead6e0005', '34e25150-28f3-45db-9080-0f2ead6e0007');
UPDATE ar.corpus_versions SET status = 'frozen', frozen_at = now()
WHERE id = '34e25150-28f3-45db-9080-0f2ead6e0009';
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.corpus_documents (workspace_id, project_id, corpus_version_id, source_id, source_version_id)
        VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0009',
                '34e25150-28f3-45db-9080-0f2ead6e0006', '34e25150-28f3-45db-9080-0f2ead6e0008');
        RAISE EXCEPTION 'ingestion added a valid new document after the corpus froze';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;

SET LOCAL ROLE ar_control;
INSERT INTO ar.artifacts (workspace_id, project_id, id, kind, bucket, object_key, object_version,
                          sha256, size_bytes, media_type, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002',
        '34e25150-28f3-45db-9080-0f2ead6e0030', 'source_text', 'ar-sources', 'm2-browser/source',
        'source-version-1', repeat('1', 64), 4, 'text/plain', 'ready'),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002',
        '34e25150-28f3-45db-9080-0f2ead6e0031', 'corpus_manifest', 'ar-sources', 'm2-browser/manifest',
        'manifest-version-1', repeat('2', 64), 4, 'application/json', 'ready');
INSERT INTO ar.sources (workspace_id, project_id, id, name, kind, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002',
        '34e25150-28f3-45db-9080-0f2ead6e0032', 'Browser source', 'document', 'active');
INSERT INTO ar.source_versions (workspace_id, project_id, id, source_id, revision, raw_artifact_id,
                                parsed_artifact_id, content_sha256, parser_version, status, ready_at)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002',
        '34e25150-28f3-45db-9080-0f2ead6e0033', '34e25150-28f3-45db-9080-0f2ead6e0032', 1,
        '34e25150-28f3-45db-9080-0f2ead6e0030', '34e25150-28f3-45db-9080-0f2ead6e0030',
        repeat('1', 64), 'browser-text-v1', 'ready', now());
INSERT INTO ar.corpus_versions (workspace_id, project_id, id, name, manifest_sha256, manifest_artifact_id, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002',
        '34e25150-28f3-45db-9080-0f2ead6e0034', 'Browser corpus', repeat('2', 64),
        '34e25150-28f3-45db-9080-0f2ead6e0031', 'draft');
INSERT INTO ar.corpus_documents (workspace_id, project_id, corpus_version_id, source_id, source_version_id)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002',
        '34e25150-28f3-45db-9080-0f2ead6e0034', '34e25150-28f3-45db-9080-0f2ead6e0032',
        '34e25150-28f3-45db-9080-0f2ead6e0033');
UPDATE ar.corpus_versions SET status = 'frozen', frozen_at = now()
WHERE id = '34e25150-28f3-45db-9080-0f2ead6e0034';
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM ar.corpus_versions WHERE id = '34e25150-28f3-45db-9080-0f2ead6e0034'
                   AND status = 'frozen') THEN
        RAISE EXCEPTION 'control role could not freeze the browser corpus';
    END IF;
    UPDATE ar.corpus_versions SET status = 'retired' WHERE id = '34e25150-28f3-45db-9080-0f2ead6e0034';
    IF FOUND THEN
        RAISE EXCEPTION 'control role changed the status of a frozen corpus';
    END IF;
END $$;

DO $$ BEGIN
    BEGIN
        INSERT INTO ar.search_builds (workspace_id, project_id, purpose, corpus_version_id, build_sha256,
                                     index_name, mapping_version, embedding_model, embedding_dimension,
                                     status, document_count, ready_at)
        VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', 'knowledge',
                '34e25150-28f3-45db-9080-0f2ead6e0009', repeat('c', 64), 'ar-knowledge-m2-invalid',
                'test-v1', 'test/model', 768, 'ready', 1, now());
        RAISE EXCEPTION 'control role published a knowledge index with 768 dimensions';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
INSERT INTO ar.search_builds (workspace_id, project_id, purpose, corpus_version_id, build_sha256,
                             index_name, mapping_version, embedding_model, embedding_dimension,
                             status, document_count, ready_at)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', 'knowledge',
        '34e25150-28f3-45db-9080-0f2ead6e0009', repeat('c', 64), 'ar-knowledge-m2-test',
        'test-v1', 'test/model', 1536, 'ready', 1, now());

SET LOCAL ROLE ar_benchmark_importer;
INSERT INTO ar.datasets (workspace_id, project_id, id, name)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0010', 'M2 benchmark');
INSERT INTO ar.dataset_versions (workspace_id, project_id, id, dataset_id, corpus_version_id, revision,
                                 manifest_sha256, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0011',
        '34e25150-28f3-45db-9080-0f2ead6e0010', '34e25150-28f3-45db-9080-0f2ead6e0009', 1, repeat('c', 64), 'draft');
INSERT INTO ar.benchmark_splits (workspace_id, project_id, id, dataset_version_id, split, split_sha256, query_count)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0012',
        '34e25150-28f3-45db-9080-0f2ead6e0011', 'development', repeat('d', 64), 1),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0013',
        '34e25150-28f3-45db-9080-0f2ead6e0011', 'validation', repeat('e', 64), 1),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0014',
        '34e25150-28f3-45db-9080-0f2ead6e0011', 'holdout', repeat('f', 64), 1);
INSERT INTO vault.split_objects (workspace_id, project_id, split_id, kind, bucket, object_key,
                                 object_version, sha256, size_bytes)
SELECT b.workspace_id, b.project_id, b.id, k.kind, 'ar-benchmarks', 'm2-test/' || b.split || '/' || k.kind,
       'split-object-version-1', repeat('1', 64), 1
FROM ar.benchmark_splits b CROSS JOIN (VALUES ('queries'), ('qrels')) k(kind)
WHERE b.dataset_version_id = '34e25150-28f3-45db-9080-0f2ead6e0011'
  AND (b.split <> 'holdout' OR k.kind <> 'qrels');
DO $$ BEGIN
    BEGIN
        UPDATE ar.dataset_versions SET status = 'frozen', frozen_at = now()
        WHERE id = '34e25150-28f3-45db-9080-0f2ead6e0011';
        RAISE EXCEPTION 'dataset froze without a holdout qrels reference';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;
INSERT INTO vault.split_objects (workspace_id, project_id, split_id, kind, bucket, object_key,
                                 object_version, sha256, size_bytes)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0014',
        'qrels', 'ar-benchmarks', 'm2-test/holdout/qrels', 'split-object-version-1', repeat('2', 64), 1);
UPDATE ar.dataset_versions SET status = 'frozen', frozen_at = now()
WHERE id = '34e25150-28f3-45db-9080-0f2ead6e0011';

SET LOCAL ROLE ar_control;
DO $$ BEGIN
    BEGIN
        PERFORM 1 FROM vault.split_objects;
        RAISE EXCEPTION 'control role acquired benchmark vault read access';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
INSERT INTO ar.evaluation_protocols (workspace_id, project_id, id, dataset_version_id, name, operator_version,
                                     evaluator_version, primary_metric, direction, reporting_cutoff,
                                     minimum_gain, protocol_sha256)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0015',
        '34e25150-28f3-45db-9080-0f2ead6e0011', 'M2 evaluation', 'opensearch-bm25-v1', 'eval-v1',
        'recall_at_10', 'maximize', 10, 0, repeat('3', 64));
INSERT INTO ar.campaigns (workspace_id, project_id, id, protocol_id, objective, status, graph_version,
                          max_experiments, max_parallel_experiments, experiments_admitted)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0015', 'Evaluate lexical retrieval', 'running', 'm2-local-v1', 2, 1, 2);
INSERT INTO ar.experiments (workspace_id, project_id, campaign_id, id, kind, configuration,
                            config_schema_version, fingerprint, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0017', 'baseline', '{"retrieval_mode":"bm25","top_k":10,"b":0}',
        1, repeat('4', 64), 'evaluating');
INSERT INTO ar.experiments (workspace_id, project_id, campaign_id, id, kind, configuration, config_schema_version,
                            fingerprint, status, parent_experiment_id, operator_provenance)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0018', 'candidate', '{"retrieval_mode":"bm25","top_k":10,"b":0.75}',
        1, repeat('5', 64), 'evaluating', '34e25150-28f3-45db-9080-0f2ead6e0017',
        '{"kind":"registered_operator","operator_version":"opensearch-bm25-v1"}');
INSERT INTO ar.experiment_attempts (workspace_id, project_id, campaign_id, id, experiment_id, attempt_no,
                                    purpose, provider, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0019', '34e25150-28f3-45db-9080-0f2ead6e0017', 1,
        'development', 'local-opensearch', 'succeeded'),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0021', '34e25150-28f3-45db-9080-0f2ead6e0017', 2,
        'development', 'local-opensearch', 'failed'),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0022', '34e25150-28f3-45db-9080-0f2ead6e0018', 1,
        'confirmation', 'local-opensearch', 'succeeded'),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0025', '34e25150-28f3-45db-9080-0f2ead6e0018', 2,
        'final', 'local-opensearch', 'queued');
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.evaluations (workspace_id, project_id, campaign_id, experiment_id, attempt_id, split_id,
                                    stage, evaluation_key, evaluator_build, input_sha256, passed)
        VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
                '34e25150-28f3-45db-9080-0f2ead6e0017', '34e25150-28f3-45db-9080-0f2ead6e0019',
                '34e25150-28f3-45db-9080-0f2ead6e0012', 'development', 'unauthorized-control', 'eval-v1', repeat('6', 64), true);
        RAISE EXCEPTION 'control role wrote an official evaluation';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;

SET LOCAL ROLE ar_execution;
DO $$ BEGIN
    BEGIN
        PERFORM 1 FROM vault.split_objects;
        RAISE EXCEPTION 'execution role acquired benchmark vault read access';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        INSERT INTO ar.evaluations (workspace_id, project_id, campaign_id, experiment_id, attempt_id, split_id,
                                    stage, evaluation_key, evaluator_build, input_sha256, passed)
        VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
                '34e25150-28f3-45db-9080-0f2ead6e0017', '34e25150-28f3-45db-9080-0f2ead6e0019',
                '34e25150-28f3-45db-9080-0f2ead6e0012', 'development', 'unauthorized-execution', 'eval-v1', repeat('6', 64), true);
        RAISE EXCEPTION 'execution role wrote an official evaluation';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        INSERT INTO ar.artifacts (workspace_id, project_id, kind, bucket, object_key, object_version,
                                  sha256, size_bytes, media_type, status)
        VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002',
                'predictions', 'ar-sources', 'm2-test/unauthorized', 'predictions-version-1',
                repeat('8', 64), 1, 'application/json', 'ready');
        RAISE EXCEPTION 'execution role registered an output outside the attempt artifact bucket';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
INSERT INTO ar.artifacts (workspace_id, project_id, id, kind, bucket, object_key, object_version,
                          sha256, size_bytes, media_type, status)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0024',
        'predictions', 'ar-artifacts', 'm2-test/predictions', 'predictions-version-1',
        repeat('8', 64), 1, 'application/json', 'ready');
INSERT INTO ar.attempt_artifacts (workspace_id, project_id, campaign_id, attempt_id, artifact_id, kind)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0019', '34e25150-28f3-45db-9080-0f2ead6e0024', 'predictions');
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.attempt_artifacts (workspace_id, project_id, campaign_id, attempt_id, artifact_id, kind)
        VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
                '34e25150-28f3-45db-9080-0f2ead6e0025', '34e25150-28f3-45db-9080-0f2ead6e0024', 'predictions');
        RAISE EXCEPTION 'execution role attached a final attempt output to the ordinary artifact registry';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;

SET LOCAL ROLE ar_evaluator;
DO $$ BEGIN
    IF (SELECT count(*) FROM vault.split_objects WHERE split_id IN (
        '34e25150-28f3-45db-9080-0f2ead6e0012', '34e25150-28f3-45db-9080-0f2ead6e0013', '34e25150-28f3-45db-9080-0f2ead6e0014'
    )) <> 6 THEN
        RAISE EXCEPTION 'evaluator did not see all scoped frozen benchmark references';
    END IF;
    PERFORM set_config('app.workspace_id', '34e25150-28f3-45db-9080-0f2ead6e0099', true);
    IF EXISTS (SELECT FROM vault.split_objects) THEN
        RAISE EXCEPTION 'evaluator acquired benchmark vault access across workspaces';
    END IF;
    PERFORM set_config('app.workspace_id', '34e25150-28f3-45db-9080-0f2ead6e0001', true);
END $$;
DO $$
DECLARE
    invalid record;
BEGIN
    -- Each negative case varies one part of otherwise valid benchmark lineage.
    FOR invalid IN SELECT * FROM (VALUES
        ('34e25150-28f3-45db-9080-0f2ead6e0018'::uuid, '34e25150-28f3-45db-9080-0f2ead6e0019'::uuid,
         '34e25150-28f3-45db-9080-0f2ead6e0012'::uuid, 'development', '23503'),
        ('34e25150-28f3-45db-9080-0f2ead6e0017'::uuid, '34e25150-28f3-45db-9080-0f2ead6e0019'::uuid,
         '34e25150-28f3-45db-9080-0f2ead6e0013'::uuid, 'confirmation', '23503'),
        ('34e25150-28f3-45db-9080-0f2ead6e0017'::uuid, '34e25150-28f3-45db-9080-0f2ead6e0019'::uuid,
         '34e25150-28f3-45db-9080-0f2ead6e0014'::uuid, 'development', '23514'),
        ('34e25150-28f3-45db-9080-0f2ead6e0017'::uuid, '34e25150-28f3-45db-9080-0f2ead6e0021'::uuid,
         '34e25150-28f3-45db-9080-0f2ead6e0012'::uuid, 'development', '23514')
    ) AS cases(experiment_id, attempt_id, split_id, stage, expected_state)
    LOOP
        BEGIN
            INSERT INTO ar.evaluations (workspace_id, project_id, campaign_id, experiment_id, attempt_id, split_id,
                                        stage, evaluation_key, evaluator_build, input_sha256, passed)
            VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
                    invalid.experiment_id, invalid.attempt_id, invalid.split_id,
                    invalid.stage, 'invalid-lineage', 'eval-v1', repeat('6', 64), true);
            RAISE EXCEPTION 'official evaluation accepted invalid lineage or split';
        EXCEPTION WHEN foreign_key_violation OR check_violation THEN
            IF SQLSTATE <> invalid.expected_state THEN
                RAISE;
            END IF;
        END;
    END LOOP;
END $$;
INSERT INTO ar.evaluations (workspace_id, project_id, campaign_id, id, experiment_id, attempt_id, split_id,
                            stage, evaluation_key, evaluator_build, input_sha256, passed)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0020', '34e25150-28f3-45db-9080-0f2ead6e0017',
        '34e25150-28f3-45db-9080-0f2ead6e0019', '34e25150-28f3-45db-9080-0f2ead6e0012',
        'development', 'official-development', 'eval-v1', repeat('6', 64), true),
       (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0023', '34e25150-28f3-45db-9080-0f2ead6e0018',
        '34e25150-28f3-45db-9080-0f2ead6e0022', '34e25150-28f3-45db-9080-0f2ead6e0013',
        'confirmation', 'official-confirmation', 'eval-v1', repeat('7', 64), true);
DO $$ BEGIN
    BEGIN
        INSERT INTO ar.evaluations (workspace_id, project_id, campaign_id, experiment_id, attempt_id, split_id,
                                    stage, evaluation_key, evaluator_build, input_sha256, passed)
        SELECT workspace_id, project_id, campaign_id, experiment_id, attempt_id, split_id,
               stage, 'different-key-same-attempt', evaluator_build, input_sha256, passed
        FROM ar.evaluations WHERE id = '34e25150-28f3-45db-9080-0f2ead6e0020';
        RAISE EXCEPTION 'another official evaluation was written for the same attempt and stage';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
END $$;
DO $$
DECLARE
    bad_value double precision;
BEGIN
    FOREACH bad_value IN ARRAY ARRAY['NaN'::double precision, 'Infinity'::double precision, '-Infinity'::double precision]
    LOOP
        BEGIN
            INSERT INTO ar.metrics (workspace_id, project_id, campaign_id, evaluation_id, metric_name,
                                    value, unit, sample_count)
            VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
                    '34e25150-28f3-45db-9080-0f2ead6e0020', 'recall_at_10', bad_value, 'ratio', 1);
            RAISE EXCEPTION 'official metrics accepted a nonfinite value';
        EXCEPTION WHEN check_violation THEN NULL;
        END;
    END LOOP;
END $$;
INSERT INTO ar.metrics (workspace_id, project_id, campaign_id, evaluation_id, metric_name, value, unit, sample_count)
VALUES (ar.workspace_context(), '34e25150-28f3-45db-9080-0f2ead6e0002', '34e25150-28f3-45db-9080-0f2ead6e0016',
        '34e25150-28f3-45db-9080-0f2ead6e0020', 'recall_at_10', 1, 'ratio', 1);

SET LOCAL ROLE ar_control;
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM ar.metrics WHERE evaluation_id = '34e25150-28f3-45db-9080-0f2ead6e0020'
                   AND metric_name = 'recall_at_10' AND value = 1) THEN
        RAISE EXCEPTION 'control role did not see the scoped official score';
    END IF;
END $$;
ROLLBACK;
\echo 'M2 benchmark isolation, frozen inputs and official score checks passed'
