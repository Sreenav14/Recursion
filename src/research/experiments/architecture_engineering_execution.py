"""Trusted feature projection and fail-closed launch gate for preregistered ENG-01.

The existing networkless guest controls resource limits and seals output, but
does not independently attest every row-field read in ordinary Python/stdlib.
Candidate callbacks, self-reported counters, or a narrower language subset do
not satisfy the frozen performance criterion. No execution is admitted here.
"""

import json

from ..evaluation.architecture_benchmark_inputs import public_model_input
from .architecture_benchmark_execution import FORECAST_PILOT_BUDGET

TASK = "ENG-01"
PUBLIC_SHA256 = "b28cc23fc6d902fcb8d47bb3b15cdf10255fcee5e6cd93d9ac0b9fc469903242"
_DECLARED_WORKLOAD = {"size": 1200, "distinct_tags": 600,
                      "order": "tag-{j mod 600:03d}", "units": "(j mod 7)-3"}
CASE_COUNT = 4
MAX_WORKLOAD_FIELD_READS = 12_000


class EngineeringInstrumentationUnavailable(PermissionError):
    """No preregistration-compatible trusted counter is configured."""

    code = "eng01_field_read_instrumentation_unverified"


def engineering_pilot_guest_input(public_sha256, public_bytes, *, cases, workload):
    """Seal evaluator-approved raw feature rows; accept no expected or scoring data."""
    if public_sha256 != PUBLIC_SHA256:
        raise ValueError("The public input pin did not match the independently preregistered ENG-01 dossier")
    dossier = json.loads(public_model_input(TASK, public_sha256, public_bytes).public_bytes)
    policies = dossier.get("common_policy")
    if (type(policies) is not dict or policies.get("wall_seconds") != FORECAST_PILOT_BUDGET.wall_seconds
            or policies.get("max_field_reads_per_workload") != MAX_WORKLOAD_FIELD_READS):
        raise ValueError("The pinned engineering dossier does not match the preregistered wall and read limits")
    if (type(workload) is not dict or workload != _DECLARED_WORKLOAD
            or any(type(workload[key]) is not type(value) for key, value in _DECLARED_WORKLOAD.items())):
        raise ValueError("Expected the exact frozen workload description")
    if (type(cases) is not list or len(cases) != CASE_COUNT
            or any(type(case) is not list or len(case) > 256 for case in cases)):
        raise ValueError("Expected exactly four bounded compatibility row lists")
    if any(type(row) is not dict or row.keys() != {"tag", "units"}
           or type(row["tag"]) is not str or type(row["units"]) is not int
           for case in cases for row in case):
        raise ValueError("Compatibility features contain fields outside the frozen row contract")
    try:
        data = json.dumps({"task": TASK, "cases": cases, "workload": workload}, sort_keys=True,
                          separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
    except (ValueError, OverflowError) as exc:
        raise ValueError("Engineering features exceed the bounded native serialization profile") from exc
    if not 1 <= len(data) <= FORECAST_PILOT_BUDGET.max_dataset_bytes:
        raise ValueError("Engineering features exceed the unchanged pilot dataset budget")
    return data


def require_engineering_pilot_instrumentation():
    """Do not run a guest or score an unverifiable performance measurement."""
    raise EngineeringInstrumentationUnavailable(
        "ENG-01 needs independently attested row-field counts without narrowing the frozen Python contract."
    )


async def run_engineering_pilot(provider, *, scope, attempt_id, manifest, expected_version,
                                public_sha256, public_bytes, cases, workload, image_ref, active, approved, host_ready):
    """Reserved native entry point; an unverified instrumentation lane is a hard stop."""
    require_engineering_pilot_instrumentation()
