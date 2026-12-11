"""Publish exact object-backed round scores and allowlisted candidate telemetry."""

from alembic import op

revision = "0089_object_round_history"
down_revision = "0088_restricted_enrollment"
branch_labels = None
depends_on = None

ROUND_HISTORY_SQL = """
    CREATE FUNCTION ar.read_object_round_history(w uuid,p uuid,plan uuid,comparison uuid)
    RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT jsonb_build_object('comparison_id',phase.comparison_id,
            'candidate_version_sha256',binding.candidate_version,
            'result',CASE WHEN scoring.status='succeeded' AND score.evaluation_job_id IS NOT NULL THEN
                jsonb_build_object('metric',score.metric,'k',score.k,'samples',score.samples,
                    'direction',CASE WHEN score.k IS NULL THEN 'minimize' ELSE 'maximize' END,
                    'baseline_score',score.baseline_score,'candidate_score',score.candidate_score,
                    'candidate_minus_baseline',score.candidate_score-score.baseline_score,
                    'baseline_receipt_sha256',score.baseline_receipt_sha256,
                    'candidate_receipt_sha256',score.candidate_receipt_sha256) END,
            'resource_usage',CASE WHEN execution.status='succeeded' THEN jsonb_strip_nulls(jsonb_build_object(
                'cpu_time_ns',CASE WHEN jsonb_typeof(r.pair#>'{candidate,sdk_stats,vcpu_time_ns}')='number'
                        AND r.pair#>>'{candidate,sdk_stats,vcpu_time_ns}' ~ '^[0-9]{1,16}$'
                    THEN (r.pair#>>'{candidate,sdk_stats,vcpu_time_ns}')::bigint END,
                'memory_bytes',CASE WHEN jsonb_typeof(r.pair#>'{candidate,sdk_stats,memory_bytes}')='number'
                        AND r.pair#>>'{candidate,sdk_stats,memory_bytes}' ~ '^[0-9]{1,16}$'
                    THEN (r.pair#>>'{candidate,sdk_stats,memory_bytes}')::bigint END,
                'storage_bytes',CASE WHEN jsonb_typeof(r.pair#>'{candidate,sdk_stats,upper_used_bytes}')='number'
                        AND r.pair#>>'{candidate,sdk_stats,upper_used_bytes}' ~ '^[0-9]{1,16}$'
                    THEN (r.pair#>>'{candidate,sdk_stats,upper_used_bytes}')::bigint END)) END)
        FROM ar.restricted_execution_phases phase
        JOIN ar.restricted_execution_bindings binding
          ON (binding.workspace_id,binding.project_id,binding.plan_id,binding.id)
             =(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
        JOIN ar.jobs execution
          ON (execution.workspace_id,execution.project_id,execution.id)
             =(phase.workspace_id,phase.project_id,phase.execution_job_id)
        JOIN ar.restricted_execution_receipts r
          ON (r.workspace_id,r.project_id,r.execution_job_id,r.execution_fence+1)
             =(phase.workspace_id,phase.project_id,phase.execution_job_id,execution.fencing_token)
        LEFT JOIN ar.jobs scoring
          ON (scoring.workspace_id,scoring.project_id,scoring.id)=(r.workspace_id,r.project_id,r.evaluation_job_id)
        LEFT JOIN ar.object_research_scores score
          ON (score.workspace_id,score.project_id,score.evaluation_job_id,score.evaluation_fence+1,
              score.baseline_receipt_sha256,score.candidate_receipt_sha256)
             =(r.workspace_id,r.project_id,r.evaluation_job_id,scoring.fencing_token,
               r.baseline_receipt_sha256,r.candidate_receipt_sha256)
        WHERE w=ar.workspace_context() AND (phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)=(w,p,$3,$4)
          AND binding.execution_profile='research-python-v2'
          AND r.pair#>>'{candidate,workspace_version_sha256}'=binding.candidate_version
          AND r.pair#>>'{baseline,workspace_version_sha256}'=binding.baseline_version
    $$;
    REVOKE ALL ON FUNCTION ar.read_object_round_history(uuid,uuid,uuid,uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION ar.read_object_round_history(uuid,uuid,uuid,uuid) TO ar_control;
"""


def upgrade():
    op.execute(ROUND_HISTORY_SQL)


def downgrade():
    op.execute("DROP FUNCTION ar.read_object_round_history(uuid,uuid,uuid,uuid)")
