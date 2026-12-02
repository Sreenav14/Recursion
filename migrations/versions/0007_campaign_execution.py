"""Add budget, campaign-event and finalization records for M5 and the M6 SSE stream.

Campaigns, attempts, evaluations, jobs and tasks already exist (0003-0005).
What is genuinely missing is: budget reservations and the append-only usage
ledger (data dictionary M3, never built), the per-campaign event log the SSE
stream replays, and the M5 finalization set - sealed selection, the vault
holdout registry and final scores, and immutable published reports. This
revision also grants ar_control the two campaign counters it must maintain
transactionally (event_sequence for the event log, reserved/spent micros for
budget settlement); 0003 did not include them in its UPDATE grant.
"""

from alembic import op

revision = "0007_campaign_execution"
down_revision = "0006_knowledge"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE ar.budget_reservations (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            operation_key text NOT NULL,
            category text NOT NULL,
            reserved_amount_micros ar.usd_micros NOT NULL DEFAULT 0,
            settled_amount_micros ar.usd_micros NOT NULL DEFAULT 0,
            status text NOT NULL CHECK (status IN ('reserved', 'settled', 'released', 'uncertain')),
            rate_card_version text NOT NULL,
            usage_estimate jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(usage_estimate) = 'object'),
            created_at timestamptz NOT NULL DEFAULT now(),
            closed_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, operation_key),
            CHECK (reserved_amount_micros > 0)
        );

        CREATE TABLE ar.usage_ledger (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            reservation_id uuid NOT NULL,
            entry_key text NOT NULL,
            entry_type text NOT NULL CHECK (entry_type IN ('reserve', 'settle', 'release', 'adjust')),
            reserved_delta_micros bigint NOT NULL,
            spent_delta_micros bigint NOT NULL,
            provider_usage_id text,
            usage jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(usage) = 'object'),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, reservation_id)
                REFERENCES ar.budget_reservations (workspace_id, project_id, campaign_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, entry_key),
            CHECK ((entry_type = 'reserve' AND reserved_delta_micros > 0 AND spent_delta_micros = 0)
                OR (entry_type = 'settle' AND reserved_delta_micros <= 0 AND spent_delta_micros >= 0)
                OR (entry_type = 'release' AND reserved_delta_micros < 0 AND spent_delta_micros = 0)
                OR (entry_type = 'adjust' AND reserved_delta_micros = 0 AND spent_delta_micros <> 0))
        );

        CREATE TABLE ar.campaign_events (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            sequence bigint NOT NULL CHECK (sequence > 0),
            event_type text NOT NULL,
            schema_version integer NOT NULL CHECK (schema_version > 0),
            payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, sequence),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)
        );

        CREATE TABLE ar.finalizations (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            baseline_experiment_id uuid NOT NULL,
            candidate_experiment_id uuid NOT NULL,
            holdout_split_id uuid NOT NULL,
            selected_at timestamptz NOT NULL DEFAULT now(),
            status text NOT NULL CHECK (status IN ('sealed', 'running', 'completed', 'inconclusive')),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, baseline_experiment_id)
                REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, candidate_experiment_id)
                REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, holdout_split_id)
                REFERENCES ar.benchmark_splits (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, campaign_id),
            CHECK (baseline_experiment_id <> candidate_experiment_id)
        );

        CREATE TABLE vault.holdout_consumptions (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            finalization_id uuid NOT NULL,
            holdout_sha256 ar.sha256 NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id)
                REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id),
            UNIQUE (workspace_id, holdout_sha256),
            UNIQUE (workspace_id, project_id, campaign_id, finalization_id)
        );

        CREATE TABLE vault.final_scores (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            finalization_id uuid NOT NULL,
            experiment_id uuid NOT NULL,
            attempt_id uuid NOT NULL,
            side text NOT NULL CHECK (side IN ('baseline', 'candidate')),
            metrics jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metrics) = 'object'),
            constraints jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(constraints) = 'object'),
            passed boolean NOT NULL,
            evidence_sha256 ar.sha256 NOT NULL,
            private_object_key text NOT NULL,
            private_object_version text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id)
                REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, experiment_id, attempt_id)
                REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, experiment_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, finalization_id, side)
        );

        CREATE TABLE ar.reports (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            report_artifact_id uuid NOT NULL,
            manifest_artifact_id uuid NOT NULL,
            finalization_id uuid,
            revision integer NOT NULL CHECK (revision > 0),
            outcome text NOT NULL CHECK (outcome IN (
                'verified_improvement', 'no_verified_improvement', 'inconclusive', 'cancelled', 'failed'
            )),
            published_summary jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(published_summary) = 'object'),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, report_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, manifest_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id)
                REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, revision),
            CHECK (outcome <> 'verified_improvement' OR finalization_id IS NOT NULL)
        );

        CREATE TRIGGER reservation_identity BEFORE UPDATE ON ar.budget_reservations FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'operation_key', 'category',
            'reserved_amount_micros', 'rate_card_version', 'usage_estimate', 'created_at'
        );
        CREATE TRIGGER finalization_identity BEFORE UPDATE ON ar.finalizations FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'baseline_experiment_id',
            'candidate_experiment_id', 'holdout_split_id', 'selected_at', 'created_at'
        );

        GRANT UPDATE (event_sequence, reserved_micros, spent_micros) ON ar.campaigns TO ar_control;
        GRANT SELECT, INSERT ON ar.budget_reservations TO ar_control;
        GRANT UPDATE (settled_amount_micros, status, closed_at) ON ar.budget_reservations TO ar_control;
        GRANT SELECT, INSERT ON ar.usage_ledger TO ar_control;
        GRANT SELECT, INSERT ON ar.campaign_events TO ar_control;
        GRANT SELECT, INSERT ON ar.finalizations TO ar_control;
        GRANT UPDATE (status) ON ar.finalizations TO ar_control;
        GRANT SELECT ON ar.finalizations TO ar_evaluator;
        GRANT SELECT, INSERT ON vault.holdout_consumptions, vault.final_scores TO ar_evaluator;
        GRANT SELECT, INSERT ON ar.reports TO ar_control
    """)
    for table in (
        "ar.budget_reservations", "ar.usage_ledger", "ar.campaign_events", "ar.finalizations",
        "vault.holdout_consumptions", "vault.final_scores", "ar.reports",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_scope ON {table} "
                   "USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context())")
    for table in ("ar.usage_ledger", "ar.campaign_events", "ar.reports",
                  "vault.holdout_consumptions", "vault.final_scores"):
        op.execute(f"CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW "
                   "EXECUTE FUNCTION ar.reject_mutation()")


def downgrade() -> None:
    op.execute("""
        DROP TABLE ar.reports, vault.final_scores, vault.holdout_consumptions, ar.finalizations,
            ar.campaign_events, ar.usage_ledger, ar.budget_reservations;
        REVOKE UPDATE (event_sequence, reserved_micros, spent_micros) ON ar.campaigns FROM ar_control
    """)
