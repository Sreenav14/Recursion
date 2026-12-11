"""ENG-01 exact-scope scoring of output from the trusted instrumented guest harness.

Only the evaluator may read the pinned case pack. Projects can receive the raw
compatibility rows and workload spec at launch, never the expected outcomes.
Candidate source is neither imported nor executed by this scorer.
"""

from hashlib import sha256
import json
from uuid import UUID

from ..api.object_storage import ObjectRef
from ..kernel import Scope
from .architecture_benchmark_inputs import independent_evaluator_input, public_model_input
from .architecture_forecast_evaluator import _digest, _read
from .research_metrics import _strict_json

TASK = "ENG-01"
# Owner manifest: dfd57ed884d27225f82faead11aa6f4139776b96d513c927e24634accdaf3495.
PUBLIC_SHA256 = "b28cc23fc6d902fcb8d47bb3b15cdf10255fcee5e6cd93d9ac0b9fc469903242"
EVALUATOR_SHA256 = "2e1fb88352f7a25da18fd5293e9dfb29053cf7dc7c5177fc89e9c52cea0c64f9"
CASE_COUNT = 4
WORKLOAD_SIZE = 1200
DISTINCT_TAGS = 600
MAX_READS = 12000
DECLARED_BASELINE_READS = 722400
MAX_PREDICTION_BYTES = 4096
_WORKLOAD_DESCRIPTOR = {"size": WORKLOAD_SIZE, "distinct_tags": DISTINCT_TAGS,
                        "order": "tag-{j mod 600:03d}", "units": "(j mod 7)-3"}


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def _pack(evaluator_sha256, evaluator_bytes):
    if evaluator_sha256 != EVALUATOR_SHA256:
        raise ValueError("The evaluator pin is not the frozen ENG-01 version.")
    packet = independent_evaluator_input(TASK, evaluator_sha256, evaluator_bytes)
    confirmation, gates = packet["confirmation"], packet["gates"]
    if (set(confirmation) != {"cases", "expected", "workload"}
            or len(confirmation["cases"]) != CASE_COUNT or len(confirmation["expected"]) != CASE_COUNT
            or confirmation["workload"] != _WORKLOAD_DESCRIPTOR
            or gates["max_field_reads_per_workload"] != MAX_READS
            or gates["reference_field_reads_for_workload"] != DECLARED_BASELINE_READS
            or gates["required_behavior_case_pass_fraction"] != 1.0):
        raise ValueError("The compatibility or workload contract does not match ENG-01.")
    return confirmation


def engineer_pilot_guest_input(evaluator_sha256, evaluator_bytes):
    """Project trusted launch inputs only; use inside the evaluator role."""
    confirmation = _pack(evaluator_sha256, evaluator_bytes)
    return _canonical({"task": TASK, "cases": confirmation["cases"], "workload": confirmation["workload"]})


def _ordered_pairs(value, limit):
    if (type(value) is not list or len(value) > limit
            or any(type(pair) is not list or len(pair) != 2 or type(pair[0]) is not str
                   or len(pair[0]) > 256 or type(pair[1]) is not int or abs(pair[1]) > 10**9 for pair in value)):
        return False
    return len({pair[0] for pair in value}) == len(value)


def _count(n):
    return type(n) is int and 0 <= n <= 10**9


def _workload_expected():
    # Oracle independent of applicant source or the trusted counting wrapper.
    # The two occurrences of each tag are j and j+600, in that sequence.
    return [[f"tag-{j:03d}", (j % 7) + ((j + DISTINCT_TAGS) % 7) - 6]
            for j in range(DISTINCT_TAGS)]


def _assess_engineering_report_bytes(*, public_sha256, public_bytes, evaluator_sha256, evaluator_bytes,
                                      predictions_sha256, predictions_bytes):
    """Score a sealed, runner-produced report; do not accept an arm's self-report."""
    if public_sha256 != PUBLIC_SHA256:
        raise ValueError("The public pin is not the frozen ENG-01 version.")
    public_model_input(TASK, public_sha256, public_bytes)
    confirmation = _pack(evaluator_sha256, evaluator_bytes)
    features = engineer_pilot_guest_input(evaluator_sha256, evaluator_bytes)
    if (type(predictions_bytes) is not bytes or not 1 <= len(predictions_bytes) <= MAX_PREDICTION_BYTES
            or not _digest(predictions_sha256) or sha256(predictions_bytes).hexdigest() != predictions_sha256):
        raise ValueError("The trusted report exceeds limits or fails its exact pin.")
    report = _strict_json(predictions_bytes.decode("utf-8"))
    if (type(report) is not dict or set(report) != {"case_outputs", "workload_output_sha256", "field_reads", "workload_field_reads"}
            or type(report["case_outputs"]) is not list or len(report["case_outputs"]) != CASE_COUNT
            or not all(_ordered_pairs(output, len(rows))
                       for output, rows in zip(report["case_outputs"], confirmation["cases"], strict=True))
            or not _digest(report["workload_output_sha256"])
            or type(report["field_reads"]) is not list or len(report["field_reads"]) != CASE_COUNT
            or not all(_count(value) for value in report["field_reads"])
            or not _count(report["workload_field_reads"])):
        raise ValueError("Malformed instrumented compatibility or workload output.")
    passed = sum(got == expected for got, expected in zip(report["case_outputs"], confirmation["expected"], strict=True))
    workload_correct = report["workload_output_sha256"] == sha256(_canonical(_workload_expected())).hexdigest()
    workload_reads = report["workload_field_reads"]
    read_limit_met = workload_reads <= MAX_READS
    return {
        "task": TASK, "split": "synthetic_pilot_confirmation", "public_sha256": public_sha256,
        "evaluator_sha256": evaluator_sha256, "predictions_sha256": predictions_sha256,
        "workload_sha256": sha256(features).hexdigest(),
        "metrics": {"compatibility_passed": passed, "compatibility_total": CASE_COUNT,
                    "workload_correct": workload_correct, "workload_rows": WORKLOAD_SIZE,
                    "workload_field_reads": workload_reads, "workload_field_reads_cap": MAX_READS,
                    "workload_field_reads_cap_met": read_limit_met,
                    "baseline_field_reads_declared": DECLARED_BASELINE_READS,
                    "correctness_and_field_reads_gate_met": passed == CASE_COUNT and workload_correct and read_limit_met},
    }


def _validate_scope(scope):
    if type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int:
        raise PermissionError("The engineering evaluator requires an exact nonzero scope.")
    return f"{scope.workspace_id}/{scope.project_id}"


def project_engineering_case_object(*, scope, evaluator_ref, case_store):
    """Read protected case object under the evaluator role, emitting only launch features."""
    prefix = _validate_scope(scope)
    if type(evaluator_ref) is not ObjectRef or evaluator_ref.sha256 != EVALUATOR_SHA256:
        raise PermissionError("The exact frozen ENG-01 evaluator ref is required.")
    packed = _read(case_store, evaluator_ref, bucket="ar-benchmarks",
                   key=f"architecture-pilot/{prefix}/{TASK}/evaluator/{EVALUATOR_SHA256}", maximum=256 * 1024)
    return engineer_pilot_guest_input(evaluator_ref.sha256, packed)


def score_architecture_engineering_objects(**_args):
    # A checksum authenticates bytes, not whether candidate code could forge
    # the count. No flags or unverified claims may activate the live scorer.
    raise PermissionError("ENG-01 automatic field-read instrumentation is not verified.")
