"""Independent evaluation of a fenced object-backed research comparison."""

from io import BytesIO
from re import fullmatch
from uuid import UUID

from ..api.object_storage import ObjectRef, ObjectStorageError
from ..experiments.research_environment import RESOURCE_PROFILE, ResearchEnvironment
from ..kernel import Scope
from ..persistence.object_research_launch import OBJECT_RESEARCH_ADAPTER
from .object_research_metrics import ObjectMetricApproval, ObjectMetricLane, compare_object_research_metrics
from .research_metrics import ResearchMetricSpec, _strict_json


def _score(claim, *, scope, prediction_store, case_store, python_image_digest):
    if (claim.get("execution_profile")!=OBJECT_RESEARCH_ADAPTER
            or claim.get("image_digest")!=python_image_digest
            or type(scope) is not Scope or case_store is prediction_store):
        raise PermissionError("Separate scoped case and prediction readers are required")
    env=ResearchEnvironment.verify_provenance(claim["environment"],expected_sha256=claim["environment_sha256"],
        workspace_id=scope.workspace_id,project_id=scope.project_id,expected_profile=RESOURCE_PROFILE)
    if env.image_digest!=python_image_digest or tuple(data.purpose for data in env.datasets)!=("development_features",):
        raise PermissionError("Only the pinned development environment can be evaluated")
    spec=ResearchMetricSpec(claim["metric"],claim["k"])
    approval=ObjectMetricApproval(spec,scope,UUID(claim["development_split_id"]),env.environment_sha256,
        claim["input_sha256"],claim["protected_cohort_sha256"],claim["runtime_version"],
        claim["baseline_version"],claim["candidate_version"],claim["baseline_receipt_sha256"],
        claim["candidate_receipt_sha256"],ranking_output_limit=claim.get("ranking_output_limit"))
    lanes={}
    for lane in ("baseline","candidate"):
        item=claim["pair"][lane]
        # Only the persisted receipt portion covered by the independent runner pin.
        lanes[lane]=ObjectMetricLane(scope,UUID(item["attempt_id"]),item["workspace_version_sha256"],
            item["environment_sha256"],item["input_sha256"],item["runtime_version"],item["image_digest"],
            item["exit_code"],ObjectRef(**item["predictions"]))
    case=ObjectRef(**claim["case_object"])
    if case.bucket!="ar-benchmarks" or case.size_bytes>env.resources.max_evaluation_bytes:
        raise PermissionError("Unexpected protected development object")
    with BytesIO() as buffer:
        case_store.copy_verified(case,buffer,max_bytes=env.resources.max_evaluation_bytes)
        cases=_strict_json(buffer.getvalue().decode("utf-8"))
    if type(cases) is not list or (claim.get("case_count") is not None and len(cases)!=claim["case_count"]):
        raise ValueError("Development object structure differs from the admitted cohort")
    return compare_object_research_metrics(approval=approval,environment=env,
        baseline=lanes["baseline"],candidate=lanes["candidate"],cases=cases,store=prediction_store)


def work_object_evaluation(transport, *, scope, worker_id, prediction_store, case_store, python_image_digest):
    if not isinstance(python_image_digest,str) or not fullmatch(r"sha256:[a-f0-9]{64}",python_image_digest):
        raise ValueError("Object research requires the approved image digest")
    claim=transport.claim_evaluation(worker_id)
    if claim is None:
        return False
    job_id=UUID(claim["id"])
    if type(claim.get("fence")) is not int or claim["fence"]<1:
        raise ValueError("Invalid object research evaluator lease")
    lease=job_id,worker_id,claim["fence"]
    if not transport.evaluation_active(*lease):
        return True
    try:
        result=_score(claim,scope=scope,prediction_store=prediction_store,case_store=case_store,
                      python_image_digest=python_image_digest)
    except (AttributeError,KeyError,TypeError,ValueError,PermissionError,ObjectStorageError):
        transport.finish_evaluation(*lease,error="restricted_evaluation_rejected_inputs")
    else:
        if transport.evaluation_active(*lease):
            transport.finish_evaluation(*lease,scores=result)
    return True

