"""Evaluator-only scoring over sealed, versioned prediction objects.

The evaluator role must separately resolve the development cohort, the approved
environment and comparison, and the fenced runner's exact two receipt digests.
This module neither publishes scores nor creates authority for a comparison.
"""

from dataclasses import asdict, dataclass
from hashlib import sha256
from io import BytesIO
from uuid import UUID

from ..api.object_storage import ObjectRef
from ..experiments.research_environment import RESOURCE_PROFILE, ResearchEnvironment
from ..experiments.research_objects import check_evaluation_capacity
from ..kernel import Scope, fingerprint
from .research_metrics import (
    MAX_ABS_NUMERIC_VALUE, MAX_K, MAX_RELEVANCE, ResearchMetricResult, ResearchMetricSpec,
    _id, _number, _ranking, _regression, _rows, _sha, _strict_json,
)


# Exact scalar file protocol implemented by _read_predictions and _regression.
# Length is bound to the independently resolved development cohort, not guessed
# from the candidate output. Ranking retains its separate existing contract.
OBJECT_NUMERIC_EVALUATOR_VERSION = "object-numeric-v1"
OBJECT_SCALAR_PREDICTION_SCHEMA_SHA256 = fingerprint({
    "schema": "object-scalar-predictions-v1",
    "encoding": "utf-8",
    "format": "strict-json",
    "shape": "ordered-array",
    "length": "exact-development-cohort-size",
    "item": {"type": "number", "finite": True, "max_absolute_value": MAX_ABS_NUMERIC_VALUE},
})


@dataclass(frozen=True, slots=True)
class ObjectMetricApproval:
    """Exact development authorization resolved independently of guest output."""

    spec: ResearchMetricSpec
    scope: Scope
    development_split_id: UUID
    environment_sha256: str
    input_sha256: str
    protected_cohort_sha256: str
    runtime_version: str
    baseline_version: str
    candidate_version: str
    baseline_receipt_sha256: str
    candidate_receipt_sha256: str
    ranking_output_limit: int | None = None


@dataclass(frozen=True, slots=True)
class ObjectMetricLane:
    """The metric-facing portion of a fenced runner receipt, never guest metadata."""

    scope: Scope
    attempt_id: UUID
    workspace_version_sha256: str
    environment_sha256: str
    input_sha256: str
    runtime_version: str
    image_digest: str
    exit_code: int
    predictions: ObjectRef

    @property
    def receipt_sha256(self):
        return fingerprint({
            "schema": "object-research-metric-lane-v1",
            "workspace_id": str(self.scope.workspace_id),
            "project_id": str(self.scope.project_id),
            "attempt_id": str(self.attempt_id),
            "workspace_version_sha256": self.workspace_version_sha256,
            "environment_sha256": self.environment_sha256,
            "input_sha256": self.input_sha256,
            "runtime_version": self.runtime_version,
            "image_digest": self.image_digest,
            "exit_code": self.exit_code,
            "predictions": asdict(self.predictions),
        })


def object_input_sha256(environment: ResearchEnvironment):
    """Digest of ordered logical dataset, version, checksum, and schema pins."""
    if type(environment) is not ResearchEnvironment or environment.profile != RESOURCE_PROFILE:
        raise ValueError("Expected the object-backed environment")
    return fingerprint({
        "schema": "object-research-input-v1",
        "datasets": [handle.canonical() for handle in environment.datasets],
    })


def _valid_split(split_id):
    return type(split_id) is UUID and split_id.int != 0


def _scope_matches(scope, environment):
    return type(scope) is Scope and (scope.workspace_id, scope.project_id) == (
        environment.workspace_id, environment.project_id,
    )


