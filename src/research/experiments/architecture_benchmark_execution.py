"""One target-free forecast pilot execution in the existing native Microsandbox guest."""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
import hmac
import json
from math import isfinite
from time import monotonic_ns
from uuid import UUID, uuid5

from ..api.object_storage import ObjectRef
from ..evaluation.architecture_benchmark_inputs import public_model_input
from ..kernel import Scope, fingerprint
from .microsandbox_local import MicrosandboxLocal, _VERSION
from .object_research_runner import run_object_research
from .research_environment import MIB, ObjectDatasetHandle, ResearchEnvironment, ResearchResourceBudget
from .research_objects import dataset_object_key
from .workspace import ExperimentalWorkspace

_DEFAULT_TASK = "FOR-01"
_FORECAST_TASKS = frozenset({"FOR-01", "FOR-03"})
# FOR-03 prospective public pin; no protected evaluator pin or case data is available here.
FOR_03_PUBLIC_SHA256 = "a17c861056ca0be077a697db190937cdcc6ae80c1c05ce615b02b5be5b866eb4"
_ORIGIN = 72
_HORIZON = 24
FORECAST_PILOT_BUDGET = ResearchResourceBudget(
    vcpus=1, memory_bytes=256*MIB, overlay_bytes=128*MIB, wall_seconds=15, command_seconds=10,
    cpu_seconds=4, address_space_bytes=128*MIB, open_files=64, processes=32, max_file_bytes=16*1024,
    max_dataset_bytes=8192, max_prediction_bytes=4096, max_artifact_bytes=0, max_artifacts=0,
    artifact_retention_seconds=0, max_log_bytes=4096, max_evaluation_samples=24,
    max_candidates_per_sample=1, max_evaluation_bytes=4096,
)


def _number(value):
    return type(value) in (int, float) and -1e9 <= value <= 1e9 and isfinite(value)


def _forecast_task(task):
    if type(task) is not str or task not in _FORECAST_TASKS:
        raise ValueError("Only the preregistered FOR-01 and FOR-03 numeric forecasts are supported")
    return task


