"""Independent, bounded scoring for controlled Python decision workspaces."""

import json
from dataclasses import dataclass
from hashlib import sha256
from re import fullmatch
from uuid import UUID

from ..experiments.python_workspace import PYTHON_PROFILE, python_workspace_provenance
from ..experiments.restricted_candidate import RestrictedCandidateReceipts
from ..experiments.restricted_decision import decision_packet
from ..experiments.sandbox import ExecutionReceipt, Output
from ..kernel import Scope, fingerprint
from .decision_rules import DecisionCase
from .restricted_feedback import RestrictedDevelopmentResult

PYTHON_DECISION_CRITERION = "exact-boolean-match-v1"


@dataclass(frozen=True)
class PythonDecisionEvaluationApproval:
    """Pins from the scoped evaluator claim and the preapproved private cohort."""

    scope: Scope
    plan_id: UUID
    comparison_id: UUID
    baseline_version: str
    candidate_version: str
    feature_names: tuple[str, ...]
    input_sha256: str
    evaluation_sha256: str
    runtime_version: str
    image_digest: str
    baseline_receipt_sha256: str
    candidate_receipt_sha256: str
    profile: str = PYTHON_PROFILE
    criterion: str = PYTHON_DECISION_CRITERION


def _score_lane(
    receipt: ExecutionReceipt, *, approval: PythonDecisionEvaluationApproval, manifest: dict,
    workspace_version: str, receipt_sha256: str, packet: bytes, labels: tuple[bool, ...],
) -> int:
    if fingerprint(receipt.serialize()) != receipt_sha256:
        raise ValueError("Execution receipt doesn't match the durable evidence pin")
    if (receipt.runtime_version, receipt.image_digest) != (approval.runtime_version, approval.image_digest):
        raise ValueError("Execution receipt uses an unapproved runtime or image")
    if type(receipt.exit_code) is not int or receipt.exit_code != 0 or receipt.stderr.text:
        raise ValueError("Python workspace execution did not finish cleanly")
    if receipt.retained_artifact is not None:
        raise ValueError("Python workspace returned an unapproved artifact")
    for output in (receipt.stdout, receipt.stderr, receipt.artifact):
        if not isinstance(output, Output) or Output.capture(output.text.encode("utf-8")) != output:
            raise ValueError("Execution output checksum or length doesn't match")
    expected = python_workspace_provenance(manifest, expected_version=workspace_version, input_bytes=packet)
    if json.loads(receipt.artifact.text) != expected:
        raise ValueError("Execution provenance doesn't match the approved workspace and public packet")
    rows = receipt.stdout.text.splitlines()
    if (len(rows) != len(labels) or any(item not in ("0", "1") for item in rows)
            or receipt.stdout.text != "\n".join(rows) + "\n"):
        raise ValueError("Python workspace must return exactly one newline-terminated decision bit per row")
    return sum((item == "1") == expected for item, expected in zip(rows, labels, strict=True))


def score_python_decision_development(
    *, approval: PythonDecisionEvaluationApproval, baseline: dict, candidate: dict,
    receipts: RestrictedCandidateReceipts, development_cases: tuple[DecisionCase, ...],
) -> RestrictedDevelopmentResult:
    """Validate scope-bound evidence without executing or importing the workspace.

    The caller must load the claim and receipt pins via the independently
    fenced evaluator role, and pass only its protected development cohort.
    Never pass a holdout here; this method returns development aggregates
    suitable for a bounded adaptive loop, not an independent holdout verdict.
    """
    if approval.profile != PYTHON_PROFILE or approval.criterion != PYTHON_DECISION_CRITERION:
        raise ValueError("Unapproved Python evaluation profile or criterion")
    if approval.baseline_version == approval.candidate_version:
        raise ValueError("The candidate must be distinct from the baseline")
    names = approval.feature_names
    if (not 1 <= len(names) <= 8 or len(set(names)) != len(names)
            or any(not isinstance(name, str) or not fullmatch(r"[a-z][a-z0-9_]{0,31}", name) for name in names)):
        raise ValueError("Invalid Python feature names")
    if not 1 <= len(development_cases) <= 200:
        raise ValueError("Invalid Python development cohort size")
    labels = tuple(case.expected for case in development_cases)
    if any(type(label) is not bool for label in labels):
        raise ValueError("Invalid Python development cohort labels")
    packet = decision_packet(names, [dict(case.features) for case in development_cases])
    input_sha = sha256(packet).hexdigest()
    if input_sha != approval.input_sha256:
        raise ValueError("Development features don't match the approved public packet")
    if fingerprint({"feature_names": list(names), "labels": list(labels), "input_sha256": input_sha}) != approval.evaluation_sha256:
        raise ValueError("Protected development labels don't match the approved cohort")

    baseline_correct = _score_lane(
        receipts.baseline, approval=approval, manifest=baseline, workspace_version=approval.baseline_version,
        receipt_sha256=approval.baseline_receipt_sha256, packet=packet, labels=labels,
    )
    candidate_correct = _score_lane(
        receipts.candidate, approval=approval, manifest=candidate, workspace_version=approval.candidate_version,
        receipt_sha256=approval.candidate_receipt_sha256, packet=packet, labels=labels,
    )
    return RestrictedDevelopmentResult(
        cases=len(labels), baseline_correct=baseline_correct, candidate_correct=candidate_correct,
        baseline_receipt_sha256=approval.baseline_receipt_sha256,
        candidate_receipt_sha256=approval.candidate_receipt_sha256,
    )
