"""Project-authorized experiment history. No evaluator-owned inputs or raw receipts."""

import re
from uuid import UUID

from ..kernel.research_contracts import ResearchExperimentHistory, ResearchExperimentIteration
from .object_result_transport import OBJECT_EXECUTION_PROFILE, ObjectResearchExecutions
from .restricted_transport import RestrictedTransport

_NUMERIC = ("metric", "k", "samples", "direction", "baseline_score", "candidate_score",
            "candidate_minus_baseline", "baseline_receipt_sha256", "candidate_receipt_sha256")
_COUNTS = ("cases", "baseline_correct", "candidate_correct", "baseline_receipt_sha256", "candidate_receipt_sha256")
_PENDING = {"queued", "running", "scoring", "reconciling"}
_TERMINAL = {"completed", "failed", "cancelled"}
_REVISION_FAILURE_REASONS = {
    "object_revision_late_diagnostics": "revision_diagnostics_arrived_after_queue",
    "object_revision_binding_unavailable": "revision_authorization_unavailable",
    "object_revision_request_changed": "revision_request_changed",
}


def _decision(action, reason, version):
    if action == "revision_proposed":
        return {"action": "revise", "reason": reason, "candidate_version_sha256": version}
    if action in {"retain_baseline", "confirmation_needed", "keep_candidate", "revision_failed"}:
        return {"action": "stop", "reason": reason}
    return None


def _status(execution, scoring):
    if execution != "succeeded":
        return execution
    if scoring in {"queued", "running"}:
        return "scoring"
    return scoring or "reconciling"


def _allow_score(raw, keys):
    if not isinstance(raw, dict) or any(key not in raw for key in keys):
        return None
    return {key: raw[key] for key in keys}


