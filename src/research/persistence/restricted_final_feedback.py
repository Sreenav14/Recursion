"""Record the terminal LangGraph decision from measured iteration two."""

from ..evaluation.restricted_feedback import RestrictedDevelopmentResult
from ..orchestration.objective_research import checkpointed_restricted_feedback
from .restricted_transport import RestrictedTransport


def work_restricted_final_feedback(cursor, scope, checkpoint_context):
    cursor.execute("SELECT to_regclass('ar.restricted_final_feedback') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return False
    ids = (scope.workspace_id, scope.project_id)
    cursor.execute("""
        SELECT r.plan_id, phase.comparison_id
          FROM ar.restricted_execution_phases phase
          JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
          JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
          JOIN ar.restricted_execution_receipts er
               ON (er.workspace_id,er.project_id,er.execution_job_id)=(phase.workspace_id,phase.project_id,phase.execution_job_id)
          JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(er.workspace_id,er.project_id,er.evaluation_job_id)
         WHERE (phase.workspace_id,phase.project_id)=(%s,%s) AND phase.iteration=2 AND j.status='succeeded'
               AND a.approved_by=r.approved_by AND a.plan_sha256=r.plan_sha256 AND a.deadline=r.work_deadline
               AND a.deadline > clock_timestamp() AND r.control_state='running'
               AND NOT EXISTS (SELECT FROM ar.restricted_final_feedback f
                 WHERE (f.workspace_id,f.project_id,f.plan_id)=(r.workspace_id,r.project_id,r.plan_id))
               AND NOT EXISTS (SELECT FROM ar.research_intakes successor
                 WHERE (successor.workspace_id,successor.project_id,successor.supersedes_plan_id)
                     =(r.workspace_id,r.project_id,r.plan_id))
         ORDER BY j.updated_at LIMIT 1 FOR UPDATE OF r SKIP LOCKED
    """, ids)
    selected = cursor.fetchone()
    if selected is None:
        return False
    plan, comparison = selected
    scores = RestrictedTransport.read_scores_for_comparison(cursor, scope, plan, comparison)
    if scores is None:
        return False

    def alive():
        cursor.execute("""
            SELECT EXISTS (SELECT FROM ar.research_runs r JOIN ar.restricted_auto_admissions a
                 USING (workspace_id,project_id,plan_id)
                 JOIN ar.projects p ON (p.workspace_id,p.id)=(r.workspace_id,r.project_id)
                 JOIN ar.workspaces w ON w.id=r.workspace_id
                 WHERE (r.workspace_id,r.project_id,r.plan_id)=(%s,%s,%s)
                   AND r.control_state='running' AND a.deadline > clock_timestamp()
                   AND p.status='active' AND w.status='active'
                   AND NOT EXISTS (SELECT FROM ar.research_intakes successor
                     WHERE (successor.workspace_id,successor.project_id,successor.supersedes_plan_id)
                         =(r.workspace_id,r.project_id,r.plan_id)))
        """, (*ids, plan))
        return cursor.fetchone() == (True,)

    if not alive():
        return False
    verified = RestrictedDevelopmentResult(**scores)
    with checkpoint_context() as checkpointer:
        decision = checkpointed_restricted_feedback(
            checkpointer, objective_thread_id=f"research-v1:objective:{scope.workspace_id}:{scope.project_id}:{plan}",
            result=verified, current_iteration=2, iteration_limit=2, remaining_proposals=0, alive=alive,
        )
    if not alive():
        return False
    action = "confirmation_needed" if decision["action"] == "seal_candidate_for_confirmation" else "retain_baseline"
    cursor.execute("""
        INSERT INTO ar.restricted_final_feedback (workspace_id,project_id,plan_id,comparison_id,action,reason,
                 baseline_receipt_sha256,candidate_receipt_sha256)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (workspace_id,project_id,plan_id) DO NOTHING
    """, (*ids, plan, comparison, action, decision["reason"], verified.baseline_receipt_sha256,
          verified.candidate_receipt_sha256))
    return cursor.rowcount == 1

