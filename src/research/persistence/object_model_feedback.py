"""Durable, separately fenced model feedback for the reviewed object Python lane."""
import json
import logging
import re
from hashlib import sha256
from typing import Literal
from uuid import UUID

from psycopg import Error as DatabaseError
from psycopg.types.json import Jsonb

from ..intelligence.gateway_errors import GatewayError, OperationUncertainError, RouteIneligibleError
from ..experiments.workspace import ExperimentalWorkspace
from ..orchestration.object_research_revision import (
    OBJECT_REVISION_JOB_TYPE, build_object_revision_request, checkpointed_object_research_revision,
    object_revision_operation, revision_aggregate_from_object_result,
)
from ..orchestration.objective_research import model_stop_reason
from .jobs import PostgresJobs
from .objective_model_calls import ObjectiveModelCalls, ObjectRevisionDispatchStage
from .workspace_guest_checks import WorkspaceGuestChecks


logger = logging.getLogger(__name__)
_PENDING_DIAGNOSTICS = object()


def _diagnostic_correlation(job_id: UUID, fence: int) -> tuple[str, int | str]:
    token = (sha256(b"recursion:object-model-feedback-job:v1\x00" + job_id.bytes).hexdigest()[:24]
             if type(job_id) is UUID else "-")
    return token, fence if type(fence) is int and 1 <= fence <= 2**63 - 1 else "-"


def _summarize_diagnostics(rows, version):
    """No guest output or private evidence crosses into model context."""
    summary = {}
    for row in rows:
        if type(row) is not dict or row.get("version_sha256") != version:
            continue
        operation = row.get("operation")
        if operation not in ("python_syntax", "python_development_tests") or operation in summary:
            raise ValueError("Unexpected development diagnostic receipt")
        if row.get("status") in ("queued", "running", "reconciling"):
            return None  # Never change the model request digest after queueing.
        receipt = row.get("receipt")
        outcome = receipt.get("status") if row.get("status") == "succeeded" and type(receipt) is dict else "unavailable"
        if outcome not in ("passed", "failed", "no_tests_collected", "unavailable"):
            raise ValueError("Unexpected development diagnostic outcome")
        summary[operation] = outcome
    return tuple({"operation": op, "outcome": summary[op]} for op in sorted(summary))


