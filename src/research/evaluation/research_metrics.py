"""Evaluator-only regression and retrieval metrics over pinned guest predictions."""

import json
from dataclasses import dataclass
from hashlib import sha256
from math import fsum, isfinite, log2, sqrt, ulp
from re import fullmatch
from typing import Literal

from ..experiments.sandbox import ExecutionReceipt, Output
from ..kernel import fingerprint

Metric = Literal["mae", "rmse", "recall_at_k", "ndcg_at_k"]
Direction = Literal["minimize", "maximize"]
MAX_SAMPLES = 200
MAX_CANDIDATES_PER_SAMPLE = 1_000
MAX_K = 100
MAX_PUBLIC_INPUT_BYTES = 64 * 1024
MAX_ABS_NUMERIC_VALUE = 10**12
MAX_REGRESSION_ERROR = 2 * MAX_ABS_NUMERIC_VALUE
MAX_RELEVANCE = 30
_OMITTED = object()


@dataclass(frozen=True)
class ResearchMetricSpec:
    metric: Metric
    k: int | None = None

    def __post_init__(self):
        if self.metric in ("mae", "rmse"):
            if self.k is not None:
                raise ValueError("Regression metrics do not accept a cutoff")
        elif self.metric in ("recall_at_k", "ndcg_at_k"):
            if type(self.k) is not int or not 1 <= self.k <= MAX_K:
                raise ValueError("Ranking metrics require an approved cutoff between 1 and 100")
        else:
            raise ValueError("Unknown deterministic research metric")

    @property
    def direction(self) -> Direction:
        return "minimize" if self.metric in ("mae", "rmse") else "maximize"


def valid_metric_comparison(spec, baseline, candidate, delta, *, improvement=_OMITTED) -> bool:
    """Validate evaluator aggregates without widening admissible inputs or predictions."""
    upper = MAX_REGRESSION_ERROR if spec.direction == "minimize" else 1
    if not all(type(value) in (int, float) and 0 <= value <= upper for value in (baseline, candidate)):
        return False
    expected = candidate - baseline
    tolerance = 8 * ulp(1.0) * max(1, baseline, candidate)

    def consistent(value, measured):
        return (type(value) in (int, float) and -upper <= value <= upper
                and (value > 0) == (measured > 0) and (value < 0) == (measured < 0)
                and abs(value - measured) <= tolerance)

    return consistent(delta, expected) and (improvement is _OMITTED or consistent(
        improvement, expected if spec.direction == "maximize" else -expected))


@dataclass(frozen=True)
class ResearchMetricApproval:
    """Trusted approval pins loaded independently of the guest."""

    spec: ResearchMetricSpec
    profile: str
    runtime_version: str
    image_digest: str
    input_sha256: str
    protected_cohort_sha256: str
    baseline_version: str
    candidate_version: str
    ranking_output_limit: int | None = None


@dataclass(frozen=True)
class ResearchMetricLane:
    """Expected hashes come from the trusted runner's scoped, fenced handoff."""

    workspace_version_sha256: str
    receipt_sha256: str
    provenance_sha256: str
    receipt: ExecutionReceipt


@dataclass(frozen=True)
class ResearchMetricResult:
    metric: Metric
    k: int | None
    direction: Direction
    samples: int
    baseline_score: float
    candidate_score: float
    candidate_minus_baseline: float
    improvement: float
    baseline_receipt_sha256: str
    candidate_receipt_sha256: str


def protected_cohort_sha256(*, spec: ResearchMetricSpec, input_sha256: str, sample_ids,
                            protected_labels, public_candidate_ids=None) -> str:
    """Pin the evaluator's ordered targets, metric, and approved public corpus."""
    return fingerprint({
        "schema": "protected-research-metrics-v1", "metric": spec.metric, "k": spec.k,
        "input_sha256": input_sha256, "sample_ids": list(sample_ids),
        "protected_labels": list(protected_labels),
        "public_candidate_ids": None if public_candidate_ids is None else
            [sorted(ids) for ids in public_candidate_ids],
    })


def _sha(value) -> bool:
    return isinstance(value, str) and fullmatch(r"[0-9a-f]{64}", value) is not None


