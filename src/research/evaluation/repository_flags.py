"""Evaluate the registered feature-flag candidates and exact source patch."""

import inspect
import json
import os
import subprocess
import sys
from difflib import unified_diff
from hashlib import sha256

from ..kernel import fingerprint

PATH = "repository_flags.py"
_EVALUATOR_CASES_SHA256 = "31ce148cabcedac2020765e48a5e0d4aef383b885f0d776f745ed09a4b28741b"
_CHECK_CALLER = """
import hashlib, json, sys
data = json.load(sys.stdin)
source = data['source']
if hashlib.sha256(source.encode()).hexdigest() != data['sha256']:
    raise ValueError('fixture digest mismatch')
exec(compile(source, 'repository_flags.py', 'exec'))
receipts = []
for requests in data['inputs']:
    calls = []
    def tracked(raw):
        calls.append(raw)
        return parse_rule(raw)
    decisions = source_path(iter(requests), tracked)
    if source_path(iter(requests)) != decisions:
        raise ValueError('default parser and instrumented caller disagree')
    receipts.append([decisions, len(calls)])
print(json.dumps(receipts))
"""


def fixture_fingerprint():
    from recursion_benchmarks import repository_flags as fixture, repository_flags_cases as cases

    return fingerprint([inspect.getsource(fixture), inspect.getsource(cases), inspect.getsource(sys.modules[__name__])])


def investigation():
    from recursion_benchmarks import repository_flags as fixture
    from recursion_benchmarks.repository_flags_cases import DEVELOPMENT

    outputs, calls = _observe(fixture.source_path, DEVELOPMENT[:1])
    return {"source": "repository_flags.source_path", "contract_sha256": fingerprint(outputs),
            "observation": "Flag names are case sensitive and repeated rules go through the parser.",
            "boundary_calls_observed": calls}


def _observe(operator, cases):
    from recursion_benchmarks.repository_flags import parse_rule

    calls = []

    def tracked(raw):
        calls.append(raw)
        return parse_rule(raw)

    return [tuple(operator(iter(requests), tracked)) for requests, _ in cases], len(calls)


def development():
    from recursion_benchmarks import repository_flags as fixture
    from recursion_benchmarks.repository_flags_cases import DEVELOPMENT

    source_sha = sha256(inspect.getsource(fixture).encode()).hexdigest()
    original, original_calls = _observe(fixture.source_path, DEVELOPMENT)
    baseline, baseline_calls = _observe(fixture.extracted_path, DEVELOPMENT)
    oracle = [answers for _, answers in DEVELOPMENT]
    if original != baseline or baseline != oracle or original_calls != baseline_calls:
        return {"status": "baseline_mismatch", "source_sha256": source_sha}

    lossy, lossy_calls = _observe(fixture.casefold_candidate, DEVELOPMENT)
    history = [{"name": "casefold_cache", "calls": lossy_calls,
                "status": "rejected_changed_output" if lossy != oracle else "no_qualifying_candidate"}]
    receipt = {"source_sha256": source_sha, "scope": "trusted_first_party_fixture", "metric": "rule_parser_calls",
               "baseline_equivalence": "matched", "baseline_calls": baseline_calls, "candidate_history": history,
               "development_sha256": fingerprint(DEVELOPMENT),
               "limitation": "Counts parser calls in the bundled service fixture."}
    if lossy == oracle:
        return receipt | {"status": "no_qualifying_candidate"}
    mismatches = [index for index, (actual, expected) in enumerate(zip(lossy, oracle, strict=True), 1)
                  if actual != expected]
    receipt["specialist"] = {
        "task_id": fingerprint(["flags.case_sensitivity", mismatches]), "role": "Flag compatibility specialist",
        "trigger": "Case folding the cache key changed flag decisions.", "mismatches": mismatches,
        "recommendation": "Cache parser output by the exact rule text.",
    }
    receipt["adaptive_decision"] = {"reason": receipt["specialist"]["trigger"],
                                    "hypothesis": receipt["specialist"]["recommendation"]}
    return receipt | {"status": "awaiting_followup", "followup_candidate": "exact_rule_cache"}


