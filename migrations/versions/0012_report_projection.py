"""Expose scoped aggregate confirmation evidence to the report publisher."""

from alembic import op

revision = "0012_report_projection"
down_revision = "0011_confirmation_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION ar.confirmation_report_inputs(w uuid, p uuid, c uuid)
        RETURNS TABLE(finalization_id uuid, row_version bigint, protocol_id uuid,
                      dataset_version_id uuid, minimum_gain double precision, spent_micros bigint,
                      baseline_recall double precision, candidate_recall double precision,
                      baseline_config jsonb, candidate_config jsonb)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT f.id, campaign.row_version, protocol.id, protocol.dataset_version_id,
                   protocol.minimum_gain::double precision, campaign.spent_micros::bigint,
                   (base.metrics->>'recall_at_10')::double precision,
                   (winner.metrics->>'recall_at_10')::double precision,
                   baseline.configuration, candidate.configuration
            FROM ar.campaigns campaign
            JOIN ar.evaluation_protocols protocol
              ON (protocol.workspace_id, protocol.project_id, protocol.id) =
                 (campaign.workspace_id, campaign.project_id, campaign.protocol_id)
            JOIN ar.finalizations f
              ON (f.workspace_id, f.project_id, f.campaign_id) =
                 (campaign.workspace_id, campaign.project_id, campaign.id)
            JOIN vault.holdout_consumptions used
              ON (used.workspace_id, used.project_id, used.campaign_id, used.finalization_id) =
                 (f.workspace_id, f.project_id, f.campaign_id, f.id)
            JOIN ar.experiments baseline ON (baseline.workspace_id, baseline.project_id, baseline.campaign_id, baseline.id) =
                (f.workspace_id, f.project_id, f.campaign_id, f.baseline_experiment_id)
            JOIN ar.experiments candidate ON (candidate.workspace_id, candidate.project_id, candidate.campaign_id, candidate.id) =
                (f.workspace_id, f.project_id, f.campaign_id, f.candidate_experiment_id)
            JOIN vault.final_scores base ON (base.workspace_id, base.project_id, base.campaign_id, base.finalization_id, base.experiment_id)
                = (f.workspace_id, f.project_id, f.campaign_id, f.id, baseline.id) AND base.side = 'baseline'
            JOIN vault.final_scores winner ON (winner.workspace_id, winner.project_id, winner.campaign_id, winner.finalization_id, winner.experiment_id)
                = (f.workspace_id, f.project_id, f.campaign_id, f.id, candidate.id) AND winner.side = 'candidate'
            WHERE (campaign.workspace_id, campaign.project_id, campaign.id) = (w, p, c)
              AND w = ar.workspace_context() AND campaign.status = 'finalizing'
              AND f.status IN ('sealed', 'running') AND used.input_sha256 IS NOT NULL
              AND campaign.baseline_experiment_id = baseline.id AND campaign.best_experiment_id = candidate.id
        $$;

        REVOKE ALL ON FUNCTION ar.confirmation_report_inputs(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.confirmation_report_inputs(uuid, uuid, uuid) TO ar_control;
        GRANT INSERT ON ar.artifacts TO ar_control;
        CREATE POLICY control_report_artifact_insert ON ar.artifacts AS RESTRICTIVE FOR INSERT TO ar_control
            WITH CHECK (bucket = 'ar-reports' AND kind IN ('report', 'report_manifest') AND status = 'ready')
    """)


def downgrade() -> None:
    op.execute("DROP POLICY control_report_artifact_insert ON ar.artifacts")
    op.execute("REVOKE INSERT ON ar.artifacts FROM ar_control")
    op.execute("DROP FUNCTION ar.confirmation_report_inputs(uuid, uuid, uuid)")