def _object_round_history(cursor, scope, plan_id, comparison):
    cursor.execute("SELECT to_regprocedure('ar.read_object_round_history(uuid,uuid,uuid,uuid)') IS NOT NULL")
    present = cursor.fetchone()
    if not present or not present[0]:
        return ObjectResearchExecutions.read(cursor, scope, plan_id)
    cursor.execute("SELECT ar.read_object_round_history(%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, plan_id, comparison))
    row = cursor.fetchone()
    return row[0] if row else None


def object_feedback_history(cursor, scope, plan_id, comparison):
    cursor.execute("SELECT to_regprocedure('ar.read_object_feedback_history(uuid,uuid,uuid,uuid)') IS NOT NULL")
    present = cursor.fetchone()
    if not present or not present[0]:
        return None
    cursor.execute("SELECT ar.read_object_feedback_history(%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, plan_id, comparison))
    row = cursor.fetchone()
    return row[0] if row else None


def _specific_revision_failure_reason(cursor, scope, plan_id, comparison, numeric):
    """Resolve only known error codes for the exact independent first-round score."""
    from ..orchestration.object_research_revision import OBJECT_REVISION_JOB_TYPE, object_revision_operation

    baseline, candidate = numeric["baseline_receipt_sha256"], numeric["candidate_receipt_sha256"]
    if not all(type(digest) is str and re.fullmatch(r"[a-f0-9]{64}", digest) for digest in (baseline, candidate)):
        return None
    # The scoped feedback projection already provides a truthful generic reason.
    # Only refine it for readers authorized to read every protected join column.
    cursor.execute("""
        SELECT bool_and(has_column_privilege(
            current_user, 'ar.restricted_execution_receipts', column_name, 'SELECT'))
        FROM unnest(ARRAY['workspace_id', 'project_id', 'execution_job_id',
                         'execution_fence', 'evaluation_job_id', 'baseline_receipt_sha256',
                         'candidate_receipt_sha256']) AS required(column_name)
    """)
    privilege = cursor.fetchone()
    if not privilege or privilege[0] is not True:
        return None
    cursor.execute("""
        SELECT receipt.evaluation_job_id
        FROM ar.restricted_execution_phases phase
        JOIN ar.jobs execution
          ON (execution.workspace_id,execution.project_id,execution.id)
             =(phase.workspace_id,phase.project_id,phase.execution_job_id) AND execution.status='succeeded'
        JOIN ar.restricted_execution_receipts receipt
          ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id,receipt.execution_fence)
             =(phase.workspace_id,phase.project_id,phase.execution_job_id,execution.fencing_token-1)
        JOIN ar.jobs evaluation
          ON (evaluation.workspace_id,evaluation.project_id,evaluation.id)
             =(phase.workspace_id,phase.project_id,receipt.evaluation_job_id) AND evaluation.status='succeeded'
        WHERE (phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)=(%s,%s,%s,%s)
          AND phase.iteration=1
          AND (receipt.baseline_receipt_sha256,receipt.candidate_receipt_sha256)=(%s,%s)
    """, (scope.workspace_id, scope.project_id, plan_id, comparison, baseline, candidate))
    rows = cursor.fetchall()
    if len(rows) != 1 or type(rows[0][0]) is not UUID:
        return None
    operation = object_revision_operation(scope, plan_id, comparison, rows[0][0], 1)
    cursor.execute("""
        SELECT last_error_code FROM ar.jobs
        WHERE (workspace_id,project_id,operation_key,job_type)=(%s,%s,%s,%s)
          AND payload->>'plan_id'=%s AND status='cancelled' AND fencing_token>1
          AND lease_owner IS NULL AND lease_until IS NULL
          AND last_error_code=ANY(%s)
    """, (scope.workspace_id, scope.project_id, operation, OBJECT_REVISION_JOB_TYPE,
          str(plan_id), list(_REVISION_FAILURE_REASONS)))
    rows = cursor.fetchall()
    return _REVISION_FAILURE_REASONS.get(rows[0][0]) if len(rows) == 1 else None


def read_experiment_history(cursor, scope, plan_id) -> ResearchExperimentHistory | None:
    """Read inside an already project-authorized ar_control transaction."""
    cursor.execute("SELECT to_regclass('ar.restricted_final_feedback') IS NOT NULL")
    present = cursor.fetchone()
    if not present or not present[0]:
        return None
    identity = (scope.workspace_id, scope.project_id, plan_id)
    cursor.execute("""
        SELECT phase.iteration, phase.comparison_id, b.candidate_version, b.baseline_version,
               b.execution_profile, execution.status, scoring.status,
               phase.deadline <= clock_timestamp(),
               CASE WHEN execution.status IN ('failed','cancelled')
                        OR scoring.status IN ('succeeded','failed','cancelled')
                    THEN greatest(0, extract(epoch FROM
                        coalesce(scoring.updated_at,execution.updated_at)-phase.created_at))::double precision END,
               coalesce(scoring.last_error_code,execution.last_error_code),
               coalesce(final.action,feedback.action),coalesce(final.reason,feedback.reason),
               feedback.proposal->>'version_sha256',
               revision.actual_tokens
        FROM ar.restricted_execution_phases phase
        JOIN ar.restricted_execution_bindings b
          ON (b.workspace_id,b.project_id,b.plan_id,b.id)
             =(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
        JOIN ar.jobs execution
          ON (execution.workspace_id,execution.project_id,execution.id)
             =(phase.workspace_id,phase.project_id,phase.execution_job_id)
        LEFT JOIN ar.restricted_execution_receipts receipt
          ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id)
             =(phase.workspace_id,phase.project_id,phase.execution_job_id)
        LEFT JOIN ar.jobs scoring
          ON (scoring.workspace_id,scoring.project_id,scoring.id)
             =(receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)
        LEFT JOIN ar.restricted_feedback feedback
          ON (feedback.workspace_id,feedback.project_id,feedback.plan_id,feedback.comparison_id)
             =(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
        LEFT JOIN ar.restricted_final_feedback final
          ON (final.workspace_id,final.project_id,final.plan_id,final.comparison_id)
             =(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
        LEFT JOIN ar.objective_model_calls revision
          ON (revision.workspace_id,revision.project_id,revision.plan_id)
             =(phase.workspace_id,phase.project_id,phase.plan_id)
             AND phase.iteration=2 AND b.execution_profile='integer-decision-v1'
             AND revision.operation='registered-integer-revision:1' AND revision.usage_source='provider'
        WHERE (phase.workspace_id,phase.project_id,phase.plan_id)=(%s,%s,%s)
        ORDER BY phase.iteration
    """, identity)
    phases = cursor.fetchall()
    if not phases:
        return None
    iterations = []
    for (number, comparison, candidate, baseline, profile, execution, scoring, expired, elapsed, code,
         action, reason, next_candidate, tokens) in phases:
        status = _status(execution, scoring)
        result = numeric = stop = None
        usage = {}
        if profile == OBJECT_EXECUTION_PROFILE and execution == "succeeded":
            row = _object_round_history(cursor, scope, plan_id, comparison)
            if (isinstance(row, dict) and str(row.get("comparison_id")) == str(comparison)
                    and row.get("candidate_version_sha256", row.get("workspace_version_sha256")) == candidate):
                if status == "succeeded":
                    numeric = _allow_score(row.get("result"), _NUMERIC)
                stats = row.get("resource_usage")
                if isinstance(stats, dict):
                    usage.update({key: stats[key] for key in ("cpu_time_ns", "memory_bytes", "storage_bytes")
                                  if type(stats.get(key)) is int and 0 <= stats[key] < 2**53})
        if status == "succeeded":
            if profile != OBJECT_EXECUTION_PROFILE:
                result = _allow_score(RestrictedTransport.read_scores_for_comparison(
                    cursor, scope, plan_id, comparison), _COUNTS)
            status = "completed" if result is not None or numeric is not None else "reconciling"
        if expired and status in _PENDING:
            status, stop = "blocked", "execution_deadline_expired"
        if status in {"failed", "cancelled"}:
            stop = code if code and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code) else status
        if profile == OBJECT_EXECUTION_PROFILE and status == "completed":
            feedback = object_feedback_history(cursor, scope, plan_id, comparison)
            if isinstance(feedback, dict):
                action, reason, next_candidate = (feedback.get("action"), feedback.get("reason"),
                                                   feedback.get("candidate_version_sha256"))
                if (number == 1 and numeric is not None and action == "revision_failed"
                        and reason == "revision_request_not_completed"):
                    reason = _specific_revision_failure_reason(cursor, scope, plan_id, comparison, numeric) or reason
        decision = _decision(action, reason, next_candidate) if status == "completed" else None
        if decision is not None and decision["action"] == "stop":
            stop = reason
        if elapsed is not None and status in _TERMINAL:
            usage["elapsed_seconds"] = elapsed
        if tokens is not None:
            usage.update(model_tokens=tokens, model_calls=1)
        iterations.append(ResearchExperimentIteration(
            iteration=number, candidate_version_sha256=candidate, baseline_version_sha256=baseline,
            status=status, result=result, numeric_result=numeric, resource_usage=usage or None,
            revision_decision=decision, stopping_reason=stop,
        ))
    return ResearchExperimentHistory(iterations=iterations, stopping_reason=iterations[-1].stopping_reason)
