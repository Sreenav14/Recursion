"""Propose (never approve) a simple scalar reference from authorized training data."""
from dataclasses import dataclass, field
from hashlib import sha256
import json
from re import fullmatch
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from ..experiments.research_environment import ObjectDatasetHandle
from ..experiments.workspace import ExperimentalWorkspace, WorkspaceFile
from ..kernel import Scope, fingerprint
from ..kernel.contracts import Contract
from .development_inputs import MAX_BUNDLE_BYTES, MAX_DEVELOPMENT_CASES
from .research_metrics import ResearchMetricSpec, _id, _number, _strict_json


SCALAR_REFERENCE_FORMAT = "supervised-scalar-development-v1"


def scalar_reference_feature_schema(training_sha256):
    """Trusted import declaration; a matching hash alone is not a training grant."""
    if type(training_sha256) is not str or not fullmatch(r"[a-f0-9]{64}", training_sha256):
        raise ValueError("An exact training partition digest is required")
    return {"format": SCALAR_REFERENCE_FORMAT, "training_sha256": training_sha256}


_MAX_FEATURE_WIDTH = 64
_METHODS = {"mae": ("constant-training-median-v1", "median"), "rmse": ("constant-training-mean-v1", "fmean")}
_GUEST_SOURCE = """import hashlib
import json
from pathlib import Path
import statistics
import sys


def predict(feature_bytes):
    if hashlib.sha256(feature_bytes).hexdigest() != {feature_sha256!r}:
        raise ValueError("Unexpected development feature input")
    data = json.loads(feature_bytes)
    training = data["training"]
    bound = json.dumps(training, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if hashlib.sha256(bound).hexdigest() != {training_sha256!r}:
        raise ValueError("Unexpected training partition")
    value = statistics.{reducer}([row["target"] for row in training])
    return [value] * len(data["development"])


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise ValueError("Expected feature, prediction, and artifact paths")
    feature_bytes = Path(sys.argv[1]).read_bytes()
    Path(sys.argv[2]).write_text(json.dumps(predict(feature_bytes), allow_nan=False), encoding="utf-8")
"""


ReferenceMethod = Literal["constant-training-median-v1", "constant-training-mean-v1"]
ScalarMetric = Literal["mae", "rmse"]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


@dataclass(frozen=True, slots=True)
class ScalarReferenceManifest:
    method: ReferenceMethod
    metric: ScalarMetric
    workspace_version_sha256: str
    manifest_sha256: str
    manifest_bytes: bytes = field(repr=False)


class ScalarReferenceManifestPin(Contract):
    method: ReferenceMethod
    workspace_version_sha256: Digest
    manifest_sha256: Digest


class ScalarReferenceAttestation(Contract):
    """Verified import metadata, not approval to use the proposed comparator."""
    format: Literal["supervised-scalar-development-v1"]
    feature_sha256: Digest
    training_sha256: Digest
    training_count: Annotated[int, Field(ge=2, le=MAX_DEVELOPMENT_CASES)]
    development_count: Annotated[int, Field(ge=1, le=MAX_DEVELOPMENT_CASES)]
    mae: ScalarReferenceManifestPin
    rmse: ScalarReferenceManifestPin

    @model_validator(mode="after")
    def matches_registered_templates(self):
        for metric in ("mae", "rmse"):
            expected = _manifest_pin(scalar_reference_manifest_from_pins(
                feature_sha256=self.feature_sha256, training_sha256=self.training_sha256,
                metric=ResearchMetricSpec(metric),
            ))
            if getattr(self, metric) != expected:
                raise ValueError("The reference manifest attestation does not match the reviewed template")
        return self


@dataclass(frozen=True, slots=True)
class ScalarReferenceProposal:
    method: ReferenceMethod
    metric: ScalarMetric
    feature: ObjectDatasetHandle
    training_sha256: str
    training_count: int
    development_count: int
    workspace_version_sha256: str
    manifest_sha256: str
    manifest_bytes: bytes = field(repr=False)


def validate_scalar_reference_features(feature_bytes, authorized_training_sha256, *, expected_development_ids=None):
    """Check the explicit partition, never infer it or inspect evaluation target values."""
    if type(feature_bytes) is not bytes or not 1 <= len(feature_bytes) <= MAX_BUNDLE_BYTES:
        raise ValueError("Expected bounded supervised scalar features")
    try:
        data = _strict_json(feature_bytes.decode("ascii"))
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError("Use canonical supervised scalar feature JSON") from None
    if type(data) is not dict or set(data) != {"training", "development"} or canonical != feature_bytes:
        raise ValueError("Use only declared training rows and unlabeled development rows")
    training, development = data["training"], data["development"]
    if (type(training) is not list or not 2 <= len(training) <= MAX_DEVELOPMENT_CASES
            or type(development) is not list or not 1 <= len(development) <= MAX_DEVELOPMENT_CASES):
        raise ValueError("Provide at least two training samples and a bounded nonempty development cohort")
    ids, width = set(), None
    for is_training, rows in ((True, training), (False, development)):
        keys = {"sample_id", "features"} | ({"target"} if is_training else set())
        for row in rows:
            if (type(row) is not dict or set(row) != keys or not _id(row["sample_id"])
                    or row["sample_id"] in ids or type(row["features"]) is not list
                    or not 1 <= len(row["features"]) <= _MAX_FEATURE_WIDTH
                    or (width is not None and len(row["features"]) != width)
                    or not all(_number(number) for number in row["features"])
                    or (is_training and not _number(row["target"]))):
                raise ValueError("Training and unlabeled development rows need disjoint IDs and one bounded numeric shape")
            ids.add(row["sample_id"])
            width = len(row["features"])
    if fingerprint(training) != authorized_training_sha256:
        raise PermissionError("The training rows no longer match the authorized training partition")
    if expected_development_ids is not None and tuple(row["sample_id"] for row in development) != tuple(expected_development_ids):
        raise ValueError("Unlabeled development IDs must match the separately submitted cases in order")
    return training, development


