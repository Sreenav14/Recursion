"""Durable, opt-in model feedback for the registered restricted decision lane."""
import json
from uuid import UUID

from ..evaluation.restricted_feedback import RestrictedDevelopmentResult
from ..intelligence.gateway_errors import OperationMismatchError, RouteIneligibleError
from ..orchestration.integer_model_revision import checkpointed_integer_model_revision
from ..orchestration.objective_research import checkpointed_restricted_feedback
from .jobs import PostgresJobs
from .objective_model_calls import ObjectiveModelCalls


JOB_TYPE = "restricted_model_revision"
OPERATION = "registered-integer-revision:1"

# The same authorization predicate is checked before queueing, invoking or
# replaying the model operation, and committing the resulting decision.
_ELIGIBLE = """
    FROM ar.restricted_auto_admissions a
    JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
    JOIN ar.projects p ON (p.workspace_id,p.id)=(r.workspace_id,r.project_id)
    JOIN ar.workspaces w ON w.id=r.workspace_id
    JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
    JOIN ar.jobs investigation ON (investigation.workspace_id,investigation.project_id,investigation.id)
        =(r.workspace_id,r.project_id,r.investigation_job_id)
    JOIN ar.restricted_execution_phases phase ON (phase.workspace_id,phase.project_id,phase.plan_id)=(r.workspace_id,r.project_id,r.plan_id)
    JOIN ar.restricted_execution_bindings b
      ON (b.workspace_id,b.project_id,b.plan_id,b.id)=(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
    JOIN ar.restricted_execution_receipts receipt
      ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id)
         =(phase.workspace_id,phase.project_id,phase.execution_job_id)
    JOIN ar.jobs score ON (score.workspace_id,score.project_id,score.id)
                       =(receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)
    LEFT JOIN ar.jobs revision ON (revision.workspace_id,revision.project_id,revision.operation_key)
        =(r.workspace_id,r.project_id,'restricted-model-revision:' || r.plan_id::text || ':' || phase.comparison_id::text)
    WHERE (r.workspace_id,r.project_id)=(%s,%s) AND phase.iteration=1 AND score.status='succeeded'
      AND investigation.status='succeeded' AND r.objective_review AND r.stage_limit >= 4
      AND investigation.payload->>'model_execution' IN ('local_development','verified_free','approved_budget')
      AND investigation.payload->>'automatic_restricted_execution'='true'
      AND i.plan->'restricted_contract'->>'id'='synthetic-queue-priority-v1'
      AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
      AND b.plan_sha256=r.plan_sha256 AND i.plan_sha256=r.plan_sha256 AND coalesce(to_jsonb(b)->>'execution_profile','integer-decision-v1')='integer-decision-v1'
      AND r.control_state='running' AND p.status='active' AND w.status='active' AND a.deadline > clock_timestamp()
      AND NOT EXISTS (SELECT FROM ar.research_intakes superseding
          WHERE (superseding.workspace_id,superseding.project_id,superseding.supersedes_plan_id)
                =(a.workspace_id,a.project_id,a.plan_id))
      AND NOT EXISTS (SELECT FROM ar.restricted_feedback feedback
          WHERE (feedback.workspace_id,feedback.project_id,feedback.plan_id)=(a.workspace_id,a.project_id,a.plan_id))
"""
_FENCE = """
      AND r.plan_id=%s AND revision.id=%s AND revision.status='running' AND revision.lease_owner=%s
      AND revision.fencing_token=%s AND revision.lease_until > clock_timestamp()
      AND revision.job_type='restricted_model_revision'
      AND revision.payload->>'plan_id'=r.plan_id::text
      AND revision.payload->>'comparison_id'=phase.comparison_id::text
"""


def locked_model_revision_binding(cursor, identity, job, owner):
    cursor.execute("SELECT investigation.payload, r.control_state " + _ELIGIBLE + _FENCE
                   + " FOR SHARE OF p,w FOR UPDATE OF r",
                   (*identity, job.id, owner, job.fencing_token))
    return cursor.fetchone()


def _read_exact_scores(cursor, identity, comparison):
    cursor.execute("SELECT ar.read_restricted_comparison_evaluation(%s,%s,%s,%s)", (*identity, comparison))
    return cursor.fetchone()[0]


def _finish(cursor, identity, job, owner, outcome, error=None):
    cursor.execute("SELECT ar.finish_job(%s,%s,%s,%s,%s,%s,%s)",
                   (*identity, job.id, owner, job.fencing_token, outcome, error))
    return cursor.fetchone() == (True,)


