"""Expose eligible registered-contract comparisons only to the evaluator."""

from alembic import op

revision = "0088_restricted_enrollment"
down_revision = "0087_pilot_signed_approval"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION ar.next_registered_restricted_comparisons(w uuid,p uuid,contract jsonb)
        RETURNS TABLE (plan_id uuid, plan_sha256 text, evidence jsonb, max_execution_seconds smallint)
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT r.plan_id,r.plan_sha256::text,jsonb_strip_nulls(jsonb_build_object(
                'execution_status',r.investigation_evidence->'execution_status',
                'experimental_workspaces',r.investigation_evidence->'experimental_workspaces',
                'objective_completeness',r.investigation_evidence->'objective_completeness')),a.max_execution_seconds
            FROM ar.research_runs r
            JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
            JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
            JOIN ar.jobs investigation ON (investigation.workspace_id,investigation.project_id,investigation.id)
                =(r.workspace_id,r.project_id,r.investigation_job_id)
            JOIN ar.jobs criteria ON (criteria.workspace_id,criteria.project_id,criteria.id)
                =(r.workspace_id,r.project_id,r.experiment_job_id)
            WHERE w=ar.workspace_context() AND w='91cce7eb-ed65-41c3-a476-c4cdc7396ce3'::uuid AND ar.sandbox_scope_active(w,p)
                AND pg_has_role(session_user,'ar_evaluator','MEMBER')
                AND (r.workspace_id,r.project_id)=(w,p)
                AND i.plan_sha256=r.plan_sha256
                AND i.plan->'generate_workspace'='true'::jsonb
                AND contract->>'id'='synthetic-queue-priority-v1'
                AND contract->>'profile'='integer-decision-v1'
                AND i.plan->'restricted_contract'=contract
                AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
                AND a.deadline>clock_timestamp()+interval '10 seconds'
                AND r.objective_review AND r.control_state='running' AND r.stage_limit>=3
                AND investigation.status='succeeded' AND criteria.status='succeeded'
                AND r.investigation_evidence->>'execution_status'='blocked'
                AND jsonb_typeof(r.investigation_evidence->'experimental_workspaces')='array'
                AND NOT EXISTS (SELECT FROM ar.research_intakes successor
                    WHERE (successor.workspace_id,successor.project_id,successor.supersedes_plan_id)=(w,p,r.plan_id))
                AND NOT EXISTS (SELECT FROM ar.restricted_execution_bindings b
                    WHERE (b.workspace_id,b.project_id,b.plan_id)=(w,p,r.plan_id))
                AND NOT EXISTS (SELECT FROM ar.restricted_execution_phases phase
                    WHERE (phase.workspace_id,phase.project_id,phase.plan_id)=(w,p,r.plan_id))
            ORDER BY r.work_deadline,r.plan_id LIMIT 16 FOR NO KEY UPDATE OF r SKIP LOCKED
        $$;
        REVOKE ALL ON FUNCTION ar.next_registered_restricted_comparisons(uuid,uuid,jsonb) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.next_registered_restricted_comparisons(uuid,uuid,jsonb) TO ar_evaluator;
    """)


def downgrade():
    op.execute("DROP FUNCTION ar.next_registered_restricted_comparisons(uuid,uuid,jsonb)")