def scalar_reference_manifest_from_pins(
    *, feature_sha256: str, training_sha256: str, metric: ResearchMetricSpec,
) -> ScalarReferenceManifest:
    """Reproduce only the reviewed source template from exact previously verified pins.

    This function cannot infer partition integrity or consent from hashes.
    Callers must match the result to the trusted import/owner-plan attestation.
    """
    if any(type(pin) is not str or not fullmatch(r"[a-f0-9]{64}", pin)
           for pin in (feature_sha256, training_sha256)):
        raise ValueError("An exact feature and training partition digest are required")
    if type(metric) is not ResearchMetricSpec or metric.metric not in _METHODS or metric.k is not None:
        raise ValueError("The scalar training reference supports independent MAE or RMSE only")
    method, reducer = _METHODS[metric.metric]
    label = "median" if reducer == "median" else "arithmetic mean"
    workspace = ExperimentalWorkspace(
        entrypoint="baseline.py",
        files=[WorkspaceFile(path="baseline.py", kind="source", content=_GUEST_SOURCE.format(
            feature_sha256=feature_sha256, training_sha256=training_sha256, reducer=reducer,
        ))],
        metric=metric.metric, baseline=f"Proposed reference: constant training-target {label}.",
        acceptance_criterion="Independently compare ordered predictions on the same frozen development cohort.",
        representative_inputs="Exact feature receipt: authorized training targets and unlabeled development features only.",
    )
    manifest = workspace.manifest()
    body = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return ScalarReferenceManifest(method, metric.metric, manifest["version_sha256"], sha256(body).hexdigest(), body)


def _manifest_pin(manifest):
    return ScalarReferenceManifestPin(method=manifest.method, workspace_version_sha256=manifest.workspace_version_sha256,
                                      manifest_sha256=manifest.manifest_sha256)


def scalar_reference_attestation_from_pins(*, feature_sha256, training_sha256, training_count, development_count):
    """Project canonical proposal pins after independently verifying the imported partitions."""
    references = {
        metric: _manifest_pin(scalar_reference_manifest_from_pins(
            feature_sha256=feature_sha256, training_sha256=training_sha256, metric=ResearchMetricSpec(metric),
        ))
        for metric in ("mae", "rmse")
    }
    return ScalarReferenceAttestation(
        format=SCALAR_REFERENCE_FORMAT, feature_sha256=feature_sha256, training_sha256=training_sha256,
        training_count=training_count, development_count=development_count, **references,
    )


def propose_scalar_reference(
    scope: Scope, *, feature: ObjectDatasetHandle, feature_bytes: bytes,
    authorized_training_sha256: str, metric: ResearchMetricSpec,
):
    """Build a reviewable reference, without storage, model calls or evaluator cases.

    The trusted caller must derive the training pin from a verified preparation
    attestation covered by the current plan's owner review, never from objective
    prose, an inferred row field, or the bytes being proposed here. The helper
    validates it against the exact imported feature version before preparing
    anything. It neither grants permission nor claims comparator performance.
    """
    if (type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
            or type(feature) is not ObjectDatasetHandle
            or (feature.workspace_id, feature.project_id) != (scope.workspace_id, scope.project_id)
            or feature.media_type != "application/json" or feature.purpose != "development_features"
            or type(authorized_training_sha256) is not str
            or not fullmatch(r"[a-f0-9]{64}", authorized_training_sha256)
            or feature.schema_sha256 != fingerprint(scalar_reference_feature_schema(authorized_training_sha256))):
        raise PermissionError("An exact in-project feature receipt and separate authorized training pin are required")
    if type(metric) is not ResearchMetricSpec or metric.metric not in _METHODS or metric.k is not None:
        raise ValueError("The scalar training reference supports independent MAE or RMSE only")
    if (type(feature_bytes) is not bytes or not 1 <= len(feature_bytes) <= MAX_BUNDLE_BYTES
            or len(feature_bytes) != feature.byte_count
            or sha256(feature_bytes).hexdigest() != feature.content_sha256):
        raise ValueError("Feature bytes do not match the bounded immutable input receipt")
    training, development = validate_scalar_reference_features(feature_bytes, authorized_training_sha256)

    manifest = scalar_reference_manifest_from_pins(
        feature_sha256=feature.content_sha256, training_sha256=authorized_training_sha256, metric=metric,
    )
    return ScalarReferenceProposal(manifest.method, manifest.metric, feature, authorized_training_sha256, len(training),
                                   len(development), manifest.workspace_version_sha256, manifest.manifest_sha256,
                                   manifest.manifest_bytes)
