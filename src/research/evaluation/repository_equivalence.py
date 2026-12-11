"""Evaluator-side checks for a trusted, representative software fixture."""

import inspect
import subprocess
from concurrent.futures import ThreadPoolExecutor

from ..kernel import fingerprint
from .repository_patch import patch_protocol_fingerprint, validate_inventory_patch

_DEVELOPMENT = ((), ("red",), ("red", "missing", "red"), ("blue", "red", "missing"))
_CONFIRMATION_SHA256 = "b98c4a2c953324afcc35d1e814cbab95f1b93d25dfb8acd6f14dc84c7f64a35b"
_LABELS = {"red": "Red", "blue": "Blue"}


def _compatibility_specialist(observed, expected):
    mismatches = [
        {"case": index, "expected_rows": len(want), "observed_rows": len(got)}
        for index, (got, want) in enumerate(zip(observed, expected, strict=True), 1) if got != want
    ]
    if not mismatches:
        raise ValueError("The reviewed fixture no longer exercises duplicate-row rejection.")
    return {
        "task_id": fingerprint(["inventory.output_compatibility", mismatches]),
        "role": "Output compatibility specialist",
        "tool": "Compare development outputs",
        "trigger": "The collapsed candidate changed the export rows.",
        "mismatches": mismatches,
        "recommendation": "Preserve each output row and batch the catalog lookups.",
    }


def fixture_fingerprint():
    from recursion_benchmarks import repository_inventory

    return fingerprint([inspect.getsource(repository_inventory), inspect.getsource(repository_fixture_development),
                        inspect.getsource(repository_fixture_followup),
                        inspect.getsource(repository_fixture_confirmation), inspect.getsource(_observe), inspect.getsource(_expected),
                        inspect.getsource(repository_fixture_investigation), inspect.getsource(_compatibility_specialist),
                        _DEVELOPMENT, _CONFIRMATION_SHA256, _LABELS, patch_protocol_fingerprint()])


def repository_fixture_investigation():
    from recursion_benchmarks.repository_inventory import Catalog, source_path

    catalog = Catalog(_LABELS)
    rows = source_path(iter(_DEVELOPMENT[2]), catalog)["rows"]
    return {
        "source": "repository_inventory.source_path",
        "observation": "The duplicate and missing-SKU case preserves input slots and performs one catalog call per row.",
        "rows_observed": len(rows),
        "boundary_calls_observed": len(catalog.calls),
        "contract_sha256": fingerprint(rows),
    }


def repository_fixture_report():
    with ThreadPoolExecutor(max_workers=2) as lanes:
        investigation = lanes.submit(repository_fixture_investigation)
        experiment = lanes.submit(repository_fixture_experiment)
        return experiment.result() | {"investigation": investigation.result()}


def repository_fixture_experiment():
    """Run both stages for the offline diagnostic."""
    receipt = repository_fixture_development()
    if receipt["status"] == "awaiting_followup":
        receipt.update(repository_fixture_followup(receipt))
    if receipt["status"] == "awaiting_confirmation":
        receipt.update(repository_fixture_confirmation(receipt["selected_candidate"]))
    return receipt


def _observe(operator, inputs):
    from recursion_benchmarks.repository_inventory import Catalog

    rows, calls = [], 0
    for case in inputs:
        catalog = Catalog(_LABELS)
        rows.append(operator(iter(case), catalog))
        calls += len(catalog.calls)
    return rows, calls


def _expected(inputs):
    return [[{"sku": sku, "label": _LABELS.get(sku)} for sku in case] for case in inputs]


def repository_fixture_development():
    from recursion_benchmarks.repository_inventory import (
        Catalog, collapsed_candidate, extracted_path, source_path,
    )

    source_digest = fingerprint({fn.__name__: inspect.getsource(fn) for fn in (source_path, extracted_path, Catalog)})
    original_rows, original_calls = _observe(lambda skus, catalog: source_path(skus, catalog)["rows"], _DEVELOPMENT)
    baseline_rows, baseline_calls = _observe(extracted_path, _DEVELOPMENT)
    if original_rows != baseline_rows or original_rows != _expected(_DEVELOPMENT) or original_calls != baseline_calls:
        return {"status": "baseline_mismatch", "source_sha256": source_digest}

    first_rows, first_calls = _observe(collapsed_candidate, _DEVELOPMENT)
    specialist = _compatibility_specialist(first_rows, _expected(_DEVELOPMENT))
    return {
        "status": "awaiting_followup",
        "followup_candidate": "batch_lookup",
        "scope": "trusted_first_party_fixture",
        "source_sha256": source_digest,
        "development_sha256": fingerprint(_DEVELOPMENT),
        "baseline_equivalence": "matched",
        "baseline_calls": baseline_calls,
        "specialist": specialist,
        "candidate_history": [
            {"name": "collapse_rows", "calls": first_calls, "status": "rejected_changed_output"},
        ],
        "adaptive_decision": {
            "reason": "The first candidate collapsed repeated rows.",
            "next_focus": "Output compatibility",
            "hypothesis": "Batch catalog reads while preserving the original output cardinality.",
        },
        "limitation": "Counts operation calls on a reviewed fixture. This does not measure production latency.",
    }


def repository_fixture_followup(initial):
    from recursion_benchmarks.repository_inventory import batched_candidate

    if initial.get("status") != "awaiting_followup" or initial.get("followup_candidate") != "batch_lookup":
        raise ValueError("The inventory follow-up was not nominated by development.")
    rows, calls = _observe(batched_candidate, _DEVELOPMENT)
    eligible = rows == _expected(_DEVELOPMENT) and calls < initial["baseline_calls"]
    history = [*initial["candidate_history"], {"name": "batch_lookup", "calls": calls,
                                             "status": "eligible" if eligible else "rejected"}]
    return {"status": "awaiting_confirmation" if eligible else "no_qualifying_candidate",
            "selected_candidate": "batch_lookup" if eligible else None, "candidate_history": history}


def repository_fixture_confirmation(candidate):
    from recursion_benchmarks.repository_confirmation_cases import INVENTORY_CONFIRMATION
    from recursion_benchmarks.repository_inventory import batched_candidate, extracted_path

    if candidate != "batch_lookup":
        raise ValueError("Unregistered inventory candidate")
    if fingerprint(INVENTORY_CONFIRMATION) != _CONFIRMATION_SHA256:
        raise ValueError("The packaged inventory confirmation inputs have changed.")
    confirmation_baseline, base_calls = _observe(extracted_path, INVENTORY_CONFIRMATION)
    confirmation_candidate, selected_calls = _observe(batched_candidate, INVENTORY_CONFIRMATION)
    accepted = confirmation_baseline == confirmation_candidate == _expected(INVENTORY_CONFIRMATION) and selected_calls < base_calls
    patch = None
    if accepted:
        try:
            patch = validate_inventory_patch(_LABELS)
        except (ValueError, OSError, subprocess.SubprocessError):
            patch = {"status": "integration_unavailable"}
    return {"status": "confirmed_reduction_in_fixture_calls" if accepted else "keep_baseline",
            "confirmation_sha256": _CONFIRMATION_SHA256,
            "confirmation": {"baseline_calls": base_calls, "selected_calls": selected_calls, "accepted": accepted},
            "patch": patch}
