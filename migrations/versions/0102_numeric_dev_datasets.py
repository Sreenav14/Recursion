"""Permit typed, development-only numeric datasets beside retrieval benchmarks."""
from alembic import op

revision = "0102_numeric_dev_datasets"
down_revision = "0101_python_evaluation_package"
branch_labels = None
depends_on = None

_REUSE_SIGNATURE = "ar.reusable_python_evaluation_package(uuid,uuid,uuid,text)"
_REUSE_CONDITION = "AND i.plan->>'objective'=target.plan->>'objective'"
_REUSE_PINNED = _REUSE_CONDITION + """
              AND (target.plan->'development_dataset' IS NULL OR (
                    old.draft->'profile'->>'dataset_id',
                    old.draft->'profile'->>'dataset_version_id',
                    old.draft->'profile'->>'dataset_manifest_sha256'
                  ) = (
                    target.plan->'development_dataset'->>'dataset_id',
                    target.plan->'development_dataset'->>'version_id',
                    target.plan->'development_dataset'->>'manifest_sha256'
                  ))"""

_PATCHES = (
    (_REUSE_SIGNATURE, _REUSE_CONDITION, _REUSE_PINNED),
    ("ar.check_benchmark_version_lifecycle()", """                ELSE
                    IF NOT EXISTS (
                        SELECT FROM ar.corpus_versions AS corpus""", """                ELSIF NEW.input_kind = 'numeric_development' THEN
                    IF 1 <> (
                        SELECT count(*) FROM ar.benchmark_splits AS split
                        WHERE (split.workspace_id, split.project_id, split.dataset_version_id) =
                            (NEW.workspace_id, NEW.project_id, NEW.id)
                    ) OR NOT EXISTS (
                        SELECT FROM ar.benchmark_splits AS split
                        JOIN vault.split_objects AS obj
                          ON (obj.workspace_id, obj.project_id, obj.split_id) =
                             (split.workspace_id, split.project_id, split.id)
                        WHERE (split.workspace_id, split.project_id, split.dataset_version_id) =
                              (NEW.workspace_id, NEW.project_id, NEW.id)
                          AND split.split = 'development' AND obj.kind = 'qrels'
                          AND obj.sha256 = split.split_sha256
                          AND obj.object_key = concat(
                              'research-development-cases/', split.workspace_id, '/',
                              split.project_id, '/', split.id, '/', obj.sha256)
                          AND NOT EXISTS (
                              SELECT FROM vault.split_objects AS extra
                              WHERE (extra.workspace_id, extra.project_id, extra.split_id) =
                                    (split.workspace_id, split.project_id, split.id)
                                AND extra.kind <> 'qrels'
                          )
                    ) THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'numeric data requires one exact versioned development case object';
                    END IF;
                ELSE
                    IF NOT EXISTS (
                        SELECT FROM ar.corpus_versions AS corpus"""),
    ("ar.execution_profile_inputs_live(ar.execution_profiles)", """JOIN ar.corpus_versions corpus""", """LEFT JOIN ar.corpus_versions corpus"""),
    ("ar.execution_profile_inputs_live(ar.execution_profiles)", """AND dataset.status='frozen' AND corpus.status='frozen'""", """AND dataset.status='frozen'
                        AND ((dataset.input_kind='retrieval' AND corpus.status='frozen')
                            OR (dataset.input_kind='numeric_development' AND dataset.corpus_version_id IS NULL))"""),
)

def _rewrite(signature, old, new):
    # Retain the existing function owner, permissions, and other checks.
    before = "$before$" + old + "$before$"
    after = "$after$" + new + "$after$"
    op.execute(f"""
        DO $rewrite$
        DECLARE
            definition text := replace(pg_get_functiondef('{signature}'::regprocedure), chr(13)||chr(10), chr(10));
            original text := replace({before}, chr(13)||chr(10), chr(10));
        BEGIN
            IF length(definition) - length(replace(definition, original, '')) <> length(original) THEN
                RAISE EXCEPTION 'unexpected predecessor while changing {signature}';
            END IF;
            EXECUTE replace(definition, original, replace({after}, chr(13)||chr(10), chr(10)));
        END;
        $rewrite$;
    """)


def _identity(extra):
    op.execute(f"""
        DROP TRIGGER dataset_identity ON ar.dataset_versions;
        CREATE TRIGGER dataset_identity BEFORE UPDATE ON ar.dataset_versions FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns('workspace_id', 'project_id', 'id', 'dataset_id',
            'corpus_version_id', 'revision', 'manifest_sha256', 'created_at'{extra});
    """)


