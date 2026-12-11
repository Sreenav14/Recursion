"""Claim numeric research only in the existing evaluator role and verify both lanes."""

from re import fullmatch
from uuid import UUID

from ..experiments.research_environment import ResearchEnvironment
from ..experiments.research_python import (
    RESEARCH_PYTHON_PROFILE, check_approved_research_launch, research_python_packet,
)
from ..kernel import Scope, fingerprint
from .research_metrics import (
    ResearchMetricApproval, ResearchMetricLane, ResearchMetricSpec, _strict_json, compare_research_metrics,
)
from .restricted_execution_worker import _identifier, _receipt


def _score(claim, *, scope: Scope, python_image_digest: str):
    profile = claim["execution_profile"]
    if profile != RESEARCH_PYTHON_PROFILE or claim["image_digest"] != python_image_digest:
        raise ValueError("Unapproved numeric execution profile or image")
    environment = ResearchEnvironment.verify_provenance(
        claim["environment"], expected_sha256=claim["environment_sha256"],
        workspace_id=scope.workspace_id, project_id=scope.project_id,
    )
    if environment.image_digest != python_image_digest or len(environment.datasets) != 1:
        raise ValueError("Unapproved numeric execution environment")
    if environment.datasets[0].purpose != "development_features":
        raise ValueError("Expected a development evaluation cohort")

    public_input = claim["public_input"]
    datasets = dict(
        environment=environment, approved_environment_sha256=claim["environment_sha256"], input_bytes=public_input,
        dataset_id=UUID(claim["dataset_id"]), version_id=UUID(claim["dataset_version_id"]),
        schema_sha256=claim["input_schema_sha256"],
    )
    spec = ResearchMetricSpec(claim["metric"], claim["k"])
    approval = ResearchMetricApproval(
        spec, profile, claim["runtime_version"], python_image_digest, claim["input_sha256"],
        claim["protected_cohort_sha256"], claim["baseline_version"], claim["candidate_version"],
    )
    lanes = {}
    for name in ("baseline", "candidate"):
        workspace = claim[name]
        approved_runner = claim[f"{name}_profile"]
        version = claim[f"{name}_version"]
        if approved_runner.get("evaluator_adapter") != "numeric-metrics":
            raise ValueError("Unapproved numeric evaluator adapter")
        contract_sha256 = check_approved_research_launch(
            approved_runner, manifest=workspace, environment=environment, runtime_version=claim["runtime_version"],
        )
        _, expected_proof = research_python_packet(workspace, expected_version=version, **datasets)
        receipt = _receipt(claim["pair"][name])
        if any(output.size_bytes > environment.resources.max_capture_bytes
               for output in (receipt.stdout, receipt.stderr, receipt.artifact)):
            raise ValueError("Numeric receipt exceeds its approved capture budget")
        proof = _strict_json(receipt.artifact.text)
        elapsed_ns = proof.get("command_wall_ns") if isinstance(proof, dict) else None
        if type(elapsed_ns) is not int or not 1 <= elapsed_ns <= environment.resources.wall_seconds * 1_000_000_000:
            raise ValueError("Numeric command timing evidence is missing or unapproved")
        expected_proof |= {"contract_sha256": contract_sha256, "command_wall_ns": elapsed_ns}
        if expected_proof != proof:
            raise ValueError("Numeric provenance differs from the independently verified launch")
        lanes[name] = ResearchMetricLane(
            version, claim[f"{name}_receipt_sha256"], fingerprint(expected_proof), receipt,
        )
    return compare_research_metrics(
        approval=approval, **lanes, public_input=public_input, sample_ids=claim["sample_ids"],
        protected_labels=claim["protected_labels"], public_candidate_ids=claim["public_candidate_ids"],
    )


def work_numeric_evaluation(transport, *, scope: Scope, worker_id: str, python_image_digest: str) -> bool:
    """Score at most one fenced claim. Never publish raw outputs, labels or exceptions."""
    if not isinstance(python_image_digest, str) or not fullmatch(r"sha256:[a-f0-9]{64}", python_image_digest):
        raise ValueError("Numeric evaluation requires an explicitly approved image")
    claim = transport.claim_evaluation(worker_id)
    if claim is None:
        return False
    job_id, fence = _identifier(claim["id"]), claim["fence"]
    if type(fence) is not int or fence < 1:
        raise ValueError("Invalid numeric evaluator lease")
    lease = (job_id, worker_id, fence)
    if not transport.evaluation_active(*lease):
        return True
    try:
        result = _score(claim, scope=scope, python_image_digest=python_image_digest)
    except (AttributeError, KeyError, TypeError, ValueError, PermissionError):
        transport.finish_evaluation(*lease, error="restricted_evaluation_rejected_inputs")
    else:
        transport.finish_evaluation(*lease, scores=result)
    return True