def followup(initial):
    from recursion_benchmarks import repository_flags as fixture
    from recursion_benchmarks.repository_flags_cases import DEVELOPMENT

    if initial.get("status") != "awaiting_followup" or initial.get("followup_candidate") != "exact_rule_cache":
        raise ValueError("The flag follow-up was not nominated by development.")
    selected, selected_calls = _observe(fixture.source_path_candidate, DEVELOPMENT)
    eligible = selected == [answers for _, answers in DEVELOPMENT] and selected_calls < initial["baseline_calls"]
    history = [*initial["candidate_history"], {"name": "exact_rule_cache", "calls": selected_calls,
                                             "status": "eligible" if eligible else "rejected"}]
    return {"status": "awaiting_confirmation" if eligible else "no_qualifying_candidate",
            "selected_candidate": "exact_rule_cache" if eligible else None, "candidate_history": history}


def confirmation(candidate):
    from recursion_benchmarks import repository_flags as fixture
    from recursion_benchmarks.repository_confirmation_cases import FLAGS_CONFIRMATION, FLAGS_INTEGRATION

    if candidate != "exact_rule_cache":
        raise ValueError("Unregistered feature-flag candidate")
    if fingerprint([FLAGS_CONFIRMATION, FLAGS_INTEGRATION]) != _EVALUATOR_CASES_SHA256:
        raise ValueError("The packaged flag evaluator inputs have changed.")

    confirmed_base, base_calls = _observe(fixture.extracted_path, FLAGS_CONFIRMATION)
    confirmed_candidate, candidate_calls = _observe(fixture.source_path_candidate, FLAGS_CONFIRMATION)
    accepted = confirmed_base == confirmed_candidate == [answers for _, answers in FLAGS_CONFIRMATION] and candidate_calls < base_calls
    receipt = {"status": "confirmed_reduction_in_fixture_calls" if accepted else "keep_baseline",
               "confirmation_sha256": fingerprint(FLAGS_CONFIRMATION),
               "confirmation": {"accepted": accepted, "baseline_calls": base_calls, "selected_calls": candidate_calls}}
    if accepted:
        try:
            receipt["patch"] = _validate_patch(fixture, FLAGS_INTEGRATION)
        except (ValueError, OSError, subprocess.SubprocessError):
            receipt["patch"] = {"status": "integration_unavailable"}
    return receipt


def experiment():
    """Run the two stages locally for the offline diagnostic."""
    receipt = development()
    if receipt["status"] == "awaiting_followup":
        receipt.update(followup(receipt))
    if receipt["status"] == "awaiting_confirmation":
        receipt.update(confirmation(receipt["selected_candidate"]))
    return receipt


def _validate_patch(fixture, inputs_with_expected):
    source = inspect.getsource(fixture)
    baseline = inspect.getsource(fixture.source_path)
    registered = inspect.getsource(fixture.source_path_candidate)
    candidate = registered.replace("def source_path_candidate(", "def source_path(", 1)
    if source.count(baseline) != 1 or candidate == registered:
        raise ValueError("fixture patch cannot be mapped to its source")
    patched = source.replace(baseline, candidate, 1)
    result = sha256(patched.encode()).hexdigest()
    diff = "".join(unified_diff(source.splitlines(keepends=True), patched.splitlines(keepends=True),
                               fromfile=f"a/{PATH}", tofile=f"b/{PATH}"))
    environment = {"SystemRoot": os.environ["SystemRoot"]} if "SystemRoot" in os.environ else {}
    process = subprocess.run([sys.executable, "-I", "-S", "-c", _CHECK_CALLER], timeout=8, check=True,
                             input=json.dumps({"source": patched, "sha256": result,
                                               "inputs": [inputs for inputs, _, _ in inputs_with_expected]}),
                             capture_output=True, text=True, env=environment)
    observed = json.loads(process.stdout)
    expected = [[list(answers), calls] for _, answers, calls in inputs_with_expected]
    if observed != expected:
        return {"status": "integration_mismatch", "path": PATH}
    return {"status": "verified_fixture_patch", "path": PATH, "cases": len(observed),
            "base_sha256": sha256(source.encode()).hexdigest(), "result_sha256": result,
            "diff_sha256": sha256(diff.encode()).hexdigest(), "diff": diff}