def _id(value) -> bool:
    return isinstance(value, str) and fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,79}", value) is not None


def _number(value) -> bool:
    return (type(value) in (int, float) and -MAX_ABS_NUMERIC_VALUE <= value <= MAX_ABS_NUMERIC_VALUE
            and isfinite(value))


def _rows(value) -> bool:
    return isinstance(value, (list, tuple))


def _strict_json(text):
    def object_from_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("JSON object has duplicate keys")
            result[key] = value
        return result

    def reject_constant(_):
        raise ValueError("JSON contains non-finite values")

    def finite_float(raw):
        value = float(raw)
        if not isfinite(value):
            reject_constant(raw)
        return value

    try:
        return json.loads(text, object_pairs_hook=object_from_pairs, parse_constant=reject_constant,
                          parse_float=finite_float)
    except (RecursionError, ValueError) as exc:
        raise ValueError("Invalid prediction or provenance JSON") from exc


def _verify_lane(lane, expected_version, approval):
    receipt = lane.receipt
    if (lane.workspace_version_sha256 != expected_version
            or not _sha(lane.receipt_sha256) or not _sha(lane.provenance_sha256)
            or (receipt.runtime_version, receipt.image_digest) != (approval.runtime_version, approval.image_digest)):
        raise ValueError("Execution evidence does not match the independent approval")
    if type(receipt.exit_code) is not int or receipt.exit_code != 0 or receipt.stderr.text:
        raise ValueError("Guest did not finish cleanly")
    if receipt.retained_artifact is not None:
        raise ValueError("Unexpected retained guest artifact")
    for item in (receipt.stdout, receipt.stderr, receipt.artifact):
        if not isinstance(item, Output) or Output.capture(item.text.encode("utf-8")) != item:
            raise ValueError("Guest output checksum or byte count is invalid")
    if fingerprint(receipt.serialize()) != lane.receipt_sha256:
        raise ValueError("Guest receipt does not match the durable receipt pin")

    proof = _strict_json(receipt.artifact.text)
    if (not isinstance(proof, dict) or proof.get("profile") != approval.profile
            or proof.get("workspace_version_sha256") != expected_version
            or proof.get("input_sha256") != approval.input_sha256
            or fingerprint(proof) != lane.provenance_sha256):
        raise ValueError("Execution provenance does not match the trusted runner handoff")
    predictions = _strict_json(receipt.stdout.text)
    if not isinstance(predictions, list):
        raise ValueError("Guest must return a JSON array of predictions, not a reported metric")
    return predictions


def _regression(predictions, labels, metric):
    if not all(_number(value) for value in predictions):
        raise ValueError("Expected bounded numeric predictions")
    errors = (abs(actual - expected) for actual, expected in zip(predictions, labels, strict=True))
    if metric == "mae":
        return fsum(errors) / len(labels)
    return sqrt(fsum(error * error for error in errors) / len(labels))


def _ranking(predictions, labels, candidate_sets, spec, output_limit):
    scores = []
    for predicted, relevance, candidates in zip(predictions, labels, candidate_sets, strict=True):
        if (not isinstance(predicted, list) or len(predicted) > output_limit
                or not all(_id(item) and item in candidates for item in predicted)
                or len(set(predicted)) != len(predicted)):
            raise ValueError("Expected bounded, unique ranked identifiers from the approved public corpus")
        predicted = predicted[:spec.k]
        if spec.metric == "recall_at_k":
            scores.append(sum(relevance.get(item, 0) > 0 for item in predicted)
                          / sum(grade > 0 for grade in relevance.values()))
        else:
            def dcg(grades):
                return fsum((2**grade - 1) / log2(rank + 2) for rank, grade in enumerate(grades))

            ideal = sorted(relevance.values(), reverse=True)[:spec.k]
            scores.append(dcg(relevance.get(item, 0) for item in predicted) / dcg(ideal))
    return fsum(scores) / len(scores)


