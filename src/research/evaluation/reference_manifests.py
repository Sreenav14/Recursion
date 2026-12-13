"""Deterministic comparator proposals from authorized, unlabeled development inputs."""

from dataclasses import dataclass, field
from hashlib import sha256
import json
from re import fullmatch

from ..experiments.workspace import ExperimentalWorkspace, WorkspaceFile
from ..kernel import fingerprint
from .research_metrics import MAX_CANDIDATES_PER_SAMPLE, MAX_PUBLIC_INPUT_BYTES, MAX_SAMPLES, ResearchMetricSpec, _strict_json
from .scalar_reference_proposal import scalar_reference_feature_schema, validate_scalar_reference_features


SEASONAL_LAG = "seasonal-lag-v1"
PERSISTENCE = "last-training-observation-v1"
POPULARITY = "training-item-popularity-v1"
_ALLOWED_PERIOD_MAX = 120

_GUEST_SOURCE = """from collections import Counter
import hashlib
import json
from pathlib import Path
import sys


def predict(feature_bytes):
    if hashlib.sha256(feature_bytes).hexdigest() != {feature_sha256!r}:
        raise ValueError("Unexpected development feature input")
    data = json.loads(feature_bytes)
    training = data["training"]
    bound = json.dumps(training, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if hashlib.sha256(bound).hexdigest() != {training_sha256!r}:
        raise ValueError("Unexpected training partition")
{algorithm}


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise ValueError("Expected feature, prediction, and artifact paths")
    predictions = predict(Path(sys.argv[1]).read_bytes())
    Path(sys.argv[2]).write_text(json.dumps(predictions, separators=(",", ":"), allow_nan=False), encoding="utf-8")
"""

_SEASONAL_CODE = """    observed = {{row["features"][0]: row["target"] for row in training}}
    return [observed[row["features"][0] - {period}] for row in data["development"]]"""
_PERSISTENCE_CODE = """    last = max(training, key=lambda row: row["features"][0])["target"]
    return [last] * len(data["development"])"""
_POPULARITY_CODE = """    counts = Counter(str(row[1]) for row in training)
    return [sorted(row["candidate_ids"], key=lambda item: (-counts[item], int(item)))[:{k}]
            for row in data["development"]]"""


@dataclass(frozen=True, slots=True)
class ReferenceManifest:
    method: str
    metric: str
    k: int | None
    period: int | None
    feature_sha256: str
    training_sha256: str
    workspace_version_sha256: str
    manifest_sha256: str
    manifest_bytes: bytes = field(repr=False)


def _validate_method(method, metric, period):
    if type(metric) is not ResearchMetricSpec:
        raise ValueError("An exact deterministic evaluation metric is required.")
    if method == SEASONAL_LAG and not (type(period) is int and 1 <= period <= _ALLOWED_PERIOD_MAX):
        raise ValueError("A seasonal comparator requires an exact supported month lag.")
    if method != SEASONAL_LAG and period is not None:
        raise ValueError("A month lag only applies to a seasonal comparator.")
    if method in (SEASONAL_LAG, PERSISTENCE) and metric.k is None:
        return
    if method == POPULARITY and metric.k is not None:
        return
    raise ValueError("The requested comparator does not support the selected metric.")


def reference_manifest_from_pins(*, method, feature_sha256, training_sha256, metric, period=None):
    """Reproduce source bytes from trusted pins without granting authority to run them."""
    _validate_method(method, metric, period)
    if any(type(pin) is not str or fullmatch(r"[a-f0-9]{64}", pin) is None
           for pin in (feature_sha256, training_sha256)):
        raise ValueError("The feature and training partition require exact digests.")
    if method == SEASONAL_LAG:
        algorithm = _SEASONAL_CODE.format(period=period)
        description = f"Reference: exact {period}-month lag from frozen training observations."
    elif method == PERSISTENCE:
        algorithm = _PERSISTENCE_CODE
        description = "Reference: most recent observation in the frozen training partition."
    else:
        algorithm = _POPULARITY_CODE.format(k=metric.k)
        description = f"Reference: top {metric.k} allowed items by training interaction count. Ties use numeric item ID."
    workspace = ExperimentalWorkspace(
        entrypoint="baseline.py",
        files=[WorkspaceFile(path="baseline.py", kind="source", content=_GUEST_SOURCE.format(
            feature_sha256=feature_sha256, training_sha256=training_sha256, algorithm=algorithm,
        ))],
        metric=metric.metric, baseline=description,
        acceptance_criterion="Independently compare ordered predictions on the same frozen development cohort.",
        representative_inputs="Exact feature receipt with authorized training data and unlabeled development queries.",
    )
    manifest = workspace.manifest()
    body = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return ReferenceManifest(method, metric.metric, metric.k, period, feature_sha256, training_sha256,
                             manifest["version_sha256"], sha256(body).hexdigest(), body)


