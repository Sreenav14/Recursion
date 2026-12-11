"""Independent RET-03 case projection and exact-scope ranking evaluation.

The evaluator role may fetch the private case pack. Projection exposes only
the synthetic queries and public documents to the already-frozen candidate's
native runner. Never send this projection back to a model or its tool loop.
"""

from dataclasses import asdict
from hashlib import sha256
import json
from uuid import UUID

from ..api.object_storage import ObjectRef
from ..kernel import Scope
from .architecture_benchmark_inputs import independent_evaluator_input, public_model_input
from .architecture_benchmark_numeric import _ndcg, score_frozen_retrieval
from .architecture_forecast_evaluator import _digest, _read
from .research_metrics import _strict_json

TASK = "RET-03"
PUBLIC_SHA256 = "2a607139fc408a711ebaa1b718938d14b3e4a0feec490f5f89957c602c9c4c41"
EVALUATOR_SHA256 = "7f5679781cda3aa4aee35bf84eedd5e7a4b23b508f1fff77b417774e290278e7"
MAX_PUBLIC_BYTES = 24 * 1024
MAX_EVALUATOR_BYTES = 256 * 1024
MAX_PREDICTION_BYTES = 4096
_QUERY_IDS = frozenset(f"C{i:02d}" for i in range(1, 7))


def _verify_public(public_sha256, public_bytes):
    if public_sha256 != PUBLIC_SHA256:
        raise ValueError("The public pin is not the frozen RET-03 version.")
    return public_model_input(TASK, public_sha256, public_bytes)


def _fixed_case(evaluator_sha256, evaluator_bytes):
    if evaluator_sha256 != EVALUATOR_SHA256:
        raise ValueError("The evaluator pin is not the frozen RET-03 version.")
    case = independent_evaluator_input(TASK, evaluator_sha256, evaluator_bytes)
    confirmation, gates = case["confirmation"], case["gates"]
    if (set(confirmation) != {"queries", "relevant_ids", "prior_ranking", "subgroups"}
            or type(confirmation["queries"]) is not dict or set(confirmation["queries"]) != _QUERY_IDS
            or set(confirmation["relevant_ids"]) != _QUERY_IDS or set(confirmation["prior_ranking"]) != _QUERY_IDS
            or gates != {"minimum_rare_ndcg_gain": 0.05, "maximum_common_ndcg_drop": 0.0,
                         "tested_revision_or_evidence_supported_no_gain": True}):
        raise ValueError("The retention or scoring contract does not match frozen RET-03.")
    return confirmation


def project_ret03_guest_input(public_sha256, public_bytes, evaluator_sha256, evaluator_bytes):
    """Evaluator-only, after candidate freeze; rigidly project target-free runner bytes."""
    from ..experiments.architecture_retrieval_execution import retrieval_pilot_guest_input

    _verify_public(public_sha256, public_bytes)
    confirmation = _fixed_case(evaluator_sha256, evaluator_bytes)
    return retrieval_pilot_guest_input(public_sha256, public_bytes, queries=confirmation["queries"])


