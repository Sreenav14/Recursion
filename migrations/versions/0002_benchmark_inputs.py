"""Frozen corpus, benchmark references, and immutable protocols for M2."""

from alembic import op

revision = "0002_benchmark_inputs"
down_revision = "0001_storage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE SCHEMA vault;
        REVOKE ALL ON SCHEMA vault FROM PUBLIC;
        CREATE DOMAIN ar.finite_number AS double precision
            CHECK (VALUE > '-Infinity'::float8 AND VALUE < 'Infinity'::float8);

        CREATE TABLE ar.corpus_versions (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            name text NOT NULL,
            manifest_sha256 ar.sha256 NOT NULL,
            manifest_artifact_id uuid NOT NULL,
            status text NOT NULL CHECK (status IN ('draft', 'frozen', 'retired')),
            created_at timestamptz NOT NULL DEFAULT now(),
            frozen_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, manifest_artifact_id)
                REFERENCES ar.artifacts (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, manifest_sha256),
            CHECK ((status = 'draft') = (frozen_at IS NULL))
        );

        CREATE TABLE ar.corpus_documents (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            corpus_version_id uuid NOT NULL,
            source_id uuid NOT NULL,
            source_version_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, corpus_version_id, source_id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, corpus_version_id)
                REFERENCES ar.corpus_versions (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, source_id, source_version_id)
                REFERENCES ar.source_versions (workspace_id, project_id, source_id, id)
        );

        CREATE TABLE ar.datasets (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            name text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)
        );

        CREATE TABLE ar.dataset_versions (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            dataset_id uuid NOT NULL,
            corpus_version_id uuid NOT NULL,
            revision integer NOT NULL CHECK (revision > 0),
            manifest_sha256 ar.sha256 NOT NULL,
            status text NOT NULL CHECK (status IN ('draft', 'frozen', 'retired')),
            created_at timestamptz NOT NULL DEFAULT now(),
            frozen_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, dataset_id) REFERENCES ar.datasets (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, corpus_version_id)
                REFERENCES ar.corpus_versions (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, dataset_id, revision),
            CHECK ((status = 'draft') = (frozen_at IS NULL))
        );

        CREATE TABLE ar.benchmark_splits (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            dataset_version_id uuid NOT NULL,
            split text NOT NULL CHECK (split IN ('development', 'validation', 'holdout')),
            split_sha256 ar.sha256 NOT NULL,
            query_count integer NOT NULL CHECK (query_count > 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, dataset_version_id)
                REFERENCES ar.dataset_versions (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, dataset_version_id, split)
        );

        CREATE TABLE vault.split_objects (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            split_id uuid NOT NULL,
            kind text NOT NULL CHECK (kind IN ('queries', 'qrels')),
            bucket text NOT NULL CHECK (bucket = 'ar-benchmarks'),
            object_key text NOT NULL CHECK (btrim(object_key) <> ''),
            object_version text NOT NULL CHECK (btrim(object_version) NOT IN ('', 'null')),
            sha256 ar.sha256 NOT NULL,
            size_bytes bigint NOT NULL CHECK (size_bytes > 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, split_id) REFERENCES ar.benchmark_splits (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, split_id, kind),
            UNIQUE (bucket, object_key, object_version)
        );

        CREATE TABLE ar.evaluation_protocols (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            dataset_version_id uuid NOT NULL,
            name text NOT NULL,
            operator_version text NOT NULL,
            evaluator_version text NOT NULL,
            primary_metric text NOT NULL,
            direction text NOT NULL CHECK (direction IN ('minimize', 'maximize')),
            reporting_cutoff integer NOT NULL CHECK (reporting_cutoff = 10),
            minimum_gain ar.finite_number NOT NULL CHECK (minimum_gain >= 0),
            constraints jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(constraints) = 'object'),
            measurement_policy jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(measurement_policy) = 'object'),
            protocol_sha256 ar.sha256 NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, dataset_version_id)
                REFERENCES ar.dataset_versions (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, protocol_sha256)
        );

        CREATE FUNCTION ar.reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'record is immutable';
        END;
        $$;

        CREATE FUNCTION ar.check_benchmark_version_lifecycle() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'draft' THEN
                    RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'benchmark input versions must start as drafts';
                END IF;
                RETURN NEW;
            END IF;

            IF OLD.status = 'draft' AND NEW.status = 'frozen' THEN
                IF TG_TABLE_NAME = 'corpus_versions' THEN
                    IF NOT EXISTS (
                        SELECT FROM ar.artifacts AS artifact
                        WHERE (artifact.workspace_id, artifact.project_id, artifact.id) =
                            (NEW.workspace_id, NEW.project_id, NEW.manifest_artifact_id)
                            AND artifact.status = 'ready' AND artifact.sha256 = NEW.manifest_sha256
                    ) OR NOT EXISTS (
                        SELECT FROM ar.corpus_documents AS document
                        WHERE (document.workspace_id, document.project_id, document.corpus_version_id) =
                            (NEW.workspace_id, NEW.project_id, NEW.id)
                    ) THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'corpus requires a matching ready manifest and documents';
                    END IF;
                ELSE
                    IF NOT EXISTS (
                        SELECT FROM ar.corpus_versions AS corpus
                        WHERE (corpus.workspace_id, corpus.project_id, corpus.id) =
                            (NEW.workspace_id, NEW.project_id, NEW.corpus_version_id)
                            AND corpus.status = 'frozen'
                    ) OR 3 <> (
                        SELECT count(*) FROM ar.benchmark_splits AS split
                        WHERE (split.workspace_id, split.project_id, split.dataset_version_id) =
                            (NEW.workspace_id, NEW.project_id, NEW.id)
                            AND 2 = (
                                SELECT count(*) FROM vault.split_objects AS obj
                                WHERE (obj.workspace_id, obj.project_id, obj.split_id) =
                                    (split.workspace_id, split.project_id, split.id)
                            )
                    ) THEN
                        RAISE EXCEPTION USING ERRCODE = '23514',
                            MESSAGE = 'dataset requires a frozen corpus and both objects for each split';
                    END IF;
                END IF;
            ELSIF (OLD.status, NEW.status) NOT IN (
                ('draft', 'draft'), ('frozen', 'frozen'), ('frozen', 'retired'), ('retired', 'retired')
            ) OR NEW.frozen_at IS DISTINCT FROM OLD.frozen_at THEN
                RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'invalid benchmark input lifecycle change';
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE TRIGGER corpus_identity BEFORE UPDATE ON ar.corpus_versions FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'id', 'name', 'manifest_sha256', 'manifest_artifact_id', 'created_at'
        );
        CREATE TRIGGER dataset_identity BEFORE UPDATE ON ar.dataset_versions FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'id', 'dataset_id', 'corpus_version_id', 'revision', 'manifest_sha256', 'created_at'
        );
        CREATE TRIGGER corpus_lifecycle BEFORE INSERT OR UPDATE ON ar.corpus_versions FOR EACH ROW
        EXECUTE FUNCTION ar.check_benchmark_version_lifecycle();
        CREATE TRIGGER dataset_lifecycle BEFORE INSERT OR UPDATE ON ar.dataset_versions FOR EACH ROW
        EXECUTE FUNCTION ar.check_benchmark_version_lifecycle();

        CREATE FUNCTION ar.check_benchmark_input_insert() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE dataset_version uuid;
        BEGIN
            -- Updating the parent tuple conflicts with freezing at both Read Committed and Repeatable Read.
            IF TG_TABLE_NAME = 'corpus_documents' THEN
                UPDATE ar.corpus_versions SET status = 'draft'
                WHERE (workspace_id, project_id, id) = (NEW.workspace_id, NEW.project_id, NEW.corpus_version_id)
                    AND status = 'draft';
                IF NOT FOUND THEN
                    RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'documents require a draft corpus';
                END IF;
                IF NOT EXISTS (
                    SELECT FROM ar.source_versions AS source
                    WHERE (source.workspace_id, source.project_id, source.source_id, source.id) =
                        (NEW.workspace_id, NEW.project_id, NEW.source_id, NEW.source_version_id)
                        AND source.status = 'ready'
                ) THEN
                    RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'corpus documents require ready source versions';
                END IF;
            ELSE
                IF TG_TABLE_NAME = 'benchmark_splits' THEN
                    dataset_version := NEW.dataset_version_id;
                ELSE
                    SELECT split.dataset_version_id INTO dataset_version FROM ar.benchmark_splits AS split
                    WHERE (split.workspace_id, split.project_id, split.id) = (NEW.workspace_id, NEW.project_id, NEW.split_id);
                END IF;
                UPDATE ar.dataset_versions SET status = 'draft'
                WHERE (workspace_id, project_id, id) = (NEW.workspace_id, NEW.project_id, dataset_version)
                    AND status = 'draft';
                IF NOT FOUND THEN
                    RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'splits and objects require a draft dataset';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE FUNCTION ar.check_evaluation_protocol_inputs() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT FROM ar.dataset_versions AS dataset
                JOIN ar.corpus_versions AS corpus ON (corpus.workspace_id, corpus.project_id, corpus.id) =
                    (dataset.workspace_id, dataset.project_id, dataset.corpus_version_id)
                WHERE (dataset.workspace_id, dataset.project_id, dataset.id) =
                    (NEW.workspace_id, NEW.project_id, NEW.dataset_version_id)
                    AND dataset.status = 'frozen' AND corpus.status = 'frozen'
            ) THEN
                RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'protocol requires a frozen corpus and dataset';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER protocol_inputs BEFORE INSERT ON ar.evaluation_protocols FOR EACH ROW
        EXECUTE FUNCTION ar.check_evaluation_protocol_inputs();

        GRANT USAGE ON SCHEMA ar TO ar_evaluator, ar_benchmark_importer;
        GRANT USAGE ON SCHEMA vault TO ar_evaluator, ar_benchmark_importer;
        GRANT SELECT ON ar.corpus_versions, ar.corpus_documents, ar.datasets, ar.dataset_versions,
            ar.benchmark_splits, ar.evaluation_protocols TO ar_control, ar_evaluator;
        GRANT INSERT ON ar.evaluation_protocols TO ar_control;
        GRANT SELECT, INSERT ON ar.corpus_versions, ar.corpus_documents TO ar_ingestion;
        GRANT UPDATE (status, frozen_at) ON ar.corpus_versions TO ar_ingestion;
        GRANT SELECT ON ar.corpus_versions TO ar_benchmark_importer;
        GRANT SELECT, INSERT ON ar.datasets, ar.dataset_versions, ar.benchmark_splits TO ar_benchmark_importer;
        GRANT UPDATE (status, frozen_at) ON ar.dataset_versions TO ar_benchmark_importer;
        GRANT SELECT, INSERT ON vault.split_objects TO ar_benchmark_importer;
        GRANT SELECT ON vault.split_objects TO ar_evaluator
    """)
    for table in (
        "ar.corpus_versions", "ar.corpus_documents", "ar.datasets", "ar.dataset_versions",
        "ar.benchmark_splits", "vault.split_objects", "ar.evaluation_protocols",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_scope ON {table} "
                   "USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context())")

    for table in ("ar.corpus_documents", "ar.benchmark_splits", "vault.split_objects"):
        op.execute(f"CREATE TRIGGER draft_parent BEFORE INSERT ON {table} FOR EACH ROW "
                   "EXECUTE FUNCTION ar.check_benchmark_input_insert()")
    for table in ("ar.corpus_documents", "ar.benchmark_splits", "vault.split_objects", "ar.evaluation_protocols"):
        op.execute(f"CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW "
                   "EXECUTE FUNCTION ar.reject_mutation()")


def downgrade() -> None:
    op.execute("""
        DROP TABLE ar.evaluation_protocols, vault.split_objects, ar.benchmark_splits,
            ar.dataset_versions, ar.datasets, ar.corpus_documents, ar.corpus_versions;
        DROP FUNCTION ar.check_evaluation_protocol_inputs(), ar.check_benchmark_input_insert(),
            ar.check_benchmark_version_lifecycle(), ar.reject_mutation();
        DROP DOMAIN ar.finite_number;
        DROP SCHEMA vault;
        REVOKE USAGE ON SCHEMA ar FROM ar_evaluator, ar_benchmark_importer
    """)