def _prepare_cases(environment, spec, cases, output_limit):
    if (type(spec) is not ResearchMetricSpec or not _rows(cases)
            or not 1 <= len(cases) <= environment.resources.max_evaluation_samples):
        raise ValueError("Invalid approved development sample sequence")
    ranking = spec.k is not None
    if output_limit is not None and (
        not ranking or type(output_limit) is not int or not spec.k <= output_limit <= MAX_K
    ):
        raise ValueError("Invalid approved ranked-output limit")
    keys = {"sample_id", "target"} | ({"candidate_ids"} if ranking else set())
    sample_ids, labels, candidate_sets = [], [], []
    total_case_bytes = 2  # enclosing JSON array
    for index, case in enumerate(cases):
        if type(case) is not dict or case.keys() != keys or not _id(case["sample_id"]):
            raise ValueError("Invalid approved development case")
        sample_ids.append(case["sample_id"])
        target = case["target"]
        if ranking:
            items = case["candidate_ids"]
            if (not _rows(items) or not 1 <= len(items) <= environment.resources.max_candidates_per_sample
                    or not all(_id(item) for item in items) or len(set(items)) != len(items)):
                raise ValueError("Invalid approved public candidate universe")
            candidates = set(items)
            if (type(target) is not dict or not 1 <= len(target) <= len(candidates)
                    or not all(_id(item) and item in candidates and type(grade) is int
                               and 0 <= grade <= MAX_RELEVANCE for item, grade in target.items())
                    or not any(target.values())):
                raise ValueError("Invalid protected development relevance")
        elif not _number(target):
            raise ValueError("Invalid protected development target")
        # Check each new row before retaining its candidate set. This keeps an
        # oversized aggregate from allocating all hash sets before rejection.
        total_case_bytes += check_evaluation_capacity(environment, cases=[case]) - 2 + bool(index)
        if total_case_bytes > environment.resources.max_evaluation_bytes:
            raise ValueError("Evaluation data exceeds the independently approved byte limit")
        if ranking:
            candidate_sets.append(candidates)
        labels.append(target)
    if len(set(sample_ids)) != len(sample_ids):
        raise ValueError("Duplicate approved development sample")
    return sample_ids, labels, candidate_sets


def _cohort_digest(environment, spec, split_id, sample_ids, labels, candidate_sets):
    return fingerprint({
        "schema": "object-development-cohort-v1",
        "environment_sha256": environment.environment_sha256,
        "input_sha256": object_input_sha256(environment),
        "development_split_id": str(split_id),
        "metric": spec.metric, "k": spec.k,
        "sample_ids": sample_ids, "targets": labels,
        "candidate_ids": [sorted(items) for items in candidate_sets],
    })


def object_development_cohort_sha256(*, environment, spec, development_split_id, cases):
    if not _valid_split(development_split_id):
        raise ValueError("Expected a trusted development split identity")
    object_input_sha256(environment)
    prepared = _prepare_cases(environment, spec, cases, None)
    return _cohort_digest(environment, spec, development_split_id, *prepared)


def _verify_lane(lane, expected_version, expected_receipt, approval, environment):
    if (type(lane) is not ObjectMetricLane or not _scope_matches(lane.scope, environment)
            or not _valid_split(lane.attempt_id)
            or (lane.workspace_version_sha256, lane.environment_sha256, lane.input_sha256) != (
                expected_version, approval.environment_sha256, approval.input_sha256,
            )
            or (lane.runtime_version, lane.image_digest) != (approval.runtime_version, environment.image_digest)
            or type(lane.exit_code) is not int or lane.exit_code != 0):
        raise ValueError("Guest receipt does not match the independently approved execution")
    ref = lane.predictions
    if (type(ref) is not ObjectRef or not _sha(ref.sha256)
            or type(ref.size_bytes) is not int or not 1 <= ref.size_bytes <= environment.resources.max_prediction_bytes
            or type(ref.version_id) is not str or not 1 <= len(ref.version_id) <= 1024
            or ref.version_id.lower() == "null" or not ref.version_id.isprintable()):
        raise ValueError("Invalid versioned prediction reference")
    key = (f"research-results/{lane.scope.workspace_id}/{lane.scope.project_id}/"
           f"{lane.attempt_id}/predictions/{ref.sha256}")
    if (ref.bucket, ref.key) != ("ar-artifacts", key) or lane.receipt_sha256 != expected_receipt:
        raise ValueError("Prediction reference does not match the scoped receipt pin")
    return ref


