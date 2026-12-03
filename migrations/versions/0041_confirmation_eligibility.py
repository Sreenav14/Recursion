"""Project scoped confirmation eligibility and sample counts to the publisher."""

from alembic import op

revision = "0041_confirmation_eligibility"
down_revision = "0040_lexical_knowledge"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION ar.confirmation_report_evidence(w uuid, p uuid, c uuid)
        RETURNS TABLE(finalization_id uuid, row_version bigint, protocol_id uuid,
                      dataset_version_id uuid, minimum_gain double precision, spent_micros bigint,
                      baseline_recall double precision, candidate_recall double precision,
                      baseline_config jsonb, candidate_config jsonb, baseline_eligible boolean,
                      candidate_eligible boolean, baseline_count integer, candidate_count integer)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT inputs.*,
                NOT EXISTS (SELECT FROM jsonb_each(base.constraints) AS constraint_result
                            WHERE constraint_result.value->'passed' IS DISTINCT FROM 'true'::jsonb),
                NOT EXISTS (SELECT FROM jsonb_each(candidate.constraints) AS constraint_result
                            WHERE constraint_result.value->'passed' IS DISTINCT FROM 'true'::jsonb),
                (base.metrics->>'question_count')::integer, (candidate.metrics->>'question_count')::integer
            FROM ar.confirmation_report_inputs(w, p, c) AS inputs
            JOIN vault.final_scores base ON
                (base.workspace_id, base.project_id, base.campaign_id, base.finalization_id, base.side) =
                (w, p, c, inputs.finalization_id, 'baseline')
            JOIN vault.final_scores candidate ON
                (candidate.workspace_id, candidate.project_id, candidate.campaign_id,
                 candidate.finalization_id, candidate.side) = (w, p, c, inputs.finalization_id, 'candidate')
        $$;
        REVOKE ALL ON FUNCTION ar.confirmation_report_evidence(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.confirmation_report_evidence(uuid, uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("DROP FUNCTION ar.confirmation_report_evidence(uuid, uuid, uuid)")
