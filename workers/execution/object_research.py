"""Adapt a versioned object comparison to the existing fenced guest lifecycle."""

from datetime import datetime
import logging
from types import SimpleNamespace
from uuid import UUID

from research.api.object_storage import ObjectRef
from research.experiments.object_research_runner import run_object_research
from research.experiments.research_environment import RESOURCE_PROFILE, ResearchEnvironment
from research.experiments.restricted_candidate import RestrictedCandidateApproval
from research.experiments.restricted_worker import process_restricted_claim
from research.persistence.object_research_launch import OBJECT_RESEARCH_ADAPTER, resolve_object_research_launch

logger = logging.getLogger(__name__)

_EVALUATOR_ONLY = frozenset({"case_object","protected_cohort_sha256","targets","protected_labels",
                            "case_count","sample_ids","pair"})


async def work_object_execution(transport, provider, store, *, owner, claim, host_ready, retention=None):
    if (claim.get("execution_profile") != OBJECT_RESEARCH_ADAPTER or _EVALUATOR_ONLY & claim.keys()):
        raise PermissionError("Expected a runner-only object research claim")
    scope=transport.scope
    job_id=UUID(claim["id"])
    fence=claim["fence"]
    deadline=datetime.fromisoformat(claim["deadline"])
    if type(fence) is not int or fence < 1 or deadline.tzinfo is None:
        raise ValueError("Invalid object research lease")
    approval=RestrictedCandidateApproval(
        scope=scope,plan_id=UUID(claim["plan_id"]),evaluation_id=UUID(claim["comparison_id"]),
        baseline_version=claim["baseline_version"],candidate_version=claim["candidate_version"],
        feature_names=(),input_sha256=claim["input_sha256"],runtime_version=claim["runtime_version"],
        image_digest=claim["image_digest"],execution_profile=OBJECT_RESEARCH_ADAPTER,
    )
    if any(approval.attempt_id(lane)!=UUID(claim[f"{lane}_attempt_id"]) for lane in ("baseline","candidate")):
        raise PermissionError("Object research claim did not use the canonical cleanup identity")
    environment=ResearchEnvironment.verify_provenance(claim["environment"],
        expected_sha256=claim["environment_sha256"],workspace_id=scope.workspace_id,project_id=scope.project_id,
        expected_profile=RESOURCE_PROFILE)
    if environment.image_digest!=claim["image_digest"]:
        raise PermissionError("Object research image differs from its approval")
    dataset_ref=ObjectRef(**claim["feature_object"])

    async def run_pair(active):
        lanes={}
        for lane in ("baseline","candidate"):
            phase = "profile_selection"
            try:
                profile=claim[f"{lane}_profile"]
                if isinstance(profile,(tuple,list)):
                    slug,revision,digest=profile
                else:
                    slug,revision,digest=profile["profile"],profile["revision"],profile["contract_sha256"]

                def approved():
                    with transport._transaction(evaluating=False) as cursor:
                        resolve_object_research_launch(cursor,scope,profile=slug,revision=revision,
                            contract_sha256=digest,manifest=claim[lane],version_sha256=claim[f"{lane}_version"],
                            environment_provenance=claim["environment"],runtime_version=claim["runtime_version"])
                    return True

                phase = "guest_lifecycle"
                lanes[lane]=await run_object_research(provider,store,scope=scope,attempt=approval.attempt_id(lane),
                    manifest=claim[lane],version_sha256=claim[f"{lane}_version"],environment=environment,
                    dataset_ref=dataset_ref,approved=approved,active=active,host_ready=host_ready,
                    reserve_output=(lambda **parts: retention.reserve_put(job_id,owner,fence,**parts))
                        if retention is not None else None,
                    record_output=(lambda **parts: retention.record_put(job_id,owner,fence,**parts))
                        if retention is not None else None)
                phase = "receipt_pin"
                if lanes[lane].input_sha256!=claim["input_sha256"]:
                    raise ValueError("Runner and durable input bundle hashes differ")
            except Exception:
                # Correlate with the fenced claim; never log guest output or exception text.
                logger.warning("Object comparison lane failed: job=%s fence=%d lane=%s phase=%s", job_id, fence, lane, phase)
                raise
        return SimpleNamespace(**lanes)

    def finish(result,error):
        results=None if result is None else {"baseline":result.baseline,"candidate":result.candidate}
        return transport.handoff_results(job_id,owner,fence,results=results,error=error)

    return await process_restricted_claim(transport,provider,owner=owner,job_id=job_id,fence=fence,
        deadline=deadline,approval=approval,baseline=claim["baseline"],candidate=claim["candidate"],rows=None,
        resources_available=lambda:host_ready(environment.resources),recovering=claim.get("recovering",False),
        operation_factory=run_pair,finish_result=finish)

