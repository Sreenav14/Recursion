"""Offline design probe. Run from the repo with src on PYTHONPATH.

Pass the extracted handoff's reference directory as the sole argument.
"""
from dataclasses import dataclass
from decimal import Decimal
import json
from pathlib import Path
import sys

from research.evaluation.smoke import run_smoke


@dataclass(frozen=True)
class Observation:
    candidate: str
    value: Decimal
    manifest: str
    stage: str


def select(scores, *, reduction, threshold):
    """Compare one complete development cohort using the domain's policy."""
    baseline, *candidates = scores
    assert candidates and all(
        item.manifest == baseline.manifest and item.stage == baseline.stage
        for item in candidates
    )
    if reduction:
        assert baseline.value > 0
    eligible = []
    for candidate in candidates:
        if reduction:
            gain = (baseline.value - candidate.value) / baseline.value
            passes = gain > 0 and gain >= threshold
        else:
            gain = candidate.value - baseline.value
            passes = gain > threshold
        if passes:
            eligible.append((gain, candidate.candidate))
    return min(eligible, key=lambda x: (-x[0], x[1]))[1] if eligible else None


def main():
    sys.path.insert(0, str(Path(sys.argv[1]).resolve(strict=True)))
    from controlled_dedup import (
        Algorithm, Outcome, Policy, Stage, benchmark, confirm, select_for_confirmation,
    )

    retrieval = run_smoke()
    retrieval_rows = [
        Observation(name, Decimal(str(retrieval[name]["metrics"]["recall_at_10"])),
                    retrieval["fixture_sha256"], "development")
        for name in ("baseline", "candidate")
    ]
    retrieval_choice = select(retrieval_rows, reduction=False, threshold=Decimal("0"))
    assert retrieval_choice == "candidate" and retrieval["verification_status"] == "development_only"
    assert select(retrieval_rows, reduction=False, threshold=Decimal("0.5")) is None

    policy = Policy(sizes=(256, 1024), repeats=7)
    development = benchmark(tuple(Algorithm), policy, stage=Stage.DEVELOPMENT, stage_seed=17)
    validation = benchmark(tuple(Algorithm), policy, stage=Stage.VALIDATION, stage_seed=23)
    for rows in (development, validation):
        assert all(row.passed and len(row.samples_ns) == policy.repeats for row in rows)
    timing_rows = [
        Observation(row.algorithm.value, Decimal(row.median_batch_ns),
                    row.input_sha256, row.stage.value)
        for row in validation
    ]
    finalist = select(timing_rows, reduction=True, threshold=policy.min_relative_gain)
    assert finalist == select_for_confirmation(validation, policy)
    confirmation = ()
    outcome = None
    if finalist:
        pair = (Algorithm.LIST, Algorithm(finalist))
        confirmation = benchmark(pair, policy, stage=Stage.CONFIRMATION, stage_seed=41)
        assert tuple(row.algorithm for row in confirmation) == pair
        outcome = confirm(confirmation, pair[1], policy)
        assert outcome in Outcome
        assert confirm(validation[:2], pair[1], policy) == Outcome.INCONCLUSIVE
    manifests = [rows[0].input_sha256 for rows in (development, validation, confirmation) if rows]
    assert len(set(manifests)) == len(manifests)
    try:
        select([timing_rows[0], Observation("mixed", Decimal(1), "other", "validation")],
               reduction=True, threshold=policy.min_relative_gain)
    except AssertionError:
        pass
    else:
        raise AssertionError("cross-manifest scores were accepted")
    print(json.dumps({
        "level": "offline_design_probe",
        "retrieval": {
            "development_recall_at_10": [str(row.value) for row in retrieval_rows],
            "choice": retrieval_choice,
            "confirmation": "not exercised",
        },
        "computation": {
            "validation_median_batch_ns": {row.algorithm.value: row.median_batch_ns for row in validation},
            "finalist": finalist,
            "fixture_confirmation": str(outcome) if outcome else "not required",
            "distinct_stage_manifests": len(manifests),
        },
    }, indent=2))


if __name__ == "__main__":
    main()