class _PredictionBuffer(BytesIO):
    def __init__(self, byte_count):
        super().__init__()
        self._byte_count = byte_count

    def write(self, data):
        if self.tell() + len(data) > self._byte_count:
            raise ValueError("Prediction transfer exceeded the approved object size")
        return super().write(data)


def _read_predictions(store, ref, max_bytes, samples):
    with _PredictionBuffer(ref.size_bytes) as sink:
        store.copy_verified(ref, sink, max_bytes=max_bytes)
        data = sink.getvalue()
    if len(data) != ref.size_bytes or sha256(data).hexdigest() != ref.sha256:
        raise ValueError("Prediction bytes do not match the sealed object reference")
    try:
        predictions = _strict_json(data.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ValueError("Prediction object is not UTF-8 JSON") from exc
    if type(predictions) is not list or len(predictions) != samples:
        raise ValueError("Expected one prediction or ranking per approved sample")
    return predictions


def compare_object_research_metrics(*, approval, environment, baseline, candidate, cases, store):
    """Validate evaluator-owned pins; compute metrics without reading console logs or models."""
    input_sha256 = object_input_sha256(environment)
    if (type(approval) is not ObjectMetricApproval or not _scope_matches(approval.scope, environment)
            or not _valid_split(approval.development_split_id)
            or not all(_sha(value) for value in (
                approval.environment_sha256, approval.input_sha256, approval.protected_cohort_sha256,
                approval.baseline_version, approval.candidate_version,
                approval.baseline_receipt_sha256, approval.candidate_receipt_sha256,
            ))
            or approval.environment_sha256 != environment.environment_sha256
            or approval.input_sha256 != input_sha256
            or approval.baseline_version == approval.candidate_version
            or approval.baseline_receipt_sha256 == approval.candidate_receipt_sha256
            or type(approval.runtime_version) is not str or not 1 <= len(approval.runtime_version) <= 240):
        raise ValueError("Invalid object-backed research metric approval")
    spec = approval.spec
    sample_ids, targets, candidates = _prepare_cases(environment, spec, cases, approval.ranking_output_limit)
    if _cohort_digest(environment, spec, approval.development_split_id, sample_ids, targets, candidates
                      ) != approval.protected_cohort_sha256:
        raise ValueError("Development cohort does not match the independent approval")
    refs = [
        _verify_lane(lane, version, receipt, approval, environment)
        for lane, version, receipt in (
            (baseline, approval.baseline_version, approval.baseline_receipt_sha256),
            (candidate, approval.candidate_version, approval.candidate_receipt_sha256),
        )
    ]
    if baseline.attempt_id == candidate.attempt_id:
        raise ValueError("Both lanes must have distinct fenced execution attempts")
    scores = []
    for ref in refs:
        predictions = _read_predictions(store, ref, environment.resources.max_prediction_bytes, len(sample_ids))
        scores.append(_ranking(predictions, targets, candidates, spec, approval.ranking_output_limit or spec.k)
                      if spec.k is not None else _regression(predictions, targets, spec.metric))
    delta = scores[1] - scores[0]
    return ResearchMetricResult(
        metric=spec.metric, k=spec.k, direction=spec.direction, samples=len(sample_ids),
        baseline_score=scores[0], candidate_score=scores[1], candidate_minus_baseline=delta,
        improvement=delta if spec.k is not None else -delta,
        baseline_receipt_sha256=approval.baseline_receipt_sha256,
        candidate_receipt_sha256=approval.candidate_receipt_sha256,
    )

