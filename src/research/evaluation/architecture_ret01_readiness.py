"""RET-01 frozen evaluator inputs, not a live execution admission gate.

The numeric reducer is intentionally not exposed here as a complete score:
a trusted per-query/document scoring-operation receipt is still required.
"""

from hashlib import sha256
import json

from ..api.object_storage import ObjectRef
from ..kernel import Scope
from .architecture_benchmark_inputs import independent_evaluator_input, public_model_input
from .architecture_forecast_evaluator import _read

TASK = "RET-01"
PUBLIC = "b5f1fcfca1d823a60403d7265aff698a665c12f0e21c5dc2f25c0f8024a56db9"
CASES = "0365e0e90135833e3d05b9e8d84b7a8bc174474f0ec665a68b1331133fb96f32"
QUERY_IDS = frozenset(f"C{i:02d}" for i in range(1, 7))
DOCUMENT_IDS = tuple(f"A{i:02d}" for i in range(1, 19))
WORK_CAP = 108
_POLICY = {"metric": "mean_binary_ndcg_at_3", "minimum_confirmation_absolute_gain": 0.05,
           "maximum_candidate_document_scoring_operations_per_query": WORK_CAP,
           "operation_accounting": "Only a proven bounded instrumented interface counts; agent self-report is not sufficient."}