def work_registered_model_feedback(connect, scope, owner, checkpoint_context, *,
                                   objective_runtime, metered_enabled=False):
    """Claim one scoped revision; use the exact objective ledger and existing successor binder."""
    if objective_runtime is None:
        return False
    queue = PostgresJobs(connect, scope)
    ids = (scope.workspace_id, scope.project_id)
    with queue._transaction() as cursor:
        cursor.execute("SELECT r.plan_id, phase.comparison_id " + _ELIGIBLE
                       + " AND revision.id IS NULL ORDER BY score.updated_at LIMIT 1 FOR UPDATE OF r SKIP LOCKED", ids)
        row = cursor.fetchone()
        if row is not None:
            plan, comparison = row
            queue._enqueue(cursor, f"restricted-model-revision:{plan}:{comparison}", JOB_TYPE,
                           {"plan_id": str(plan), "comparison_id": str(comparison)})
        job = queue._claim(cursor, owner, [JOB_TYPE], lease_seconds=120)
    if job is None:
        return False

    plan = UUID(job.payload["plan_id"])
    comparison = UUID(job.payload["comparison_id"])
    calls = ObjectiveModelCalls(queue, scope, plan, job, owner, objective_runtime,
                                metered_enabled=metered_enabled, registered_revision=True)
    thread_id = f"research-v1:objective:{scope.workspace_id}:{scope.project_id}:{plan}"
    try:
        with queue._transaction() as cursor:
            calls._locked_binding(cursor)
            cursor.execute("""SELECT b.baseline_version,b.candidate_version,b.feature_names,
                                     r.investigation_evidence->'experimental_workspaces' """ + _ELIGIBLE + _FENCE,
                           (*ids, plan, job.id, owner, job.fencing_token))
            version_row = cursor.fetchone()
            scores = _read_exact_scores(cursor, (*ids, plan), comparison)
        if version_row is None or scores is None:
            raise RouteIneligibleError("Independent score or approved manifests are unavailable.")
        measured = RestrictedDevelopmentResult(**scores)
        baseline, candidate, features, manifests = version_row
        workspaces = {manifest["version_sha256"]: manifest for manifest in manifests}
        proposal = None
        with queue.maintain_lease(job, owner, lease_seconds=120) as alive, checkpoint_context() as checkpointer:
            decision = checkpointed_restricted_feedback(
                checkpointer, objective_thread_id=thread_id, result=measured, current_iteration=1,
                iteration_limit=2, remaining_proposals=1, alive=alive,
            )
            reason = decision["reason"]
            if decision["action"] == "seal_candidate_for_confirmation":
                action = "confirmation_needed"
            elif decision["action"] == "propose_revision":
                proposal = checkpointed_integer_model_revision(
                    checkpointer, objective_thread_id=thread_id, result=measured, baseline_version=baseline,
                    baseline_manifest=workspaces[baseline], prior_version=candidate, prior_manifest=workspaces[candidate],
                    feature_names=tuple(features), route=objective_runtime.plan_route_id, call=calls.invoke, alive=alive,
                )
                action = "revision_proposed" if proposal else "retain_baseline"
                if proposal is None:
                    reason = "no_admissible_model_revision"
            else:
                action = "retain_baseline"
            with queue._transaction() as cursor:
                calls._locked_binding(cursor)
                if _read_exact_scores(cursor, (*ids, plan), comparison) != scores:
                    raise OperationMismatchError("The approved independent scores changed during feedback.")
                cursor.execute("""
                    INSERT INTO ar.restricted_feedback (workspace_id,project_id,plan_id,comparison_id,
                        baseline_receipt_sha256,candidate_receipt_sha256,action,reason,proposal,program_sha256)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                    ON CONFLICT (workspace_id,project_id,plan_id) DO NOTHING
                """, (*ids, plan, comparison, measured.baseline_receipt_sha256, measured.candidate_receipt_sha256,
                      action, reason, json.dumps(proposal.manifest, allow_nan=False) if proposal else None,
                      proposal.program_sha256 if proposal else None))
                if cursor.rowcount != 1 or not _finish(cursor, ids, job, owner, "succeeded"):
                    raise RuntimeError("The restricted revision could not be committed under its lease.")
    except RouteIneligibleError:
        queue.finish(job.id, owner, job.fencing_token, "cancelled")
    except OperationMismatchError:
        queue.finish(job.id, owner, job.fencing_token, "failed", error_code="restricted_revision_binding_changed")
    except Exception:
        queue.finish(job.id, owner, job.fencing_token, "failed", error_code="restricted_revision_incomplete")
        raise
    return True

