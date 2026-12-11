"""Run a bounded, registered comparison with separate confirmation inputs."""

import inspect
import platform
from statistics import median
import sys
from time import perf_counter_ns

from ..experiments import controlled_dedup as algorithms
from ..kernel import fingerprint

DEVELOPMENT_SEED = 17
REPEATS = 7
MIN_GAIN_PCT = 10
# Public fixture inputs are packaged with the evaluator, not the development worker.
CONFIRMATION_SEED_SHA256 = "3d914f9348c9cc0ff8a79716700b9fcd4d2f3e711608004eb8f138bcba7f14d9"
PATH = "controlled_dedup.py"


def policy_fingerprint():
    return fingerprint([inspect.getsource(algorithms), inspect.getsource(sys.modules[__name__])])


def _oracle(values):
    first = {}
    for index, value in enumerate(values):
        if value not in first:
            first[value] = index
    return sorted(first, key=first.__getitem__)


def _matches(operator, cases):
    return all(operator(case) == _oracle(case) for case in cases)


def _batch_ns(operator, cases):
    start = perf_counter_ns()
    for case in cases:
        operator(case)
    return max(1, perf_counter_ns() - start)


def _compare(candidate, cases):
    baseline = algorithms.list_membership
    base, selected = [], []
    for index in range(REPEATS):
        if index % 2 == 0:
            base.append(_batch_ns(baseline, cases))
            selected.append(_batch_ns(candidate, cases))
        else:
            selected.append(_batch_ns(candidate, cases))
            base.append(_batch_ns(baseline, cases))
    reference, observed = median(base), median(selected)
    return {"baseline_ns": reference, "selected_ns": observed, "baseline_samples_ns": base,
            "selected_samples_ns": selected, "accepted": (reference - observed) * 100 >= reference * MIN_GAIN_PCT,
            "runtime": {"python": platform.python_version(), "system": platform.system(),
                        "architecture": platform.machine(), "processor": platform.processor() or None}}


def investigation():
    cases = algorithms.workloads(DEVELOPMENT_SEED)
    return {"observation": "Repeated membership scans grow with the number of distinct values.",
            "case_lengths": [len(case) for case in cases], "development_sha256": fingerprint(cases)}


def development():
    cases = algorithms.workloads(DEVELOPMENT_SEED)
    receipt = {"metric": "median_batch_ns", "development_sha256": fingerprint(cases),
               "minimum_relative_gain_pct": MIN_GAIN_PCT, "repeats": REPEATS,
               "limitation": "Timings describe this synthetic workload and the worker that measured it."}
    if not _matches(algorithms.list_membership, cases):
        return receipt | {"status": "baseline_mismatch"}
    changed_outputs = sum(algorithms.sorted_set(case) != _oracle(case) for case in cases)
    receipt |= {"baseline_equivalence": "matched", "candidate_history": [
        {"name": "sorted_set", "status": "rejected_changed_output" if changed_outputs else "not_admitted"},
    ]}
    if not changed_outputs:
        return receipt | {"status": "no_qualifying_candidate"}
    role = {"task_id": fingerprint(["first_occurrence", receipt["development_sha256"], changed_outputs]),
            "role": "Output compatibility specialist",
            "trigger": "Sorting changed first-occurrence order.",
            "recommendation": "An insertion-ordered dictionary can preserve order with fewer scans.",
            "mismatched_cases": changed_outputs, "evaluated_cases": len(cases),
            "development_sha256": receipt["development_sha256"]}
    return receipt | {"status": "awaiting_followup", "followup_candidate": "ordered_dictionary",
                      "specialist": role, "adaptive_decision": {"reason": role["trigger"], "hypothesis": role["recommendation"]}}


def followup(initial):
    cases = algorithms.workloads(DEVELOPMENT_SEED)
    if (initial.get("followup_candidate") != "ordered_dictionary" or initial.get("status") != "awaiting_followup"
            or initial.get("development_sha256") != fingerprint(cases)):
        raise ValueError("The follow-up does not match the registered development cohort.")
    correct = _matches(algorithms.ordered_dictionary, cases)
    comparison = _compare(algorithms.ordered_dictionary, cases) if correct else {}
    eligible = comparison.get("accepted") is True
    status = "eligible" if eligible else "no_gain" if correct else "rejected_changed_output"
    return {"status": "awaiting_confirmation" if eligible else "no_qualifying_candidate",
            "selected_candidate": "ordered_dictionary" if eligible else None, "development_timing": comparison,
            "candidate_history": [*initial["candidate_history"], {"name": "ordered_dictionary", "status": status,
                                                               "median_batch_ns": comparison.get("selected_ns")}]}


def confirmation(candidate):
    from recursion_benchmarks.repository_confirmation_cases import COMPUTATION_SEED

    if candidate != "ordered_dictionary" or fingerprint(COMPUTATION_SEED) != CONFIRMATION_SEED_SHA256:
        raise ValueError("The candidate or confirmation input is outside the registered policy.")
    cases = algorithms.workloads(COMPUTATION_SEED)
    if not all(_matches(operator, cases) for operator in (algorithms.list_membership, algorithms.ordered_dictionary)):
        return {"status": "keep_baseline", "confirmation_sha256": fingerprint(cases),
                "confirmation": {"accepted": False, "reason": "output_mismatch"}}
    timing = _compare(algorithms.ordered_dictionary, cases)
    return {"status": "confirmed_improvement" if timing["accepted"] else "keep_baseline",
            "confirmation_sha256": fingerprint(cases), "confirmation": timing}