_STAGING_BUCKETS = "'ar-artifacts','ar-reports','ar-holdout-queries','ar-final-evidence','ar-benchmarks','opensearch'"
_IMPORTER_STAGING = """workspace_id = ar.workspace_context() AND (
    bucket = 'ar-benchmarks' OR (bucket = 'ar-sources' AND object_key LIKE
        'research-features/' || workspace_id || '/' || project_id || '/%')
)"""


def _staging(buckets, importer):
    op.execute(f"""
        ALTER TABLE ar.staged_assets DROP CONSTRAINT staged_assets_bucket_check;
        ALTER TABLE ar.staged_assets ADD CONSTRAINT staged_assets_bucket_check CHECK (bucket IN ({buckets}));
        ALTER POLICY importer_staging ON ar.staged_assets USING ({importer}) WITH CHECK ({importer});
    """)


def upgrade():
    op.execute("""
        ALTER TABLE ar.dataset_versions
            ADD COLUMN input_kind text NOT NULL DEFAULT 'retrieval',
            ADD COLUMN development_source jsonb,
            ALTER COLUMN corpus_version_id DROP NOT NULL,
            ADD CONSTRAINT dataset_input_kind_corpus CHECK (
                (input_kind = 'retrieval' AND corpus_version_id IS NOT NULL)
                OR (input_kind = 'numeric_development' AND corpus_version_id IS NULL
                    AND development_source IS NOT NULL AND jsonb_typeof(development_source)='object'
                    AND octet_length(development_source::text) <= 1100)
            );
    """)
    op.execute("""
        ALTER TABLE ar.benchmark_imports
            ALTER COLUMN corpus_id DROP NOT NULL,
            ADD COLUMN numeric_spec jsonb,
            ADD CONSTRAINT benchmark_import_input_kind CHECK (
                (corpus_id IS NOT NULL AND numeric_spec IS NULL) OR
                (corpus_id IS NULL AND numeric_spec IS NOT NULL AND jsonb_typeof(numeric_spec)='object'
                 AND octet_length(numeric_spec::text) <= 800)
            );
        GRANT INSERT (numeric_spec) ON ar.benchmark_imports TO ar_control;
    """)
    op.execute("""
        ALTER TABLE ar.worker_health DROP CONSTRAINT worker_health_capability_check;
        ALTER TABLE ar.worker_health ADD CONSTRAINT worker_health_capability_check
            CHECK (capability IN ('ranking','research','knowledge','evaluation','import','reports','objective_review','objective_model','numeric_import'));
        ALTER POLICY importer_health ON ar.worker_health
            USING (capability IN ('import','numeric_import')) WITH CHECK (capability IN ('import','numeric_import'));
    """)
    _staging(_STAGING_BUCKETS + ",'ar-sources'", _IMPORTER_STAGING)
    _identity(", 'input_kind', 'development_source'")
    for signature, before, after in _PATCHES:
        _rewrite(signature, before, after)


def downgrade():
    # Abort rather than erasing numeric records already accepted on this revision.
    op.execute("ALTER TABLE ar.dataset_versions ALTER COLUMN corpus_version_id SET NOT NULL")
    op.execute("""
        ALTER TABLE ar.benchmark_imports ALTER COLUMN corpus_id SET NOT NULL;
        ALTER TABLE ar.benchmark_imports DROP CONSTRAINT benchmark_import_input_kind, DROP COLUMN numeric_spec;
    """)
    for signature, before, after in reversed(_PATCHES):
        _rewrite(signature, after, before)
    op.execute("""
        ALTER TABLE ar.worker_health NO FORCE ROW LEVEL SECURITY;
        DELETE FROM ar.worker_health WHERE capability='numeric_import';
        ALTER TABLE ar.worker_health FORCE ROW LEVEL SECURITY;
        ALTER POLICY importer_health ON ar.worker_health USING (capability='import') WITH CHECK (capability='import');
        ALTER TABLE ar.worker_health DROP CONSTRAINT worker_health_capability_check;
        ALTER TABLE ar.worker_health ADD CONSTRAINT worker_health_capability_check
            CHECK (capability IN ('ranking','research','knowledge','evaluation','import','reports','objective_review','objective_model'));
    """)
    _staging(_STAGING_BUCKETS, "workspace_id = ar.workspace_context() AND bucket = 'ar-benchmarks'")
    _identity("")
    op.execute("ALTER TABLE ar.dataset_versions DROP CONSTRAINT dataset_input_kind_corpus, DROP COLUMN input_kind, DROP COLUMN development_source")