def forecast_pilot_guest_input(public_sha256, public_bytes, *, task=_DEFAULT_TASK):
    """Project only observations up to origin 72; never read the scorer's case pack."""
    task = _forecast_task(task)
    if task == "FOR-03" and public_sha256 != FOR_03_PUBLIC_SHA256:
        raise ValueError("The public input pin did not match the unopened preregistered FOR-03 dossier")
    dossier = json.loads(public_model_input(task, public_sha256, public_bytes).public_bytes)
    records = dossier.get("observations")
    policy = dossier.get("common_policy")
    if (type(records) is not list or len(records) != _ORIGIN or type(policy) is not dict
            or policy.get("max_guest_wall_seconds") != FORECAST_PILOT_BUDGET.wall_seconds):
        raise ValueError("The public dossier does not match the preregistered forecasting window and budget")
    history = []
    for when, row in enumerate(records):
        if (type(row) is not dict or set(row) != {"t", "y"} or type(row["t"]) is not int
                or row["t"] != when or not _number(row["y"])):
            raise ValueError("Expected exact contiguous, finite, past-only observations")
        history.append(row["y"])
    return json.dumps({"task": task, "origins": [{"origin": _ORIGIN, "horizon": _HORIZON, "history": history}]},
                      sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def decode_forecast_pilot_predictions(data, *, task=_DEFAULT_TASK):
    """Reject duplicate keys, self-reported scores, nonfinite values, and wrong horizons."""
    _forecast_task(task)
    if type(data) is not bytes or not 1 <= len(data) <= FORECAST_PILOT_BUDGET.max_prediction_bytes:
        raise ValueError("Predictions are missing or exceed the preregistered size")

    def unique_object(pairs):
        output = {}
        for key, value in pairs:
            if key in output:
                raise ValueError("Prediction JSON repeats an origin")
            output[key] = value
        return output

    def reject_constant(_):
        raise ValueError("Prediction JSON contains a nonfinite value")

    try:
        decoded = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (UnicodeError, RecursionError, ValueError) as exc:
        raise ValueError("Invalid sealed forecast predictions") from exc
    values = decoded.get(str(_ORIGIN)) if type(decoded) is dict else None
    if (type(values) is not list or set(decoded) != {str(_ORIGIN)} or len(values) != _HORIZON
            or not all(_number(value) for value in values)):
        raise ValueError("Expected exactly 24 finite numeric predictions for origin 72")
    return decoded


class _PilotObjectChannel:
    """Ephemeral byte channel for the existing sealed runner. Not a durable MinIO receipt."""

    def __init__(self, scope, attempt, dataset_ref, payload):
        self.scope, self.attempt = scope, attempt
        self.dataset_ref, self.payload = dataset_ref, payload
        self.output = None

    def copy_verified(self, ref, sink, *, max_bytes):
        if (ref != self.dataset_ref or not 1 <= len(self.payload) <= max_bytes
                or len(self.payload) != ref.size_bytes or sha256(self.payload).hexdigest() != ref.sha256):
            raise PermissionError("The guest can only read its exact target-free public projection")
        sink.write(self.payload)

    def put_stream(self, bucket, key, spool, *, size_bytes, sha256):
        if (self.output is not None or bucket != "ar-artifacts"
                or key != f"research-results/{self.scope.workspace_id}/{self.scope.project_id}/{self.attempt}/predictions/{sha256}"
                or type(size_bytes) is not int or not 1 <= size_bytes <= FORECAST_PILOT_BUDGET.max_prediction_bytes):
            raise PermissionError("Only one exact sealed prediction object is accepted")
        data = spool.read(size_bytes + 1)
        if len(data) != size_bytes or not hmac.compare_digest(_digest(data), sha256):
            raise ValueError("The sealed prediction bytes changed during collection")
        version = f"pilot-memory-v1:{sha256}"
        self.output = ObjectRef(bucket, key, version, sha256, size_bytes), data
        return version


def _digest(data):
    return sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class ForecastPilotExecution:
    prediction_bytes: bytes
    predictions: dict
    receipt: dict


async def prepare_forecast_pilot(provider, *, image_ref, host_ready):
    """Check the known native capability and already-cached image without starting a guest."""
    if not isinstance(provider, MicrosandboxLocal) or not callable(host_ready):
        raise PermissionError("The approved native provider and a host capacity gate are required")
    return (await asyncio.to_thread(host_ready, FORECAST_PILOT_BUDGET) is True
            and await provider.python_image_ready(image_ref) is True)


async def run_forecast_pilot(provider, *, scope, attempt_id, manifest, expected_version, public_sha256, public_bytes,
                             image_ref, active, approved, host_ready, task=_DEFAULT_TASK):
    """Execute exactly one candidate under external lease and immutable manifest approval.

    Candidate argv[1] is the staged target-free input JSON and argv[2] is the
    sole accepted output. Neither this adapter nor its subprocess runner reads
    the protected benchmark packs, calls a model, or uses the development DB.
    """
    task = _forecast_task(task)
    schema = fingerprint({"task": task, "origin": _ORIGIN, "horizon": _HORIZON, "history": "finite observations"})
    return await _run_feature_pilot(
        provider, scope=scope, attempt_id=attempt_id, manifest=manifest, expected_version=expected_version,
        public_sha256=public_sha256, image_ref=image_ref, active=active, approved=approved, host_ready=host_ready,
        task=task, schema=schema, receipt_schema="forecast-pilot-native-receipt-v1",
        build_input=lambda: forecast_pilot_guest_input(public_sha256, public_bytes, task=task),
        decode_output=lambda data: decode_forecast_pilot_predictions(data, task=task),
    )


async def _run_feature_pilot(provider, *, scope, attempt_id, manifest, expected_version, public_sha256, image_ref,
                             active, approved, host_ready, task, schema, receipt_schema, build_input, decode_output):
    """Shared native gate and sealed fixture transfer; task-specific wrappers pin every field."""
    if (type(scope) is not Scope or type(attempt_id) is not UUID or not attempt_id.int
            or not all(callable(x) for x in (active, approved, host_ready))):
        raise PermissionError("A scoped benchmark attempt and authoritative gates are required")
    if await asyncio.to_thread(active) is not True or await asyncio.to_thread(approved) is not True:
        raise PermissionError("This exact workspace was not approved or the execution lease is inactive")
    workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=expected_version)
    if workspace.entrypoint != "main.py" or any(
            f.kind not in ("source", "test") or (f.kind == "source" and not f.path.endswith(".py"))
            for f in workspace.files):
        raise ValueError("The pilot accepts only the pinned Python main and inert test files")
    payload = build_input()
    if not await prepare_forecast_pilot(provider, image_ref=image_ref, host_ready=host_ready):
        raise RuntimeError("Pinned native image or host capacity is not ready")
    dataset = ObjectDatasetHandle(
        scope.workspace_id, scope.project_id, uuid5(scope.project_id, f"{task}:features"),
        uuid5(scope.project_id, f"{task}:features:{public_sha256}"), _digest(payload), schema,
        len(payload), "application/json", "development_features",
    )
    environment = ResearchEnvironment(scope.workspace_id, scope.project_id, image_ref, FORECAST_PILOT_BUDGET,
                                      datasets=(dataset,))
    ref = ObjectRef("ar-sources", dataset_object_key(dataset), f"pilot-memory-v1:{dataset.content_sha256}",
                    dataset.content_sha256, dataset.byte_count)
    channel = _PilotObjectChannel(scope, attempt_id, ref, payload)
    started = monotonic_ns()
    result = await run_object_research(
        provider, channel, scope=scope, attempt=attempt_id, manifest=manifest, version_sha256=expected_version,
        environment=environment, dataset_ref=ref, approved=lambda: approved() is True,
        active=lambda: active() is True, host_ready=lambda budget: host_ready(budget) is True,
    )
    elapsed = monotonic_ns() - started
    expected_input = fingerprint({"schema": "object-research-input-v1", "datasets": [dataset.canonical()]})
    if (channel.output is None or channel.output[0] != result.prediction_ref or result.model_ref is not None
            or result.workspace_version_sha256 != expected_version
            or result.environment_sha256 != environment.environment_sha256 or result.input_sha256 != expected_input
            or not 1 <= result.command_wall_ns <= FORECAST_PILOT_BUDGET.wall_seconds * 10**9):
        raise ValueError("The returned native execution evidence did not match the approved pilot")
    stored, data = channel.output
    predictions = decode_output(data)
    receipt = {
        "schema": receipt_schema, "task": task, "attempt_id": str(attempt_id),
        "workspace_id": str(scope.workspace_id), "project_id": str(scope.project_id),
        "workspace_version_sha256": expected_version, "public_sha256": public_sha256,
        "projected_features_sha256": dataset.content_sha256, "environment_sha256": environment.environment_sha256,
        "input_sha256": expected_input,
        "runtime_version": _VERSION, "image_digest": environment.image_digest,
        "predictions_sha256": stored.sha256, "prediction_bytes": stored.size_bytes,
        "guest_wall_limit_seconds": FORECAST_PILOT_BUDGET.wall_seconds, "command_wall_ns": result.command_wall_ns,
        "workflow_wall_ns": elapsed, "console_bytes": result.console_size_bytes,
        "console_sha256": result.console_sha256, "sdk_stats": result.sdk_stats,
        "cleanup_verified": True, "predictions_storage": "ephemeral_scoped_bytes",
    }
    return ForecastPilotExecution(data, predictions, receipt | {"receipt_sha256": fingerprint(receipt)})




