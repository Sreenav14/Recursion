"""Independent numeric scoring for frozen forecast and retrieval pilot outputs.

Run in the evaluator role only. This consumes sealed prediction data, not
candidate code or a candidate's score, and returns no confirmation labels.
It intentionally does not claim performance instrumentation or rubric approval.
"""

from dataclasses import dataclass
import json
from math import fsum, isfinite, log2

from .architecture_benchmark_inputs import independent_evaluator_input, public_model_input


@dataclass(frozen=True, slots=True)
class NumericPilotScore:
    metric: str
    samples: int
    baseline: float
    candidate: float
    minimum_gain_met: bool
    subgroup_guard_met: bool | None = None


def _float(value):
    if type(value) not in (int, float) or abs(value) > 1e9 or not isfinite(value):
        raise ValueError("Expected a bounded finite prediction")
    return float(value)


def _mae(predict, expected):
    if type(predict) is not list or len(predict) != len(expected) or not expected:
        raise ValueError("Predictions must cover the exact frozen horizon")
    return fsum(abs(_float(p)-_float(y)) for p, y in zip(predict, expected, strict=True))


def _ndcg(rankings, judgments, allowed, ids):
    rows = []
    for q in ids:
        rank, targets = rankings[q], set(judgments[q])
        if (type(rank) is not list or len(rank) > 3
                or any(type(value) is not str for value in rank)
                or len(set(rank)) != len(rank) or not set(rank) <= allowed or not targets <= allowed):
            raise ValueError("Predicted ranking violates the exact candidate set")
        normalizer = fsum(1/log2(i+2) for i in range(min(3, len(targets))))
        if not normalizer:
            raise ValueError("The frozen evaluation query has no relevant item")
        rows.append(fsum((value in targets)/log2(i+2) for i, value in enumerate(rank)) / normalizer)
    if not rows:
        raise ValueError("The frozen evaluation cohort cannot be empty")
    return fsum(rows) / len(rows)


def score_frozen_forecast(task, evaluator_sha256, evaluator_bytes, predictions):
    if task not in ("FOR-01", "FOR-03"):
        raise ValueError("Task does not have a frozen numeric forecasting gate")
    packet = independent_evaluator_input(task, evaluator_sha256, evaluator_bytes)
    rows = packet["confirmation"]
    ids = {str(row["origin"]) for row in rows}
    if type(predictions) is not dict or set(predictions) != ids:
        raise ValueError("Predictions must cover the exact frozen origin set")
    total = sum(row["horizon"] for row in rows)
    errors = [_mae(predictions[str(row["origin"])], row["target"]) for row in rows]
    baseline = fsum(_mae(row["baseline"], row["target"]) for row in rows) / total
    candidate = fsum(errors) / total
    threshold = packet["gates"]["minimum_confirmation_gain_vs_baseline"]
    return NumericPilotScore("pooled_mae", total, baseline, candidate, candidate <= baseline*(1-threshold))


def score_frozen_retrieval(task, evaluator_sha256, evaluator_bytes, predictions, *, public_sha256, public_bytes):
    if task not in ("RET-01", "RET-03"):
        raise ValueError("Task does not have a frozen numeric retrieval gate")
    dossier = public_model_input(task, public_sha256, public_bytes)
    candidate_ids = tuple(json.loads(dossier.public_bytes).get("candidate_ids", ()))
    if (type(candidate_ids) is not tuple or len(candidate_ids) != 18
            or any(type(i) is not str for i in candidate_ids) or len(set(candidate_ids)) != 18):
        raise ValueError("Evaluator must bind the frozen public candidate IDs")
    packet = independent_evaluator_input(task, evaluator_sha256, evaluator_bytes)
    cases, gates = packet["confirmation"], packet["gates"]
    targets, allowed = cases["relevant_ids"], frozenset(candidate_ids)
    if type(predictions) is not dict or set(predictions) != set(targets):
        raise ValueError("Predictions must cover the exact frozen query set")
    base_rankings = cases["baseline_ranking"] if task == "RET-01" else cases["prior_ranking"]
    baseline, candidate = (_ndcg(r, targets, allowed, targets) for r in (base_rankings, predictions))
    if task == "RET-01":
        return NumericPilotScore("ndcg@3", len(targets), baseline, candidate,
                                 candidate - baseline >= gates["minimum_confirmation_absolute_gain"])
    rare = cases["subgroups"]["paraphrase_or_rare"]
    common = cases["subgroups"]["common"]
    rare_change, common_change = (
        _ndcg(predictions, targets, allowed, cohort) - _ndcg(base_rankings, targets, allowed, cohort)
        for cohort in (rare, common)
    )
    return NumericPilotScore("ndcg@3", len(targets), baseline, candidate,
                            rare_change >= gates["minimum_rare_ndcg_gain"],
                            common_change >= -gates["maximum_common_ndcg_drop"])
