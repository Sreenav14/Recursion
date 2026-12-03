"""Expose only the verified confirmation runtime identity to report publication."""

from alembic import op

revision = "0048_report_runtime"
down_revision = "0047_research_tool_audit"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION ar.confirmation_runtime_builds(w uuid, p uuid, c uuid)
        RETURNS SETOF text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT DISTINCT f.metrics->>'runtime_build_sha256'
            FROM ar.confirmation_report_evidence(w, p, c) evidence
            JOIN vault.final_scores f ON (f.workspace_id, f.project_id, f.campaign_id, f.finalization_id) =
                (w, p, c, evidence.finalization_id)
            WHERE f.metrics->>'runtime_build_sha256' ~ '^[a-f0-9]{64}$'
            ORDER BY 1
        $$;
        REVOKE ALL ON FUNCTION ar.confirmation_runtime_builds(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.confirmation_runtime_builds(uuid, uuid, uuid) TO ar_control;
        CREATE FUNCTION ar.confirmation_constraint_failures(w uuid, p uuid, c uuid)
        RETURNS TABLE(side text, constraint_name text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT f.side, outcome.key FROM ar.confirmation_report_evidence(w, p, c) evidence
            JOIN vault.final_scores f ON (f.workspace_id, f.project_id, f.campaign_id, f.finalization_id) =
                (w, p, c, evidence.finalization_id)
            CROSS JOIN LATERAL jsonb_each(f.constraints) outcome
            WHERE outcome.key IN ('minimum_queries', 'maximum_p95_query_ms', 'maximum_query_error_rate',
                'maximum_query_provider_cost_micros')
                AND outcome.value->'passed' IS DISTINCT FROM 'true'::jsonb
            ORDER BY f.side, outcome.key
        $$;
        REVOKE ALL ON FUNCTION ar.confirmation_constraint_failures(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.confirmation_constraint_failures(uuid, uuid, uuid) TO ar_control
    """)


def downgrade():
    op.execute("DROP FUNCTION ar.confirmation_constraint_failures(uuid, uuid, uuid)")
    op.execute("DROP FUNCTION ar.confirmation_runtime_builds(uuid, uuid, uuid)")
