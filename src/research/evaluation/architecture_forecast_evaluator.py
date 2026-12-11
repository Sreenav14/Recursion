"""Forecast pilot scoring boundary: exact public inputs and private case/prediction pins."""

from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
import json
from re import fullmatch
from uuid import UUID

from ..api.object_storage import ObjectRef
from ..experiments.architecture_benchmark_execution import FORECAST_PILOT_BUDGET, forecast_pilot_guest_input
from ..kernel import Scope
from .architecture_benchmark_inputs import independent_evaluator_input
from .architecture_benchmark_numeric import score_frozen_forecast
from .research_metrics import _strict_json

TASK = "FOR-01"
# Freeze reviewed with owner-manifest dfd57ed884d27225f82faead11aa6f4139776b96d513c927e24634accdaf3495.
PUBLIC_SHA256 = "ea9917a55d7374d4e8378d8720ce495f00f3a741b795453352348464804b74f2"
EVALUATOR_SHA256 = "812e773112a910dc866950cbf203a56f4a5492fde8feb2d865a8d6ec362f3fed"
_PINS = {
    TASK: (PUBLIC_SHA256, EVALUATOR_SHA256),
    "FOR-03": (
        "a17c861056ca0be077a697db190937cdcc6ae80c1c05ce615b02b5be5b866eb4",
        "a5c6a7e65d579013644af1ba09f32c60797e3cc2f1509555e9b5ad3f30b12637",
    ),
}
SUPPORTED_TASKS = tuple(_PINS)

MAX_PUBLIC_BYTES = 24 * 1024
MAX_EVALUATOR_BYTES = 256 * 1024
MAX_PREDICTION_BYTES = FORECAST_PILOT_BUDGET.max_prediction_bytes


def _digest(value):
    return type(value) is str and fullmatch(r"[a-f0-9]{64}", value) is not None


def forecast_pilot_pins(task):
    """Return the frozen public/evaluator SHA pair without reading case contents."""
    if type(task) is not str or task not in _PINS:
        raise ValueError("Forecast task is outside the approved scored pilot.")
    return _PINS[task]


def public_forecast_guest_input(public_sha256, public_bytes, *, task=TASK):
    """Build the target-free workload exclusively from the approved public dossier."""
    approved_public, _ = forecast_pilot_pins(task)
    if public_sha256 != approved_public:
        raise ValueError("The public input pin is not the approved forecast version.")
    return forecast_pilot_guest_input(public_sha256, public_bytes, task=task)


def score_forecast_prediction_bytes(*, public_sha256, public_bytes, evaluator_sha256, evaluator_bytes,
                                    predictions_sha256, predictions_bytes, task=TASK):
    """Evaluator-only function. Return disclosure-safe aggregate score plus receipt pins."""
    workload = public_forecast_guest_input(public_sha256, public_bytes, task=task)
    _, approved_evaluator = forecast_pilot_pins(task)
    if evaluator_sha256 != approved_evaluator:
        raise ValueError("The evaluator pin is not the approved forecast version.")
    private = independent_evaluator_input(task, evaluator_sha256, evaluator_bytes)
    if (type(predictions_bytes) is not bytes or not 1 <= len(predictions_bytes) <= MAX_PREDICTION_BYTES
            or not _digest(predictions_sha256) or sha256(predictions_bytes).hexdigest() != predictions_sha256):
        raise ValueError("Predictions exceed the approved boundary or fail their exact digest pin.")
    predictions = _strict_json(predictions_bytes.decode("utf-8"))
    [origin] = json.loads(workload)["origins"]
    [case] = private["confirmation"]
    [features] = private["confirmation_features"]
    if (features != {"origin": origin["origin"], "history": origin["history"]}
            or type(case) is not dict or set(case) != {"origin", "history_end_exclusive", "horizon", "baseline", "target"}
            or case["origin"] != origin["origin"] or case["history_end_exclusive"] != origin["origin"]
            or case["horizon"] != origin["horizon"] or type(case["target"]) is not list
            or len(case["target"]) != origin["horizon"]
            or case["baseline"] != origin["history"][-12:] * (origin["horizon"] // 12)):
        raise ValueError("The protected case is inconsistent with the public chronological split.")
    score = score_frozen_forecast(task, evaluator_sha256, evaluator_bytes, predictions)
    return {"task": task, "split": "synthetic_pilot_confirmation", "public_sha256": public_sha256,
            "workload_sha256": sha256(workload).hexdigest(), "evaluator_sha256": evaluator_sha256,
            "predictions_sha256": predictions_sha256, "metrics": asdict(score)}


def _read(store, ref, *, bucket, key, maximum):
    if (type(ref) is not ObjectRef or ref.bucket != bucket or ref.key != key
            or not _digest(ref.sha256) or type(ref.size_bytes) is not int or not 1 <= ref.size_bytes <= maximum
            or type(ref.version_id) is not str or not ref.version_id or ref.version_id == "null"):
        raise PermissionError("An exact scoped object version is required.")
    with BytesIO() as sink:
        store.copy_verified(ref, sink, max_bytes=maximum)
        payload = sink.getvalue()
    if len(payload) != ref.size_bytes or sha256(payload).hexdigest() != ref.sha256:
        raise ValueError("Verified store returned inconsistent contents.")
    return payload


def score_architecture_forecast_objects(*, scope, attempt_id, public_ref, evaluator_ref, predictions_ref,
                                        public_store, case_store, prediction_store, task=TASK):
    """Live evaluator entry point, called after selected attempt and object pins are frozen."""
    if (type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
            or type(attempt_id) is not UUID or not attempt_id.int
            or len({id(case_store), id(prediction_store), id(public_store)}) != 3
            or any(type(ref) is not ObjectRef for ref in (public_ref, evaluator_ref, predictions_ref))):
        raise PermissionError("Independent scoped object stores and attempt identity are required.")
    if (public_ref.sha256, evaluator_ref.sha256) != forecast_pilot_pins(task):
        raise PermissionError("The object references do not bind the approved forecast dataset versions.")
    prefix = f"{scope.workspace_id}/{scope.project_id}"
    public = _read(public_store, public_ref, bucket="ar-sources",
                   key=f"architecture-pilot/{prefix}/{task}/public/{public_ref.sha256}", maximum=MAX_PUBLIC_BYTES)
    evaluator = _read(case_store, evaluator_ref, bucket="ar-benchmarks",
                      key=f"architecture-pilot/{prefix}/{task}/evaluator/{evaluator_ref.sha256}",
                      maximum=MAX_EVALUATOR_BYTES)
    predictions = _read(prediction_store, predictions_ref, bucket="ar-artifacts",
                        key=f"research-results/{prefix}/{attempt_id}/predictions/{predictions_ref.sha256}",
                        maximum=MAX_PREDICTION_BYTES)
    return score_forecast_prediction_bytes(
        public_sha256=public_ref.sha256, public_bytes=public, evaluator_sha256=evaluator_ref.sha256,
        evaluator_bytes=evaluator, predictions_sha256=predictions_ref.sha256, predictions_bytes=predictions, task=task,
    ) | {"attempt_id": str(attempt_id), "project_id": str(scope.project_id), "workspace_id": str(scope.workspace_id)}