def _context(cursor, scope, plan=None, *, distinguish_pending=False):
    cursor.execute("SELECT ar.next_object_model_revision(%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, plan))
    row = cursor.fetchone()[0]
    if row is None:
        return None
    rows = WorkspaceGuestChecks.read(cursor, scope, UUID(row["plan_id"]))
    diagnostics = _summarize_diagnostics(rows, row["prior_version"])
    if diagnostics is None:
        return _PENDING_DIAGNOSTICS if distinguish_pending else None
    return row | {"workspace_diagnostics": diagnostics}


def _prepare(scope, row, runtime):
    plan, comparison, evaluation = (UUID(row[key]) for key in ("plan_id", "comparison_id", "evaluation_job_id"))
    score = revision_aggregate_from_object_result(
        {"comparison_id": str(comparison), "workspace_version_sha256": row["prior_version"],
         "status": "succeeded", "result": row["result"]},
        comparison_id=comparison, prior_version=row["prior_version"],
        baseline_receipt_sha256=row["baseline_receipt_sha256"], candidate_receipt_sha256=row["candidate_receipt_sha256"],
    )
    args = dict(result=score, prior_manifest=row["parent"], prior_version=row["prior_version"],
                editable_paths=tuple(row["editable_paths"]), minimum_improvement=row["minimum_improvement"],
                workspace_diagnostics=tuple(row.get("workspace_diagnostics", ())))
    request = build_object_revision_request(**args)
    operation = object_revision_operation(scope, plan, comparison, evaluation, 1)
    digest = runtime.gateway.operation_digest(runtime.plan_route_id, request)
    return plan, comparison, evaluation, operation, digest, args


def _child_admissible(parent, child, editable_paths):
    parent_files = {item["path"]: item for item in parent["files"]}
    child_files = {item["path"]: item for item in child["files"]}
    if parent_files.keys() != child_files.keys() or child["design"] != parent["design"]:
        return False
    changed = {path for path, file in child_files.items() if file != parent_files[path]}
    return (1 <= len(changed) <= 2 and changed <= set(editable_paths)
            and all(child_files[path]["kind"] == parent_files[path]["kind"] == "source" for path in changed))


def _revision_alive(queue, scope, plan, job, owner, renew, diagnostic):
    diagnostic("revision_lease_renew")
    if not renew():
        return False
    diagnostic("revision_lease_lock")
    with queue._transaction() as cursor:
        cursor.execute("SELECT ar.lock_object_model_revision(%s,%s,%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan, job.id, owner, job.fencing_token))
        active = cursor.fetchone()[0] is not None
    if active:
        diagnostic("run_revision_graph")
    return active


def work_object_model_feedback(connect, scope, owner, checkpoint_context, *, objective_runtime, metered_enabled=False):
    """Queue and process one outcome using the original approved model ledger."""
    if objective_runtime is None:
        return False
    queue = PostgresJobs(connect, scope)
    ids = (scope.workspace_id, scope.project_id)
    with queue._transaction() as cursor:
        cursor.execute("SELECT to_regprocedure('ar.next_object_model_revision(uuid,uuid,uuid)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            return False
        cursor.execute("SELECT ar.recover_object_model_revision(%s,%s)", ids)
        row = _context(cursor, scope)
        if row is not None:
            try:
                plan, comparison, evaluation, operation, digest, _ = _prepare(scope, row, objective_runtime)
            except (KeyError, TypeError, ValueError):
                # Unsupported candidate can still retain the independently measured first round.
                cursor.execute("SELECT ar.dismiss_object_model_revision(%s,%s,%s,%s)",
                               (*ids, UUID(row["plan_id"]), UUID(row["comparison_id"])))
            else:
                cursor.execute("SELECT ar.queue_object_model_revision(%s,%s,%s,%s,%s,%s,%s)",
                               (*ids, plan, comparison, evaluation, operation, digest))
        job = queue._claim(cursor, owner, (OBJECT_REVISION_JOB_TYPE,), lease_seconds=120)
    if job is None:
        return row is not None

    plan = UUID(job.payload["plan_id"])
    stage = "lock_revision"

    def diagnostic(boundary: ObjectRevisionDispatchStage | Literal[
            "revision_lease_renew", "revision_lease_lock", "run_revision_graph"]):
        nonlocal stage
        stage = boundary

    def cancel_before_dispatch(error_code: Literal[
            "object_revision_late_diagnostics", "object_revision_binding_unavailable",
            "object_revision_request_changed"]):
        if queue.finish(job.id, owner, job.fencing_token, "cancelled", error_code=error_code):
            correlation, diagnostic_fence = _diagnostic_correlation(job.id, job.fencing_token)
            logger.warning("Object model feedback cancelled before dispatch: reason=%s job_ref=%s fence=%s",
                           error_code, correlation, diagnostic_fence)

    try:
        with queue._transaction() as cursor:
            cursor.execute("SELECT ar.lock_object_model_revision(%s,%s,%s,%s,%s,%s)",
                           (*ids, plan, job.id, owner, job.fencing_token))
            binding = cursor.fetchone()[0]
            stage = "load_revision_context"
            current = _context(cursor, scope, plan, distinguish_pending=True) if binding else None
        if current is None or current is _PENDING_DIAGNOSTICS:
            error_code = ("object_revision_late_diagnostics" if current is _PENDING_DIAGNOSTICS
                          else "object_revision_binding_unavailable")
            cancel_before_dispatch(error_code)
            return True
        stage = "prepare_revision_request"
        _, comparison, evaluation, operation, digest, args = _prepare(scope, current, objective_runtime)
        if job.operation_key != operation or digest != binding["request_sha256"]:
            cancel_before_dispatch("object_revision_request_changed")
            return True
        calls = ObjectiveModelCalls(queue, scope, plan, job, owner, objective_runtime,
                                    metered_enabled=metered_enabled, object_revision=True, revision_diagnostic=diagnostic)
        reason = "model_stopped_or_no_admissible_revision"
        stage = "open_revision_checkpoint"
        with queue.maintain_lease(job, owner, lease_seconds=120) as renew, checkpoint_context() as checkpointer:
            stage = "run_revision_graph"
            try:
                revision = checkpointed_object_research_revision(
                    checkpointer, scope=scope, plan_id=plan, comparison_id=comparison, evaluation_job_id=evaluation,
                    baseline_version=current["baseline_version"], environment_sha256=current["environment_sha256"],
                    evaluation_contract_sha256=current["approval_sha256"], iteration=1, iteration_limit=2,
                    remaining_model_calls=1, route=objective_runtime.plan_route_id, call=calls.invoke,
                    alive=lambda: _revision_alive(queue, scope, plan, job, owner, renew, diagnostic),
                    validate_child=lambda child: _child_admissible(current["parent"], child, args["editable_paths"]),
                    tried_workspace_sha256=(current["baseline_workspace_sha256"], current["parent"]["workspace_sha256"]),
                    **args,
                )
            except GatewayError as error:
                reason = model_stop_reason(error)
                if reason is None:
                    raise
                revision = None
            stage = "settle_revision"
            manifest = revision.manifest if revision else None
            with queue._transaction() as cursor:
                cursor.execute("SELECT ar.finish_object_model_revision(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                               (*ids, plan, job.id, owner, job.fencing_token, Jsonb(manifest) if revision else None,
                                revision.proposal_sha256 if revision else None, None if revision else reason))
                if cursor.fetchone() != (True,):
                    raise RuntimeError("Object revision lease ended before durable publication.")
    except RouteIneligibleError:
        queue.finish(job.id, owner, job.fencing_token, "cancelled")
    except OperationUncertainError:
        queue.finish(job.id, owner, job.fencing_token, "failed", error_code="object_revision_provider_uncertain")
    except Exception as error:
        sqlstate = error.sqlstate if isinstance(error, DatabaseError) else None
        correlation, diagnostic_fence = _diagnostic_correlation(job.id, job.fencing_token)
        logger.warning("Object model feedback failed: stage=%s exception=%s sqlstate=%s job_ref=%s fence=%s",
                       stage, type(error).__name__,
                       sqlstate if isinstance(sqlstate, str) and re.fullmatch(r"[0-9A-Z]{5}", sqlstate) else "-",
                       correlation, diagnostic_fence)
        queue.finish(job.id, owner, job.fencing_token, "failed", error_code="object_revision_incomplete")
        raise
    return True


def admit_next_successor(connect, scope):
    """Queue the single evaluator-bound second round without reusing another lane's approval."""
    queue = PostgresJobs(connect, scope)
    with queue._transaction() as cursor:
        cursor.execute("SELECT to_regprocedure('ar.admit_object_successor(uuid,uuid)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            return False
        cursor.execute("SELECT ar.admit_object_successor(%s,%s)", (scope.workspace_id, scope.project_id))
        return cursor.fetchone()[0] is not None


def next_successor_review(evaluator_transport, plan_id=None):
    """Return only the exact proposed child and public template pins under evaluator role."""
    with evaluator_transport._transaction(evaluating=True) as cursor:
        cursor.execute("SELECT to_regprocedure('ar.next_object_successor_review(uuid,uuid,uuid)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            return None
        scope = evaluator_transport.scope
        cursor.execute("SELECT ar.next_object_successor_review(%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan_id))
        return cursor.fetchone()[0]


def bind_reviewed_successor(evaluator_transport, plan_id, *, profile_slug, revision, contract_sha256):
    """Use a separately approved child profile; this never registers or approves profiles."""
    scope = evaluator_transport.scope
    with evaluator_transport._transaction(evaluating=True) as cursor:
        cursor.execute("SELECT ar.next_object_successor_review(%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan_id))
        proof = cursor.fetchone()[0]
        if proof is None:
            return False
        manifest = proof["manifest"]
        ExperimentalWorkspace.verify_manifest(manifest, expected_version=manifest["version_sha256"])
        canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
        cursor.execute("SELECT ar.bind_object_successor(%s,%s,%s,%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan_id, profile_slug, revision, contract_sha256, canonical))
        return cursor.fetchone() == (True,)
