"""Compare metadata already obtained from a disposable QA evaluator.

The fixture owner supplies trusted bindings and settled results. This helper
does not read objects, access PostgreSQL, start a sandbox, or assign a score.
It cannot establish persistence, lease validity, or where evidence came from.
"""

from dataclasses import dataclass
from re import fullmatch
from uuid import UUID

from research.api.object_storage import ObjectRef
from research.evaluation.object_research_metrics import ObjectMetricApproval, _verify_lane
from research.evaluation.research_metrics import (
    MAX_ABS_NUMERIC_VALUE, ResearchMetricResult, ResearchMetricSpec, valid_metric_comparison,
)
from research.kernel import Scope
from research.persistence.object_result_transport import (
    OBJECT_EXECUTION_PROFILE, _expected_attempt, _scoped_environment, decode_object_metric_lane,
)


@dataclass(frozen=True)
class RoundEvidence:
    comparison_id: UUID
    execution_job_id: UUID
    evaluation_contract_sha256: str
    feature_object_sha256: str  # fingerprint of the complete immutable object reference
    baseline_contract_sha256: str
    claim: dict
    result: ResearchMetricResult


def _digest(value):
    return type(value) is str and fullmatch(r"[0-9a-f]{64}", value) is not None


def _nonzero(value):
    return type(value) is UUID and value.int != 0


def verify_two_rounds(scope, plan_id, earlier, successor, *, parent_version):
    """Reject mismatched evaluator lineage before classifying a UI comparison."""
    if type(scope) is not Scope or not _nonzero(plan_id):
        raise ValueError("Missing exact QA plan scope.")

    def verify_round(round_):
        if type(round_) is not RoundEvidence or not _nonzero(round_.comparison_id) or not _nonzero(round_.execution_job_id):
            raise ValueError("Missing exact QA round binding.")
        claim, result = round_.claim, round_.result
        if (type(result) is not ResearchMetricResult or claim.get("execution_profile") != OBJECT_EXECUTION_PROFILE
                or type(claim.get("fence")) is not int or claim["fence"] < 1
                or not all(_digest(value) for value in (
                    round_.feature_object_sha256, round_.evaluation_contract_sha256, round_.baseline_contract_sha256,
                    claim["protected_cohort_sha256"], claim["baseline_version"], claim["candidate_version"],
                    claim["baseline_receipt_sha256"], claim["candidate_receipt_sha256"],
                ))):
            raise ValueError("Invalid scoped evaluator evidence.")
        evaluation = UUID(claim["id"])
        split = UUID(claim["development_split_id"])
        if not _nonzero(split) or not _nonzero(evaluation):
            raise ValueError("Missing exact evaluation job or development split.")
        env = _scoped_environment(claim, scope)
        case_ref = ObjectRef(**claim["case_object"])
        if (case_ref.bucket != "ar-benchmarks" or not _digest(case_ref.sha256)
                or type(case_ref.size_bytes) is not int or not 1 <= case_ref.size_bytes <= env.resources.max_evaluation_bytes
                or type(case_ref.version_id) is not str or not case_ref.version_id.isprintable()
                or not case_ref.version_id.strip() or case_ref.version_id.strip().lower() == "null" or not case_ref.key):
            raise ValueError("Missing exact immutable development case object.")
        spec = ResearchMetricSpec(claim["metric"], claim["k"])
        approval = ObjectMetricApproval(spec, scope, split, env.environment_sha256,
            claim["input_sha256"], claim["protected_cohort_sha256"], claim["runtime_version"],
            claim["baseline_version"], claim["candidate_version"], claim["baseline_receipt_sha256"],
            claim["candidate_receipt_sha256"], ranking_output_limit=claim.get("ranking_output_limit"))
        if (type(claim.get("case_count")) is not int or type(result.samples) is not int or not 1 <= result.samples <= env.resources.max_evaluation_samples
                or (result.metric, result.k, result.direction, result.samples) != (spec.metric, spec.k, spec.direction, claim["case_count"])
                or not valid_metric_comparison(spec, result.baseline_score, result.candidate_score,
                                               result.candidate_minus_baseline, improvement=result.improvement)
                or (result.baseline_receipt_sha256, result.candidate_receipt_sha256)
                != (approval.baseline_receipt_sha256, approval.candidate_receipt_sha256)):
            raise ValueError("The score does not match the evaluator claim.")
        receipts = []
        for lane, version, digest in (("baseline", approval.baseline_version, approval.baseline_receipt_sha256),
                                      ("candidate", approval.candidate_version, approval.candidate_receipt_sha256)):
            decoded = decode_object_metric_lane(claim["pair"][lane], scope)
            if decoded.attempt_id != _expected_attempt(scope, plan_id, round_.comparison_id, lane):
                raise ValueError("The receipt is not from this round's exact attempt.")
            _verify_lane(decoded, version, digest, approval, env)
            receipts.append(digest)
        pins = (round_.evaluation_contract_sha256, round_.feature_object_sha256, round_.baseline_contract_sha256,
                approval.baseline_version, approval.environment_sha256, approval.input_sha256,
                approval.protected_cohort_sha256, approval.development_split_id, approval.runtime_version,
                spec, result.samples, approval.ranking_output_limit, case_ref, result.baseline_score)
        return pins, approval.candidate_version, receipts, (round_.comparison_id, round_.execution_job_id, evaluation)

    before, former, old_receipts, old_jobs = verify_round(earlier)
    after, revised, new_receipts, new_jobs = verify_round(successor)
    if before != after or parent_version != former or revised in (former, before[3]):
        raise ValueError("Successor changed its frozen comparison or candidate lineage.")
    if len(set(old_receipts + new_receipts)) != 4 or len(set(old_jobs + new_jobs)) != 6:
        raise ValueError("Each round must have fresh jobs and independent receipts.")


def verify_second_round_selection(scope, plan_id, earlier, successor, *, parent_version,
                                  minimum_improvement, disposition, evaluator_build_before,
                                  evaluator_build_after):
    """Check supplied build observations and the decision, not runtime or persistence."""
    if not all(_digest(value) and value != "0" * 64 for value in (evaluator_build_before, evaluator_build_after)):
        raise ValueError("Both observed evaluator builds require exact SHA-256 digests.")
    if evaluator_build_before != evaluator_build_after:
        raise ValueError("The observed evaluator build changed during the two-round QA.")
    verify_two_rounds(scope, plan_id, earlier, successor, parent_version=parent_version)
    if type(minimum_improvement) not in (int, float) or not 0 <= minimum_improvement <= MAX_ABS_NUMERIC_VALUE:
        raise ValueError("Missing bounded approved improvement threshold.")

    def meets_threshold(result):
        gain = result.baseline_score - result.candidate_score
        if result.direction == "maximize":
            gain = -gain
        return gain > 0 and gain >= minimum_improvement

    if meets_threshold(earlier.result):
        raise ValueError("The first result already met the stopping threshold.")
    expected = ({"action": "keep_candidate", "reason": "development_improvement_threshold_met"}
                if meets_threshold(successor.result) else
                {"action": "retain_baseline", "reason": "iteration_limit_without_threshold_improvement"})
    if disposition != expected:
        raise ValueError("The stored disposition disagrees with the independently scored threshold.")