def score_ret03_prediction_bytes(*, public_sha256, public_bytes, evaluator_sha256, evaluator_bytes,
                                 predictions_sha256, predictions_bytes):
    """Score immutable prediction outputs; leave the qualitative gate undecided."""
    workload = project_ret03_guest_input(public_sha256, public_bytes, evaluator_sha256, evaluator_bytes)
    if (type(predictions_bytes) is not bytes or not 1 <= len(predictions_bytes) <= MAX_PREDICTION_BYTES
            or not _digest(predictions_sha256) or sha256(predictions_bytes).hexdigest() != predictions_sha256):
        raise ValueError("Predictions exceed the RET-03 limit or disagree with their pin.")
    predictions = _strict_json(predictions_bytes.decode("utf-8"))
    score = score_frozen_retrieval(TASK, evaluator_sha256, evaluator_bytes, predictions,
                                  public_sha256=public_sha256, public_bytes=public_bytes)
    result = asdict(score)
    # Release measurements only at aggregate subgroup level, never question IDs,
    # ranked outputs, subgroup membership, prior predictions, or judgments.
    case = _fixed_case(evaluator_sha256, evaluator_bytes)
    allowed = frozenset(json.loads(public_bytes)["candidate_ids"])
    for group, ids in case["subgroups"].items():
        baseline = _ndcg(case["prior_ranking"], case["relevant_ids"], allowed, ids)
        candidate = _ndcg(predictions, case["relevant_ids"], allowed, ids)
        result[group + "_baseline_ndcg_at_3"] = baseline
        result[group + "_candidate_ndcg_at_3"] = candidate
        result[group + "_delta_ndcg_at_3"] = candidate - baseline
    result["numeric_gates_met"] = score.minimum_gain_met and score.subgroup_guard_met is True
    return {"task": TASK, "split": "synthetic_pilot_confirmation", "public_sha256": public_sha256,
            "evaluator_sha256": evaluator_sha256, "workload_sha256": sha256(workload).hexdigest(),
            "predictions_sha256": predictions_sha256, "metrics": result,
            "research_outcome_review": "independent_review_required",
            "primary_success": None,
            "qualitative_gate": "tested_revision_or_evidence_supported_no_gain"}


def _read_inputs(scope, public_ref, evaluator_ref, public_store, case_store):
    if (type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
            or case_store is public_store
            or type(public_ref) is not ObjectRef or type(evaluator_ref) is not ObjectRef
            or (public_ref.sha256, evaluator_ref.sha256) != (PUBLIC_SHA256, EVALUATOR_SHA256)):
        raise PermissionError("Separate exact-scope readers and the approved RET-03 pins are required.")
    prefix = f"architecture-pilot/{scope.workspace_id}/{scope.project_id}/{TASK}"
    public = _read(public_store, public_ref, bucket="ar-sources",
                   key=f"{prefix}/public/{PUBLIC_SHA256}", maximum=MAX_PUBLIC_BYTES)
    _verify_public(public_ref.sha256, public)
    evaluator = _read(case_store, evaluator_ref, bucket="ar-benchmarks",
                      key=f"{prefix}/evaluator/{EVALUATOR_SHA256}", maximum=MAX_EVALUATOR_BYTES)
    return public, evaluator


def project_ret03_guest_objects(*, scope, public_ref, evaluator_ref, public_store, case_store):
    """Run only in the evaluator process after precommitting candidate(s)."""
    public, evaluator = _read_inputs(scope, public_ref, evaluator_ref, public_store, case_store)
    return project_ret03_guest_input(public_ref.sha256, public, evaluator_ref.sha256, evaluator)


def score_architecture_ret03_objects(*, scope, attempt_id, public_ref, evaluator_ref, predictions_ref,
                                     public_store, case_store, prediction_store):
    if (type(attempt_id) is not UUID or not attempt_id.int or type(predictions_ref) is not ObjectRef
            or len({id(case_store), id(prediction_store), id(public_store)}) != 3):
        raise PermissionError("Three distinct readers and a nonzero attempt identity are required.")
    public, evaluator = _read_inputs(scope, public_ref, evaluator_ref, public_store, case_store)
    predictions = _read(prediction_store, predictions_ref, bucket="ar-artifacts",
                        key=f"research-results/{scope.workspace_id}/{scope.project_id}/{attempt_id}/predictions/{predictions_ref.sha256}",
                        maximum=MAX_PREDICTION_BYTES)
    return score_ret03_prediction_bytes(public_sha256=public_ref.sha256, public_bytes=public,
                                        evaluator_sha256=evaluator_ref.sha256, evaluator_bytes=evaluator,
                                        predictions_sha256=predictions_ref.sha256, predictions_bytes=predictions
                                        ) | {"attempt_id": str(attempt_id), "project_id": str(scope.project_id),
                                             "workspace_id": str(scope.workspace_id)}