def _monthly_indices(rows):
    indices = []
    for row in rows:
        matched = fullmatch(r"([0-9]{4})-(0[1-9]|1[0-2])", row["sample_id"])
        if matched is None:
            raise ValueError("Monthly forecasting requires YYYY-MM sample identifiers.")
        year, month = map(int, matched.groups())
        features = row["features"]
        index = year * 12 + month - 1
        if (len(features) not in (3, 4) or type(features[0]) is not int or features[0] != index
                or type(features[1]) is not int or features[1] != month
                or (len(features) == 4 and (type(features[2]) is not int or features[2] not in (12, 24)))):
            raise ValueError("Monthly forecasting requires the chronological coordinate feature shape.")
        indices.append(index)
    if indices != sorted(indices):
        raise ValueError("Monthly forecasting rows must be in chronological order.")
    return indices


def _verify_monthly(feature_bytes, feature_schema, period):
    training_sha256 = feature_schema.get("training_sha256")
    if feature_schema != scalar_reference_feature_schema(training_sha256):
        raise ValueError("A trusted supervised scalar feature schema is required.")
    training, development = validate_scalar_reference_features(feature_bytes, training_sha256)
    training_indices = _monthly_indices(training)
    development_indices = _monthly_indices(development)
    if training_indices[-1] >= development_indices[0]:
        raise ValueError("Forecast training observations must all precede development observations.")
    if period is not None:
        available = set(training_indices)
        if any(index - period not in available for index in development_indices):
            raise ValueError("The frozen training partition lacks the exact seasonal lag for a development month.")
    return training_sha256


def _verify_popularity(feature_bytes, feature_schema, k):
    data = _strict_json(feature_bytes.decode("ascii"))
    if (type(data) is not dict or set(data) != {"origin", "schema", "training", "development"}
            or data["schema"] != feature_schema or feature_schema.get("format") != "movie-ranking-v1"
            or feature_schema.get("columns") != ["user", "movie", "rating"]):
        raise ValueError("Popularity requires a verified movie-ranking feature schema.")
    training, development = data["training"], data["development"]
    if type(training) is not list or not training or type(development) is not list or not 1 <= len(development) <= MAX_SAMPLES:
        raise ValueError("Popularity requires training interactions and a bounded development cohort.")
    pairs = set()
    for row in training:
        if (type(row) is not list or len(row) != 3 or any(type(v) is not int for v in row)
                or not 1 <= row[0] <= 2**31 - 1 or not 1 <= row[1] <= 2**31 - 1 or not 1 <= row[2] <= 5
                or (row[0], row[1]) in pairs):
            raise ValueError("Invalid or duplicate training interaction for popularity ranking.")
        pairs.add((row[0], row[1]))
    users = {user for user, _ in pairs}
    items = {str(item) for _, item in pairs}
    seen = set()
    for query in development:
        if (type(query) is not dict or set(query) != {"sample_id", "user", "candidate_ids"}
                or type(query["user"]) is not int or query["user"] not in users or query["user"] in seen
                or query["sample_id"] != f"user-{query['user']}"):
            raise ValueError("Popularity requires one unlabeled query per frozen development user.")
        candidates = query["candidate_ids"]
        if (type(candidates) is not list or not k <= len(candidates) <= MAX_CANDIDATES_PER_SAMPLE
                or any(type(item) is not str or item not in items or (query["user"], int(item)) in pairs
                       for item in candidates)
                or len(set(candidates)) != len(candidates)):
            raise ValueError("Candidate pools must contain enough distinct unseen training items for the requested cutoff.")
        seen.add(query["user"])
    top_k_size = sum(sum(sorted((len(item) + 3 for item in row["candidate_ids"]), reverse=True)[:k])
                     for row in development)
    if top_k_size + 3 * len(development) > MAX_PUBLIC_INPUT_BYTES:
        raise ValueError("Popularity candidate identifiers exceed the bounded output budget.")
    return fingerprint(training)


def propose_development_reference(*, feature_bytes, feature_schema, feature_sha256, metric, method, period=None):
    """Validate an already authorized immutable feature receipt and propose a comparator."""
    _validate_method(method, metric, period)
    if (type(feature_bytes) is not bytes or not 1 <= len(feature_bytes) <= MAX_PUBLIC_INPUT_BYTES
            or type(feature_schema) is not dict or sha256(feature_bytes).hexdigest() != feature_sha256):
        raise ValueError("A bounded feature object must match its immutable receipt.")
    training_sha256 = (_verify_popularity(feature_bytes, feature_schema, metric.k) if method == POPULARITY
                       else _verify_monthly(feature_bytes, feature_schema, period))
    return reference_manifest_from_pins(method=method, feature_sha256=feature_sha256, training_sha256=training_sha256,
                                        metric=metric, period=period)
