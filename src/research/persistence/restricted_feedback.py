"""Checkpoint verified development scores and retain an unmeasured child, at most once."""

import json

from ..evaluation.restricted_feedback import RestrictedDevelopmentResult
from ..orchestration.objective_research import checkpointed_restricted_feedback
from ..orchestration.restricted_revision import propose_restricted_revision
from ..orchestration.python_admission import propose_python_revision
from .restricted_transport import RestrictedTransport


def _decision(checkpointer, *, scope, plan_id, result, stage_limit, binding, workspaces, alive,
              execution_profile="integer-decision-v1"):
    baseline_version, candidate_version, feature_names = binding
    iteration_limit = 2 if stage_limit >= 4 else 1
    budget = iteration_limit - 1
    graph = checkpointed_restricted_feedback(
        checkpointer,
        objective_thread_id=f"research-v1:objective:{scope.workspace_id}:{scope.project_id}:{plan_id}",
        result=result, current_iteration=1, iteration_limit=iteration_limit,
        remaining_proposals=budget, alive=alive,
    )
    if graph["action"] == "seal_candidate_for_confirmation":
        return "confirmation_needed", graph["reason"], None, None
    if graph["action"] != "propose_revision":
        return "retain_baseline", graph["reason"], None, None
    source = dict(baseline_manifest=workspaces[baseline_version], baseline_version=baseline_version,
                  prior_manifest=workspaces[candidate_version], prior_version=candidate_version,
                  feature_names=tuple(feature_names))
    if execution_profile == "python-decision-v1":
        proposal = propose_python_revision(**source)
    else:
        proposal = propose_restricted_revision(
            result=result, current_iteration=1, iteration_limit=iteration_limit,
            remaining_proposals=budget, **source,
        )
    return ("revision_proposed", graph["reason"], proposal.manifest, proposal.program_sha256) if proposal else (
        "retain_baseline", "no_unused_restricted_revision", None, None,
    )


def work_restricted_feedback(cursor, scope, checkpoint_context):
    """Store only a decision/proposal, never queue it without an approved evaluator pin."""
    cursor.execute("SELECT to_regclass('ar.restricted_feedback') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return False
    identity = (scope.workspace_id, scope.project_id)
    cursor.execute("""
        SELECT a.plan_id,phase.comparison_id,r.stage_limit,b.baseline_version,b.candidate_version,b.feature_names,
               r.investigation_evidence->'experimental_workspaces',
               coalesce(to_jsonb(b)->>'execution_profile','integer-decision-v1')
        FROM ar.restricted_auto_admissions a
        JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
        JOIN ar.restricted_execution_phases phase USING (workspace_id,project_id,plan_id)
        JOIN ar.restricted_execution_bindings b
          ON (b.workspace_id,b.project_id,b.plan_id,b.id)
             =(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
        JOIN ar.restricted_execution_receipts receipt
          ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id)
             =(phase.workspace_id,phase.project_id,phase.execution_job_id)
        JOIN ar.jobs score ON (score.workspace_id,score.project_id,score.id)
                           =(receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)
        WHERE (a.workspace_id,a.project_id)=(%s,%s) AND score.status='succeeded'
          AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
          AND NOT EXISTS (SELECT FROM ar.research_intakes i
              WHERE (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
                AND i.plan->'restricted_contract'->>'id'='synthetic-queue-priority-v1')
          AND b.plan_sha256=r.plan_sha256 AND r.control_state='running' AND r.stage_limit >= 4
          AND a.deadline > clock_timestamp() AND EXISTS (SELECT FROM ar.projects p JOIN ar.workspaces w ON w.id=p.workspace_id
                   WHERE (p.workspace_id,p.id)=(a.workspace_id,a.project_id) AND p.status='active' AND w.status='active')
          AND NOT EXISTS (SELECT FROM ar.research_intakes superseding
              WHERE (superseding.workspace_id,superseding.project_id,superseding.supersedes_plan_id)
                    =(a.workspace_id,a.project_id,a.plan_id))
          AND NOT EXISTS (SELECT FROM ar.restricted_feedback feedback
              WHERE (feedback.workspace_id,feedback.project_id,feedback.plan_id)=(a.workspace_id,a.project_id,a.plan_id))
        ORDER BY score.updated_at LIMIT 1 FOR UPDATE OF r SKIP LOCKED
    """, identity)
    selected = cursor.fetchone()
    if selected is None:
        return False
    plan, comparison, stage_limit, baseline, candidate, features, manifests, profile = selected
    scores = RestrictedTransport.read_scores(cursor, scope, plan)
    if scores is None:
        return False
    measured = RestrictedDevelopmentResult(**scores)

    def alive():
        cursor.execute("""
            SELECT EXISTS (SELECT FROM ar.restricted_auto_admissions a
                WHERE (a.workspace_id,a.project_id,a.plan_id)=(%s,%s,%s)
                  AND a.deadline > clock_timestamp()
                  AND EXISTS (SELECT FROM ar.projects p JOIN ar.workspaces w ON w.id=p.workspace_id
                   WHERE (p.workspace_id,p.id)=(a.workspace_id,a.project_id) AND p.status='active' AND w.status='active')
                  AND NOT EXISTS (SELECT FROM ar.research_intakes successor
                    WHERE (successor.workspace_id,successor.project_id,successor.supersedes_plan_id)
                        =(a.workspace_id,a.project_id,a.plan_id)))
        """, (*identity, plan))
        return cursor.fetchone() == (True,)

    workspaces = {manifest["version_sha256"]: manifest for manifest in manifests}
    with checkpoint_context() as checkpointer:
        action, reason, proposal, program_hash = _decision(
            checkpointer, scope=scope, plan_id=plan, result=measured, stage_limit=stage_limit,
            binding=(baseline, candidate, features), workspaces=workspaces, alive=alive, execution_profile=profile,
        )
    if not alive():
        return False
    cursor.execute("""
        INSERT INTO ar.restricted_feedback (workspace_id,project_id,plan_id,comparison_id,
            baseline_receipt_sha256,candidate_receipt_sha256,action,reason,proposal,program_sha256)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
        ON CONFLICT (workspace_id,project_id,plan_id) DO NOTHING
    """, (*identity, plan, comparison, measured.baseline_receipt_sha256, measured.candidate_receipt_sha256,
          action, reason, json.dumps(proposal, allow_nan=False) if proposal is not None else None, program_hash))
    return cursor.rowcount == 1

