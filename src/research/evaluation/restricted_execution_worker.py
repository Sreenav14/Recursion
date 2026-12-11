"""Evaluate a restricted comparison under an independently claimed, fenced lease."""

import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from re import fullmatch
from uuid import UUID

from ..experiments.python_workspace import PYTHON_PROFILE
from ..experiments.restricted_candidate import RestrictedCandidateApproval, RestrictedCandidateReceipts
from ..experiments.restricted_decision import decision_packet
from ..experiments.sandbox import ExecutionReceipt, Output, RetainedArtifact
from ..kernel import Scope, fingerprint
from .decision_rules import DecisionCase
from .python_workspace import PythonDecisionEvaluationApproval, score_python_decision_development
from .restricted_feedback import RestrictedDevelopmentResult, score_restricted_development

INTEGER_PROFILE = "integer-decision-v1"


@dataclass(frozen=True)
class RestrictedEvaluationLease:
    scope: Scope
    plan_id: UUID
    evaluation_id: UUID
    job_id: UUID
    worker_id: str
    fence: int
    plan_sha256: str
    baseline_receipt_sha256: str
    candidate_receipt_sha256: str


@dataclass(frozen=True)
class RestrictedEvaluationAssignment:
    """Loaded by the evaluator from the scoped queue and its private development cases."""

    lease: RestrictedEvaluationLease
    plan_sha256: str
    approval: RestrictedCandidateApproval | PythonDecisionEvaluationApproval
    baseline: dict
    candidate: dict
    receipts: RestrictedCandidateReceipts
    development_cases: tuple[DecisionCase, ...]


@dataclass(frozen=True)
class RestrictedEvaluationOutcome:
    result: RestrictedDevelopmentResult | None = None
    error_code: str | None = None


def evaluate_restricted_assignment(
    assignment: RestrictedEvaluationAssignment,
    *,
    is_active: Callable[[RestrictedEvaluationLease], bool],
    complete: Callable[[RestrictedEvaluationLease, RestrictedEvaluationOutcome], bool],
) -> bool:
    """Return whether the fenced writer accepted completion of this evaluator job.

    The evaluator-only caller must obtain the lease and receipt pins from durable
    storage, and must never load or pass a holdout cohort here. The writer must
    atomically check scope, evaluation, fence, and the idempotency key (job_id);
    a pre-scoring lease check does not grant permission to publish later.
    Infrastructure errors propagate for the queue's lease recovery policy.
    """
    lease, approved = assignment.lease, assignment.approval
    if not is_active(lease):
        return False

    if (lease.scope != approved.scope or lease.plan_id != approved.plan_id
            or lease.evaluation_id != (approved.comparison_id if isinstance(
                approved, PythonDecisionEvaluationApproval) else approved.evaluation_id)
            or lease.plan_sha256 != assignment.plan_sha256
            or approved.baseline_version == approved.candidate_version):
        return complete(lease, RestrictedEvaluationOutcome(error_code="restricted_evaluation_binding_mismatch"))

    receipts = assignment.receipts
    if (fingerprint(receipts.baseline.serialize()) != lease.baseline_receipt_sha256
            or fingerprint(receipts.candidate.serialize()) != lease.candidate_receipt_sha256):
        return complete(lease, RestrictedEvaluationOutcome(error_code="restricted_evaluation_receipt_mismatch"))

    try:
        score = (score_python_decision_development if isinstance(approved, PythonDecisionEvaluationApproval)
                 else score_restricted_development)
        result = score(
            approval=approved,
            baseline=assignment.baseline,
            candidate=assignment.candidate,
            receipts=receipts,
            development_cases=assignment.development_cases,
        )
    except (TypeError, ValueError):
        # Do not include exception messages or any case/output data in durable public results.
        return complete(lease, RestrictedEvaluationOutcome(error_code="restricted_evaluation_rejected_inputs"))
    return complete(lease, RestrictedEvaluationOutcome(result=result))


def _sha256(value: object) -> str:
    if not isinstance(value, str) or not fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Invalid SHA-256 pin")
    return value


def _identifier(value: object) -> UUID:
    if not isinstance(value, str):
        raise ValueError("Malformed scoped identifier")
    parsed = UUID(value)
    if str(parsed) != value:
        raise ValueError("Malformed scoped identifier")
    return parsed


def _receipt(raw: dict) -> ExecutionReceipt:
    if not isinstance(raw, dict) or set(raw) != {field.name for field in fields(ExecutionReceipt)}:
        raise ValueError("Malformed execution receipt")
    receipt = dict(raw)
    for name in ("stdout", "stderr", "artifact"):
        receipt[name] = Output(**receipt[name])
        if Output.capture(receipt[name].text.encode("utf-8")) != receipt[name]:
            raise ValueError("Invalid captured output")
    if type(receipt["exit_code"]) is not int:
        raise ValueError("Invalid exit code")
    for name in ("cpu_time_ns", "memory_bytes", "upper_used_bytes"):
        if receipt[name] is not None and (type(receipt[name]) is not int or receipt[name] < 0):
            raise ValueError("Invalid resource evidence")
    if receipt["retained_artifact"] is not None:
        receipt["retained_artifact"] = RetainedArtifact(**receipt["retained_artifact"])
    return ExecutionReceipt(**receipt)


