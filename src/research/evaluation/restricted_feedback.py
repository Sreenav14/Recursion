"""Evaluator-side verification and bounded development feedback."""

from dataclasses import dataclass
from hashlib import sha256

from ..experiments.restricted_decision import decision_packet
from .restricted_decision import compare_restricted_workspaces


@dataclass(frozen=True)
class RestrictedDevelopmentResult:
    cases: int
    baseline_correct: int
    candidate_correct: int
    baseline_receipt_sha256: str
    candidate_receipt_sha256: str

    def next_step(self, *, current_iteration: int, iteration_limit: int) -> str:
        if not 1 <= current_iteration <= iteration_limit:
            raise ValueError("Invalid iteration budget")
        if self.candidate_correct > self.baseline_correct:
            return "seal_candidate_for_confirmation"
        return "propose_revision" if current_iteration < iteration_limit else "retain_baseline"


def score_restricted_development(*, approval, baseline, candidate, receipts, development_cases):
    """Verify execution with evaluator-owned development labels.

    Do not call this with a holdout cohort. The return value contains only
    aggregate scores and receipt identifiers, never case-level feedback.
    """
    cases = tuple(development_cases)
    packet = decision_packet(approval.feature_names, [case.features for case in cases])
    if sha256(packet).hexdigest() != approval.input_sha256:
        raise ValueError("Evaluator cases do not match the approved input packet")
    result = compare_restricted_workspaces(
        baseline=(receipts.baseline, baseline, approval.baseline_version),
        candidate=(receipts.candidate, candidate, approval.candidate_version),
        feature_names=approval.feature_names, cases=cases,
        runtime_version=approval.runtime_version, image_digest=approval.image_digest,
    )
    return RestrictedDevelopmentResult(
        cases=result["cases"],
        baseline_correct=result["baseline"]["correct"],
        candidate_correct=result["candidate"]["correct"],
        baseline_receipt_sha256=result["baseline"]["receipt_sha256"],
        candidate_receipt_sha256=result["candidate"]["receipt_sha256"],
    )
