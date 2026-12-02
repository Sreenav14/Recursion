"""Store scoped development attempts and evaluator-owned official results."""

from alembic import op

revision = "0003_evaluation_records"
down_revision = "0002_benchmark_inputs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE DOMAIN ar.usd_micros AS bigint CHECK (VALUE >= 0);

        CREATE TABLE ar.campaigns (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            protocol_id uuid NOT NULL,
            created_by uuid,
            objective text NOT NULL,
            status text NOT NULL CHECK (status IN (
                'draft', 'queued', 'running', 'pausing', 'paused', 'awaiting_approval',
                'finalizing', 'cancelling', 'cancelled', 'failed', 'completed'
            )),
            outcome text CHECK (outcome IN ('verified_improvement', 'no_verified_improvement', 'inconclusive')),
            graph_thread_id uuid NOT NULL DEFAULT gen_random_uuid(),
            graph_version text NOT NULL,
            policy jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(policy) = 'object'),
            max_experiments integer NOT NULL CHECK (max_experiments > 0),
            max_parallel_experiments integer NOT NULL CHECK (max_parallel_experiments > 0),
            experiments_admitted integer NOT NULL CHECK (experiments_admitted >= 0),
            budget_limit_micros ar.usd_micros NOT NULL DEFAULT 0,
            reserved_micros ar.usd_micros NOT NULL DEFAULT 0,
            spent_micros ar.usd_micros NOT NULL DEFAULT 0,
            row_version bigint NOT NULL DEFAULT 0 CHECK (row_version >= 0),
            event_sequence bigint NOT NULL DEFAULT 0 CHECK (event_sequence >= 0),
            baseline_experiment_id uuid,
            best_experiment_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, protocol_id)
                REFERENCES ar.evaluation_protocols (workspace_id, project_id, id),
            UNIQUE (graph_thread_id),
            CHECK (experiments_admitted <= max_experiments),
            CHECK (max_parallel_experiments <= max_experiments),
            CHECK ((status = 'completed') = (outcome IS NOT NULL))
        );

        CREATE TABLE ar.experiments (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            parent_experiment_id uuid,
            kind text NOT NULL CHECK (kind IN ('baseline', 'candidate')),
            operator_provenance jsonb,
            configuration jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(configuration) = 'object'),
            config_schema_version integer NOT NULL CHECK (config_schema_version > 0),
            fingerprint ar.sha256 NOT NULL,
            status text NOT NULL CHECK (status IN (
                'proposed', 'validated', 'queued', 'executing', 'evaluating',
                'eligible', 'rejected', 'confirmed', 'failed', 'cancelled'
            )),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            failure_code text,
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, parent_experiment_id)
                REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, fingerprint),
            CHECK ((kind = 'baseline' AND parent_experiment_id IS NULL AND operator_provenance IS NULL)
                OR (kind = 'candidate' AND parent_experiment_id IS NOT NULL AND operator_provenance IS NOT NULL
                    AND jsonb_typeof(operator_provenance) = 'object'
                    AND COALESCE(operator_provenance->>'kind', '') = 'registered_operator'
                    AND jsonb_typeof(operator_provenance->'operator_version') = 'string'
                    AND btrim(COALESCE(operator_provenance->>'operator_version', '')) <> '')),
            CHECK (parent_experiment_id IS NULL OR parent_experiment_id <> id)
        );
        CREATE UNIQUE INDEX one_baseline_per_campaign ON ar.experiments (workspace_id, project_id, campaign_id)
            WHERE kind = 'baseline';
        ALTER TABLE ar.campaigns ADD CONSTRAINT campaign_baseline_fk
            FOREIGN KEY (workspace_id, project_id, id, baseline_experiment_id)
            REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id);
        ALTER TABLE ar.campaigns ADD CONSTRAINT campaign_best_fk
            FOREIGN KEY (workspace_id, project_id, id, best_experiment_id)
            REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id);

        CREATE TABLE ar.experiment_attempts (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            experiment_id uuid NOT NULL,
            attempt_no integer NOT NULL CHECK (attempt_no > 0),
            purpose text NOT NULL CHECK (purpose IN ('development', 'validation', 'confirmation', 'final')),
            operation_id uuid NOT NULL DEFAULT gen_random_uuid(),
            seed bigint,
            provider text NOT NULL,
            provider_run_id text,
            environment jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(environment) = 'object'),
            resource_usage jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(resource_usage) = 'object'),
            manifest_artifact_id uuid,
            status text NOT NULL CHECK (status IN (
                'queued', 'running', 'succeeded', 'failed', 'timed_out', 'cancelling', 'cancelled', 'uncertain'
            )),
            created_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            finished_at timestamptz,
            failure_code text,
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, experiment_id)
                REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, manifest_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, experiment_id, attempt_no),
            UNIQUE (workspace_id, project_id, campaign_id, experiment_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, experiment_id, id, purpose),
            UNIQUE (operation_id),
            CHECK (purpose <> 'final' OR manifest_artifact_id IS NULL)
        );

        CREATE TABLE ar.evaluations (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            experiment_id uuid NOT NULL,
            attempt_id uuid NOT NULL,
            split_id uuid NOT NULL,
            stage text NOT NULL CHECK (stage IN ('development', 'validation', 'confirmation')),
            evaluation_key text NOT NULL CHECK (btrim(evaluation_key) <> ''),
            evaluator_build text NOT NULL CHECK (btrim(evaluator_build) <> ''),
            input_sha256 ar.sha256 NOT NULL,
            passed boolean NOT NULL,
            constraint_results jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(constraint_results) = 'object'),
            details_artifact_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, experiment_id, attempt_id, stage)
                REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, experiment_id, id, purpose),
            FOREIGN KEY (workspace_id, project_id, split_id) REFERENCES ar.benchmark_splits (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, details_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, evaluation_key),
            UNIQUE (workspace_id, project_id, campaign_id, attempt_id, stage)
        );

        CREATE TABLE ar.metrics (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            evaluation_id uuid NOT NULL,
            metric_name text NOT NULL CHECK (btrim(metric_name) <> ''),
            value ar.finite_number NOT NULL,
            unit text NOT NULL CHECK (btrim(unit) <> ''),
            sample_count integer CHECK (sample_count > 0),
            lower_ci ar.finite_number,
            upper_ci ar.finite_number,
            PRIMARY KEY (workspace_id, project_id, campaign_id, evaluation_id, metric_name),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, evaluation_id)
                REFERENCES ar.evaluations (workspace_id, project_id, campaign_id, id),
            CHECK ((lower_ci IS NULL AND upper_ci IS NULL)
                OR (lower_ci IS NOT NULL AND upper_ci IS NOT NULL AND lower_ci <= upper_ci))
        );

        CREATE TABLE ar.attempt_artifacts (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            attempt_id uuid NOT NULL,
            artifact_id uuid NOT NULL,
            kind text NOT NULL CHECK (btrim(kind) <> ''),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, attempt_id, artifact_id, kind),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id)
                REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)
        );

        CREATE FUNCTION ar.check_candidate_operator() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM ar.campaigns AS campaign
                JOIN ar.evaluation_protocols AS protocol
                  ON (protocol.workspace_id, protocol.project_id, protocol.id)
                    = (campaign.workspace_id, campaign.project_id, campaign.protocol_id)
                WHERE (campaign.workspace_id, campaign.project_id, campaign.id)
                    = (NEW.workspace_id, NEW.project_id, NEW.campaign_id)
                  AND protocol.operator_version = NEW.operator_provenance->>'operator_version'
            ) THEN
                RAISE EXCEPTION 'candidate operator version must match the protocol' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER candidate_operator BEFORE INSERT ON ar.experiments FOR EACH ROW
            WHEN (NEW.kind = 'candidate') EXECUTE FUNCTION ar.check_candidate_operator();

        CREATE FUNCTION ar.check_official_evaluation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM ar.experiment_attempts AS attempt
                WHERE (attempt.workspace_id, attempt.project_id, attempt.campaign_id, attempt.id)
                    = (NEW.workspace_id, NEW.project_id, NEW.campaign_id, NEW.attempt_id)
                  AND attempt.status <> 'succeeded'
            ) THEN
                RAISE EXCEPTION 'official evaluation requires a succeeded attempt' USING ERRCODE = '23514';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM ar.campaigns AS campaign
                JOIN ar.evaluation_protocols AS protocol
                  ON (protocol.workspace_id, protocol.project_id, protocol.id)
                    = (campaign.workspace_id, campaign.project_id, campaign.protocol_id)
                JOIN ar.benchmark_splits AS benchmark
                  ON (benchmark.workspace_id, benchmark.project_id, benchmark.dataset_version_id)
                    = (protocol.workspace_id, protocol.project_id, protocol.dataset_version_id)
                WHERE (campaign.workspace_id, campaign.project_id, campaign.id)
                    = (NEW.workspace_id, NEW.project_id, NEW.campaign_id)
                  AND benchmark.id = NEW.split_id
                  AND benchmark.split = CASE WHEN NEW.stage = 'confirmation' THEN 'validation' ELSE NEW.stage END
            ) THEN
                RAISE EXCEPTION 'evaluation split must match the protocol and stage' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER official_evaluation BEFORE INSERT ON ar.evaluations FOR EACH ROW
            EXECUTE FUNCTION ar.check_official_evaluation();

        CREATE FUNCTION ar.check_attempt_artifact() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM ar.experiment_attempts AS attempt
                WHERE (attempt.workspace_id, attempt.project_id, attempt.campaign_id, attempt.id)
                    = (NEW.workspace_id, NEW.project_id, NEW.campaign_id, NEW.attempt_id)
                  AND attempt.purpose = 'final'
            ) THEN
                RAISE EXCEPTION 'final attempt artifacts belong in the vault' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER attempt_artifact_scope BEFORE INSERT ON ar.attempt_artifacts FOR EACH ROW
            EXECUTE FUNCTION ar.check_attempt_artifact();

        CREATE TRIGGER campaign_identity BEFORE UPDATE ON ar.campaigns FOR EACH ROW
            EXECUTE FUNCTION ar.protect_columns(
                'workspace_id', 'project_id', 'id', 'protocol_id', 'created_by', 'objective',
                'graph_thread_id', 'graph_version', 'policy'
            );
        CREATE TRIGGER experiment_identity BEFORE UPDATE ON ar.experiments FOR EACH ROW
            EXECUTE FUNCTION ar.protect_columns(
                'workspace_id', 'project_id', 'campaign_id', 'id', 'parent_experiment_id', 'kind',
                'operator_provenance', 'configuration', 'config_schema_version', 'fingerprint'
            );
        CREATE TRIGGER attempt_identity BEFORE UPDATE ON ar.experiment_attempts FOR EACH ROW
            EXECUTE FUNCTION ar.protect_columns(
                'workspace_id', 'project_id', 'campaign_id', 'id', 'experiment_id',
                'attempt_no', 'purpose', 'operation_id', 'seed', 'provider'
            );
        CREATE TRIGGER succeeded_attempt_identity BEFORE UPDATE ON ar.experiment_attempts FOR EACH ROW
            WHEN (OLD.status = 'succeeded') EXECUTE FUNCTION ar.protect_columns(
                'status', 'provider_run_id', 'environment', 'resource_usage', 'manifest_artifact_id',
                'started_at', 'finished_at', 'failure_code'
            );
        CREATE TRIGGER immutable_evaluations BEFORE UPDATE OR DELETE ON ar.evaluations FOR EACH ROW
            EXECUTE FUNCTION ar.reject_mutation();
        CREATE TRIGGER immutable_metrics BEFORE UPDATE OR DELETE ON ar.metrics FOR EACH ROW
            EXECUTE FUNCTION ar.reject_mutation();

        CREATE INDEX experiments_by_status ON ar.experiments (workspace_id, project_id, campaign_id, status, created_at);
        CREATE INDEX evaluations_by_experiment
            ON ar.evaluations (workspace_id, project_id, campaign_id, experiment_id, stage, created_at)
    """)

    for table in ("campaigns", "experiments", "experiment_attempts", "evaluations", "metrics", "attempt_artifacts"):
        op.execute(f"ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_scope ON ar.{table} "
            "USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context())"
        )

    op.execute("""
        GRANT USAGE ON SCHEMA ar TO ar_execution;
        GRANT SELECT ON ar.campaigns, ar.experiments, ar.experiment_attempts, ar.attempt_artifacts
            TO ar_control, ar_evaluator, ar_execution;
        GRANT SELECT ON ar.evaluations, ar.metrics TO ar_control, ar_evaluator;
        GRANT SELECT ON ar.artifacts TO ar_evaluator;
        GRANT SELECT ON ar.projects, ar.sources, ar.source_versions, ar.artifacts,
            ar.corpus_versions, ar.corpus_documents TO ar_execution;
        GRANT INSERT ON ar.campaigns, ar.experiments, ar.experiment_attempts TO ar_control;
        GRANT UPDATE (status, outcome, experiments_admitted, row_version,
            baseline_experiment_id, best_experiment_id, updated_at, finished_at) ON ar.campaigns TO ar_control;
        GRANT UPDATE (status, failure_code, updated_at) ON ar.experiments TO ar_control;
        GRANT UPDATE (status, provider_run_id, environment, resource_usage,
            manifest_artifact_id, started_at, finished_at, failure_code) ON ar.experiment_attempts TO ar_control;
        GRANT INSERT ON ar.evaluations, ar.metrics TO ar_evaluator;
        GRANT INSERT ON ar.artifacts, ar.attempt_artifacts TO ar_execution;
        CREATE POLICY execution_artifact_insert ON ar.artifacts AS RESTRICTIVE FOR INSERT TO ar_execution
            WITH CHECK (bucket = 'ar-artifacts')
    """)


def downgrade() -> None:
    op.execute("""
        DROP POLICY execution_artifact_insert ON ar.artifacts;
        REVOKE SELECT, INSERT ON ar.artifacts FROM ar_execution;
        REVOKE SELECT ON ar.artifacts FROM ar_evaluator;
        REVOKE SELECT ON ar.projects, ar.sources, ar.source_versions, ar.corpus_versions, ar.corpus_documents
            FROM ar_execution;
        REVOKE USAGE ON SCHEMA ar FROM ar_execution;
        ALTER TABLE ar.campaigns DROP CONSTRAINT campaign_baseline_fk, DROP CONSTRAINT campaign_best_fk;
        DROP TABLE ar.attempt_artifacts, ar.metrics, ar.evaluations, ar.experiment_attempts, ar.experiments, ar.campaigns;
        DROP FUNCTION ar.check_attempt_artifact(), ar.check_official_evaluation(), ar.check_candidate_operator();
        DROP DOMAIN ar.usd_micros
    """)