def work_restricted_evaluation(transport, *, scope: Scope, worker_id: str, python_image_digest: str | None = None) -> bool:
    """Claim and process at most one comparison on the private evaluator service."""
    claimed = transport.claim_evaluation(worker_id)
    if claimed is None:
        return False
    job_id, fence = _identifier(claimed["id"]), claimed["fence"]
    if type(fence) is not int or fence < 1:
        raise ValueError("Invalid evaluator lease fence")

    try:
        plan_id, comparison_id = _identifier(claimed["plan_id"]), _identifier(claimed["comparison_id"])
        plan_sha = _sha256(claimed["plan_sha256"])
        dimensions, rows, labels = (claimed[key] for key in ("feature_names", "rows", "labels"))
        input_sha = _sha256(claimed["input_sha256"])
        if (not isinstance(dimensions, list) or not 1 <= len(dimensions) <= 8
                or not all(isinstance(name, str) and fullmatch(r"[a-z][a-z0-9_]{0,31}", name) for name in dimensions)
                or len(set(dimensions)) != len(dimensions)
                or not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
                or not isinstance(labels, list) or len(labels) != len(rows)
                or not all(type(label) is bool for label in labels)):
            raise ValueError("Invalid development cohort")
        decision_packet(tuple(dimensions), rows)
        if fingerprint({"feature_names": dimensions, "labels": labels, "input_sha256": input_sha}) != _sha256(
            claimed["evaluation_sha256"]
        ):
            raise ValueError("Development cohort pin mismatch")
        for key in ("runtime_version", "image_digest"):
            if not isinstance(claimed[key], str) or not claimed[key]:
                raise ValueError("Invalid runtime pin")
        baseline, candidate = claimed["baseline"], claimed["candidate"]
        if not isinstance(baseline, dict) or not isinstance(candidate, dict):
            raise ValueError("Invalid workspace manifest")
        pair = claimed["pair"]
        lease = RestrictedEvaluationLease(
            scope, plan_id, comparison_id, job_id, worker_id, fence, plan_sha,
            _sha256(claimed["baseline_receipt_sha256"]), _sha256(claimed["candidate_receipt_sha256"]),
        )
        binding = (scope, plan_id, comparison_id, _sha256(claimed["baseline_version"]),
                   _sha256(claimed["candidate_version"]), tuple(dimensions), input_sha)
        profile = claimed.get("execution_profile", INTEGER_PROFILE)
        if profile == PYTHON_PROFILE:
            if (not isinstance(python_image_digest, str)
                    or not fullmatch(r"sha256:[a-f0-9]{64}", python_image_digest)
                    or claimed["image_digest"] != python_image_digest):
                raise ValueError("Python evaluation image was not independently approved")
            approval = PythonDecisionEvaluationApproval(
                *binding, _sha256(claimed["evaluation_sha256"]), claimed["runtime_version"], python_image_digest,
                lease.baseline_receipt_sha256, lease.candidate_receipt_sha256,
            )
        elif profile == INTEGER_PROFILE:
            approval = RestrictedCandidateApproval(*binding, claimed["runtime_version"], claimed["image_digest"])
        else:
            raise ValueError("Unknown execution profile")
        assignment = RestrictedEvaluationAssignment(
            lease, plan_sha, approval,
            baseline, candidate, RestrictedCandidateReceipts(
                _receipt(pair["baseline"]), _receipt(pair["candidate"]),
            ),
            tuple(DecisionCase(features=row, expected=label) for row, label in zip(rows, labels, strict=True)),
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        transport.finish_evaluation(job_id, worker_id, fence, error="restricted_evaluation_invalid_assignment")
        return True

    def is_active(lease):
        return transport.evaluation_active(lease.job_id, lease.worker_id, lease.fence)

    def complete(lease, outcome):
        if outcome.result is None:
            return transport.finish_evaluation(lease.job_id, lease.worker_id, lease.fence, error=outcome.error_code)
        scores = asdict(outcome.result)
        del scores["cases"]
        return transport.finish_evaluation(lease.job_id, lease.worker_id, lease.fence, scores=scores)

    evaluate_restricted_assignment(assignment, is_active=is_active, complete=complete)
    return True


class RestrictedEvaluationPoller:
    """Report scoped availability only after the dedicated evaluator poll succeeds."""

    def __init__(self, transport, *, scope: Scope, worker_id: str, python_image_digest: str | None = None,
                 clock=time.monotonic):
        self._transport = transport
        self._scope = scope
        self._worker_id = worker_id
        self._python_image_digest = python_image_digest
        self._approve_next = (transport.approve_next_successor
                              if hasattr(type(transport), "approve_next_successor") else None)
        self._clock = clock
        self._ready = None
        self._next_heartbeat = 0.0

    def _record(self, ready):
        now = self._clock()
        if ready != self._ready or now >= self._next_heartbeat:
            self._transport.record_readiness(evaluating=True, ready=ready)
            self._ready = ready
            self._next_heartbeat = now + 10

    def __call__(self):
        try:
            failed = (self._transport.fail_expired_evaluations()
                      if hasattr(type(self._transport), "fail_expired_evaluations") else 0)
            worked = work_restricted_evaluation(
                self._transport, scope=self._scope, worker_id=self._worker_id, python_image_digest=self._python_image_digest,
            ) or bool(failed)
            if self._approve_next is not None:
                if self._python_image_digest is not None:
                    from ..orchestration.python_admission import python_proposal_digest

                    worked = self._approve_next(validate_python_proposal=python_proposal_digest) or worked
                else:
                    worked = self._approve_next() or worked
        except Exception:
            # Preserve the original poll failure. A disconnected worker cannot
            # reliably revoke its previous write; the DB expires it by TTL.
            try:
                self._record(False)
            except Exception:
                logging.warning("Restricted evaluator could not clear its readiness.")
            raise
        self._record(True)
        return worked