def compare_research_metrics(
    *, approval: ResearchMetricApproval, baseline: ResearchMetricLane, candidate: ResearchMetricLane,
    public_input: bytes, sample_ids, protected_labels, public_candidate_ids=None,
) -> ResearchMetricResult:
    """Verify two lanes and compute aggregate metrics; never execute guest code.

    Stdout is a JSON array ordered by the approved sample sequence. Regression
    yields a scalar per sample; retrieval yields a list of ranked, public IDs
    per sample. Relevance is private graded integer data (zero = irrelevant).
    Recall and NDCG are macro-averaged; each sample must have a relevant item.
    The caller must keep labels and this evaluator off the execution worker.
    """
    if (not isinstance(approval.spec, ResearchMetricSpec)
            or not all(_sha(value) for value in (approval.input_sha256, approval.protected_cohort_sha256,
                                                 approval.baseline_version, approval.candidate_version))
            or approval.baseline_version == approval.candidate_version
            or not all(isinstance(value, str) and 1 <= len(value) <= 240
                       for value in (approval.profile, approval.runtime_version, approval.image_digest))):
        raise ValueError("Invalid research metric approval")
    if (type(public_input) is not bytes or not 1 <= len(public_input) <= MAX_PUBLIC_INPUT_BYTES
            or sha256(public_input).hexdigest() != approval.input_sha256):
        raise ValueError("Public feature packet does not match the approved digest")
    if (not _rows(sample_ids) or not 1 <= len(sample_ids) <= MAX_SAMPLES
            or not all(_id(sample) for sample in sample_ids) or len(set(sample_ids)) != len(sample_ids)
            or not _rows(protected_labels) or len(protected_labels) != len(sample_ids)):
        raise ValueError("Invalid approved sample sequence")
    spec = approval.spec
    ranking = spec.direction == "maximize"
    limit = approval.ranking_output_limit
    if limit is not None and (not ranking or type(limit) is not int or not spec.k <= limit <= MAX_K):
        raise ValueError("Invalid approved ranked-output limit")
    candidate_sets = None
    if ranking:
        if not _rows(public_candidate_ids) or len(public_candidate_ids) != len(sample_ids):
            raise ValueError("Ranking requires an approved public ID set per sample")
        candidate_sets = []
        for universe, grades in zip(public_candidate_ids, protected_labels, strict=True):
            if (not _rows(universe) or not 1 <= len(universe) <= MAX_CANDIDATES_PER_SAMPLE
                    or not all(_id(item) for item in universe) or len(set(universe)) != len(universe)):
                raise ValueError("Invalid approved public ID set")
            candidates = set(universe)
            if (not isinstance(grades, dict) or not 1 <= len(grades) <= len(candidates)
                    or not all(_id(item) and item in candidates and type(grade) is int
                               and 0 <= grade <= MAX_RELEVANCE for item, grade in grades.items())
                    or not any(grades.values())):
                raise ValueError("Invalid protected relevance grades")
            candidate_sets.append(candidates)
    elif public_candidate_ids is not None or not all(_number(target) for target in protected_labels):
        raise ValueError("Invalid protected numeric labels")
    if protected_cohort_sha256(
        spec=spec, input_sha256=approval.input_sha256, sample_ids=sample_ids, protected_labels=protected_labels,
        public_candidate_ids=public_candidate_ids,
    ) != approval.protected_cohort_sha256:
        raise ValueError("Protected metric cohort does not match the approved digest")

    scores = []
    for lane, version in ((baseline, approval.baseline_version), (candidate, approval.candidate_version)):
        predictions = _verify_lane(lane, version, approval)
        if len(predictions) != len(sample_ids):
            raise ValueError("Expected one prediction or ranking per approved sample")
        scores.append(_ranking(predictions, protected_labels, candidate_sets, spec, limit or spec.k) if ranking
                      else _regression(predictions, protected_labels, spec.metric))

    delta = scores[1] - scores[0]
    return ResearchMetricResult(
        metric=spec.metric, k=spec.k, direction=spec.direction, samples=len(sample_ids),
        baseline_score=scores[0], candidate_score=scores[1], candidate_minus_baseline=delta,
        improvement=delta if ranking else -delta,
        baseline_receipt_sha256=baseline.receipt_sha256, candidate_receipt_sha256=candidate.receipt_sha256,
    )