def project_ret01_runner_features(*, scope, public_ref, case_ref, public_store, case_store):
    """Evaluator-only. Do not send confirmation features to model calls."""
    if (type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
            or public_store is case_store or type(public_ref) is not ObjectRef or type(case_ref) is not ObjectRef
            or (public_ref.sha256, case_ref.sha256) != (PUBLIC, CASES)):
        raise PermissionError("Separate exact-scope readers and RET-01 pins required")
    prefix = f"architecture-pilot/{scope.workspace_id}/{scope.project_id}/{TASK}"
    public = _read(public_store, public_ref, bucket="ar-sources", key=f"{prefix}/public/{PUBLIC}", maximum=24 * 1024)
    protected = _read(case_store, case_ref, bucket="ar-benchmarks", key=f"{prefix}/evaluator/{CASES}", maximum=256 * 1024)
    dossier = json.loads(public_model_input(TASK, PUBLIC, public).public_bytes)
    cases = independent_evaluator_input(TASK, CASES, protected)
    expected = cases["confirmation"]
    if (dossier.get("common_policy") != _POLICY or cases["gates"] != _POLICY
            or set(expected) != {"queries", "relevant_ids", "baseline_ranking", "baseline_value"}
            or any(type(expected.get(key)) is not dict or set(expected[key]) != QUERY_IDS
                   for key in ("queries", "relevant_ids", "baseline_ranking"))):
        raise ValueError("RET-01 exact frozen verification contract changed")
    documents = dossier.get("documents")
    if (dossier.get("candidate_ids") != list(DOCUMENT_IDS) or type(documents) is not list
            or len(documents) != len(DOCUMENT_IDS)
            or any(type(row) is not dict or set(row) != {"id", "text"} or row["id"] != doc_id
                   or not _text(row["text"], 1000) for doc_id, row in zip(DOCUMENT_IDS, documents, strict=True))
            or any(not _text(value, 500) for value in expected["queries"].values())):
        raise ValueError("Invalid frozen RET-01 document/query features")
    payload = json.dumps({"documents": documents, "queries": expected["queries"], "task": TASK},
                         sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    if len(payload) > 24 * 1024:
        raise ValueError("RET-01 runner payload exceeds ceiling")
    return payload, sha256(payload).hexdigest()


def _text(value, cap):
    return type(value) is str and 1 <= len(value) <= cap and not any(ord(c) < 32 for c in value)


def require_ret01_trusted_counter():
    raise PermissionError("RET-01 executable admission requires independently demonstrated per-document counting")


def decode_pair_report(data):
    """Only the trusted driver emits this exact pair matrix; no candidate ranks/counts."""
    from .research_metrics import _strict_json
    if type(data) is not bytes or not 1 <= len(data) <= 4096:
        raise ValueError("Invalid RET-01 pair artifact size")
    report = _strict_json(data.decode("utf-8"))
    if type(report) is not dict or set(report) != {"pair_scores", "scoring_calls"}:
        raise ValueError("Expected exact RET-01 work receipt fields")
    pairs, counts = report["pair_scores"], report["scoring_calls"]
    if type(pairs) is not dict or type(counts) is not dict or set(pairs) != QUERY_IDS or set(counts) != QUERY_IDS:
        raise ValueError("Expected exactly the frozen RET-01 query IDs")
    for qid, scores in pairs.items():
        if (type(scores) is not dict or set(scores) != set(DOCUMENT_IDS)
                or type(counts[qid]) is not int or counts[qid] != len(scores) or not 1 <= counts[qid] <= WORK_CAP
                or any(type(value) is not int or abs(value) > 10**9 for value in scores.values())):
            raise ValueError("Pair operation count, scores or document coverage is invalid")
    return report


def score_ret01_pair_objects(*, scope, attempt_id, public_ref, evaluator_ref, predictions_ref,
                             public_store, case_store, prediction_store, native_receipt):
    from dataclasses import asdict
    from pathlib import Path
    from uuid import UUID
    from ..experiments import architecture_ret01_pair_guest as driver
    from ..kernel import fingerprint
    from .architecture_benchmark_numeric import score_frozen_retrieval
    from .architecture_forecast_evaluator import _digest

    if (type(attempt_id) is not UUID or not attempt_id.int
            or len({id(public_store), id(case_store), id(prediction_store)}) != 3
            or type(native_receipt) is not dict or type(predictions_ref) is not ObjectRef
            or native_receipt.get("schema") != "ret01-pair-native-v1"
            or native_receipt.get("task") != TASK or native_receipt.get("cleanup_verified") is not True
            or native_receipt.get("attempt_id") != str(attempt_id)
            or type(scope) is not Scope or native_receipt.get("workspace_id") != str(scope.workspace_id)
            or native_receipt.get("project_id") != str(scope.project_id)
            or native_receipt.get("driver_sha256") != sha256(Path(driver.__file__).read_text(encoding="utf-8").encode()).hexdigest()
            or type(native_receipt.get("command_wall_ns")) is not int
            or not 1 <= native_receipt["command_wall_ns"] <= 15_000_000_000
            or native_receipt.get("predictions_sha256") != predictions_ref.sha256
            or native_receipt.get("public_sha256") != PUBLIC
            or not all(_digest(native_receipt.get(key)) for key in (
                "driver_sha256", "candidate_version_sha256", "workspace_version_sha256", "candidate_source_sha256"))
            or native_receipt.get("receipt_sha256") != fingerprint(
                {key: val for key, val in native_receipt.items() if key != "receipt_sha256"})):
        raise PermissionError("RET-01 scoring requires the trusted, exact scoped native execution receipt")
    _, workload_pin = project_ret01_runner_features(scope=scope, public_ref=public_ref, case_ref=evaluator_ref,
                                                    public_store=public_store, case_store=case_store)
    if native_receipt["projected_features_sha256"] != workload_pin:
        raise PermissionError("RET-01 receipt does not cover the exact evaluator-projected features")
    scope_prefix = f"{scope.workspace_id}/{scope.project_id}"
    prefix = f"architecture-pilot/{scope_prefix}/{TASK}"
    public = _read(public_store, public_ref, bucket="ar-sources", key=f"{prefix}/public/{PUBLIC}", maximum=24 * 1024)
    cases = _read(case_store, evaluator_ref, bucket="ar-benchmarks", key=f"{prefix}/evaluator/{CASES}", maximum=256 * 1024)
    data = _read(prediction_store, predictions_ref, bucket="ar-artifacts",
                 key=f"research-results/{scope_prefix}/{attempt_id}/predictions/{predictions_ref.sha256}", maximum=4096)
    report = decode_pair_report(data)
    if report["scoring_calls"] != native_receipt["scoring_calls"]:
        raise PermissionError("RET-01 scoring count disagrees with its native receipt")
    rankings = {qid: sorted(scores, key=lambda doc: (-scores[doc], doc))[:3]
                for qid, scores in report["pair_scores"].items()}
    score = score_frozen_retrieval(TASK, CASES, cases, rankings, public_sha256=PUBLIC, public_bytes=public)
    return {"task": TASK, "attempt_id": str(attempt_id), "workspace_id": str(scope.workspace_id),
            "project_id": str(scope.project_id), "workload_sha256": workload_pin,
            "predictions_sha256": predictions_ref.sha256, "evaluator_sha256": CASES,
            "native_receipt_sha256": native_receipt["receipt_sha256"],
            "candidate_version_sha256": native_receipt["candidate_version_sha256"],
            "metrics": asdict(score) | {"scoring_calls_max_per_query": max(report["scoring_calls"].values()),
                                        "scoring_calls_cap_per_query": WORK_CAP, "operation_gate_met": True},
            "primary_success": score.minimum_gain_met}
