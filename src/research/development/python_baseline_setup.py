"""Owner-supervisor handoff for an existing selected reference workspace."""
import json
import re
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import TypeAdapter

from ..api.object_storage import ObjectRef, baseline_source_metadata_eligible
from ..evaluation.python_contract_proposal import PythonEvaluationProposal
from ..evaluation.scalar_reference_proposal import scalar_reference_manifest_from_pins
from ..evaluation.reference_manifests import reference_manifest_from_pins
from ..evaluation.research_metrics import ResearchMetricSpec
from ..experiments.research_environment import RESOURCE_PROFILE
from ..kernel import Scope
from ..kernel.research_contracts import PlannedGeneratedReference, PlannedScalarReference
from ..kernel.research_resources import ResearchResourceBudget
from ..persistence.object_result_transport import ObjectResultTransport
from ..persistence.python_baseline_publication import read_python_baseline_source
from ..persistence.python_evaluation_packages import infer_development_metric, prepare_python_baseline
from ..persistence.runtime_catalog import RuntimeCatalog
from .primary_profile import REGULAR_WORKSPACE


_BASELINE_RESERVE = "ar.reserve_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea)"


@dataclass(frozen=True, slots=True)
class PendingReference:
    plan_id: UUID
    plan_sha256: str
    dataset: dict
    proposal: PythonEvaluationProposal
    resources: ResearchResourceBudget
    source: ObjectRef | None = field(repr=False)
    recipe: PlannedScalarReference | PlannedGeneratedReference | None = field(default=None, repr=False)


def pending_python_reference(control_connect, scope, *, approved_scopes=frozenset()):
    """Read one current owner-requested plan through the existing control identity."""
    if (type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
            or (str(scope.workspace_id) != REGULAR_WORKSPACE and scope not in approved_scopes)):
        raise PermissionError("First-baseline setup requires a commissioned project")
    ids = (scope.workspace_id, scope.project_id)
    with control_connect() as conn, conn.transaction(), conn.cursor() as cursor:
        cursor.execute("SELECT set_config('app.workspace_id',%s,true)", (str(scope.workspace_id),))
        cursor.execute("SELECT to_regprocedure(%s) IS NOT NULL", (_BASELINE_RESERVE,))
        if cursor.fetchone() != (True,):
            return None
        cursor.execute("""
            SELECT i.id,i.plan_sha256,i.plan->>'objective',i.plan->'development_dataset',
                   i.plan->'python_execution_resources',coalesce(i.plan->'python_scalar_reference',
                       i.plan->'python_generated_reference'),
                   i.plan#>'{objective_understanding,clarification_answers}',
                   a.bucket,a.object_key,a.object_version,a.sha256,a.size_bytes,a.media_type,i.plan->'constraints'
            FROM ar.research_intakes i
            JOIN ar.python_plan_review_requests q
                ON (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=(i.workspace_id,i.project_id,i.id,i.plan_sha256)
            JOIN ar.memberships m ON (m.workspace_id,m.user_id)=(q.workspace_id,q.requested_by) AND m.role='owner'
            LEFT JOIN ar.artifacts a ON (a.workspace_id,a.project_id)=(i.workspace_id,i.project_id)
                AND a.id::text=i.plan#>>'{python_reference_baseline,artifact_id}'
            CROSS JOIN LATERAL ar.python_plan_review_view(i.workspace_id,i.project_id,i.id,i.plan_sha256) v
            WHERE (i.workspace_id,i.project_id)=(%s,%s) AND i.plan->'python_evaluation_draft'='true'::jsonb
              AND jsonb_typeof(i.plan->'python_execution_resources')='object'
              AND jsonb_typeof(i.plan->'development_dataset')='object'
              AND v.status='pending'
              AND ((i.plan->'python_scalar_reference' IS NULL AND i.plan->'python_generated_reference' IS NULL
                    AND a.status='ready' AND a.bucket='ar-artifacts' AND a.kind='manual_evidence' AND a.media_type='application/json'
                    AND a.object_version=i.plan#>>'{python_reference_baseline,object_version}'
                    AND a.sha256=i.plan#>>'{python_reference_baseline,artifact_sha256}'
                    AND to_jsonb(a.size_bytes)=i.plan#>'{python_reference_baseline,size_bytes}'
                    AND (a.retention_until IS NULL OR a.retention_until>clock_timestamp()))
                   OR (a.id IS NULL AND i.plan->'python_reference_baseline' IS NULL
                       AND i.plan->'python_generated_reference' IS NULL
                       AND jsonb_typeof(i.plan->'python_scalar_reference')='object')
                   OR (a.id IS NULL AND i.plan->'python_reference_baseline' IS NULL
                       AND i.plan->'python_scalar_reference' IS NULL
                       AND jsonb_typeof(i.plan->'python_generated_reference')='object'))
              AND NOT EXISTS (SELECT FROM ar.research_intakes next
                              WHERE (next.workspace_id,next.project_id,next.supersedes_plan_id)=(i.workspace_id,i.project_id,i.id))
              AND NOT EXISTS (SELECT FROM ar.research_runs r
                              WHERE (r.workspace_id,r.project_id,r.plan_id)=(i.workspace_id,i.project_id,i.id))
              AND NOT EXISTS (SELECT FROM ar.python_evaluation_packages pack
                              WHERE (pack.workspace_id,pack.project_id,pack.plan_id)=(i.workspace_id,i.project_id,i.id))
            ORDER BY q.requested_at DESC,i.id LIMIT 1
        """, ids)
        row = cursor.fetchone()
    if row is None:
        return None
    plan, plan_sha, objective, dataset, resources, planned_recipe, answers, *stored = row
    from ..evaluation.baseline_intent import requires_selected_reference
    constraints = stored.pop() if len(stored) == 7 else None
    ref = ObjectRef(*stored[:-1]) if stored[0] is not None else None
    if ref is not None and not baseline_source_metadata_eligible(*ids, ref, stored[-1]):
        return None
    try:
        recipe = (TypeAdapter(PlannedScalarReference | PlannedGeneratedReference).validate_python(planned_recipe)
                  if planned_recipe is not None else None)
        if isinstance(recipe, PlannedScalarReference) and requires_selected_reference(objective, answers, constraints):
            return None
        metric = infer_development_metric(objective, verified_scalar=recipe is not None and
                                          getattr(recipe, "k", None) is None, clarification_answers=answers)
        if metric is None or (metric.k is not None and ref is None
                              and not isinstance(recipe, PlannedGeneratedReference)):
            return None  # Ranking needs an exact owner-selected or verified generated reference.
        # A pinned owner-selected Python workspace can implement an arbitrary
        # compatible ranking method. The independent package reviewer checks
        # its runtime, output schema, resources and frozen development cohort.
        version = UUID(dataset["version_id"])
        limits = ResearchResourceBudget(**resources)
        if ((ref is None) == (recipe is None)
                or (recipe is not None and (recipe.metric, getattr(recipe, "k", None)) != (metric.metric, metric.k))
                or (metric.k is not None and metric.k > limits.max_candidates_per_sample)):
            return None
        if (not version.int or not plan.int or not re.fullmatch(r"[0-9a-f]{64}", plan_sha)
                or limits.max_artifacts > 1):
            return None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    reference_pin = ref.sha256 if ref is not None else recipe.manifest_sha256
    proposal = PythonEvaluationProposal(
        dataset="dataset-" + version.hex, reference_baseline="reference-" + reference_pin[:40],
        resource_profile=RESOURCE_PROFILE, metric=metric.metric, k=metric.k,
        minimum_improvement=0.0, workload="Compare a candidate with the reviewed reference on the frozen development set.",
    )
    return PendingReference(plan, plan_sha, dataset, proposal, limits, ref, recipe)


def prepare_owner_python_reference(control_connect, evaluator_connect, scope, *, source_store, cached,
                                   approved_scopes=frozenset(), reference_source_reader=None):
    """Use separate role sessions and exact source reads; never see protected scoring cases."""
    request = pending_python_reference(control_connect, scope, approved_scopes=approved_scopes)
    if request is None:
        return None
    discovery = ObjectResultTransport(evaluator_connect, scope)
    with discovery._transaction(evaluating=True) as cursor:
        eligible = tuple(m for m in RuntimeCatalog.approved(cursor, scope).values() if RuntimeCatalog._python_eligible(m))
    if len(eligible) != 1:
        return None
    runtime, = eligible
    if cached(runtime.image_ref) is not True:
        return None
    transport = ObjectResultTransport(
        evaluator_connect, scope, expected_image_ref=runtime.image_ref,
        approved_environment=lambda cursor, s, env: s == scope and RuntimeCatalog.match_environment(cursor, s, env),
    )
    try:
        if request.recipe is None:
            manifest, version = read_python_baseline_source(scope, ref=request.source, media_type="application/json",
                                                             source_store=source_store,
                                                             reference_source_reader=reference_source_reader)
            reference_sha = request.source.sha256
        else:
            recipe = request.recipe
            if isinstance(recipe, PlannedGeneratedReference):
                built = reference_manifest_from_pins(
                    method=recipe.method, feature_sha256=recipe.feature_sha256,
                    training_sha256=recipe.training_sha256,
                    metric=ResearchMetricSpec(recipe.metric, recipe.k), period=recipe.period,
                )
            else:
                built = scalar_reference_manifest_from_pins(
                    feature_sha256=recipe.feature_sha256, training_sha256=recipe.training_sha256,
                    metric=ResearchMetricSpec(recipe.metric, None),
                )
            if (built.method, built.workspace_version_sha256, built.manifest_sha256) != (
                    recipe.method, recipe.workspace_version_sha256, recipe.manifest_sha256):
                raise ValueError("The requested reference no longer matches its canonical manifest")
            manifest, version, reference_sha = (json.loads(built.manifest_bytes), built.workspace_version_sha256,
                                                built.manifest_sha256)
    except ValueError:
        # Canonical validation after exact readback is a durable review decision.
        # Transport/permission errors propagate and stay retryable.
        from ..persistence.python_plan_review import decide_review
        decide_review(transport, request.plan_id, request.plan_sha256, decline_reason="policy_mismatch")
        return None
    prepared = prepare_python_baseline(
        transport, plan_id=request.plan_id, plan_sha256=request.plan_sha256, selected_dataset=request.dataset,
        baseline_manifest=manifest, baseline_version_sha256=version, baseline_manifest_sha256=reference_sha,
        runtime_sha256=runtime.digest, proposal=request.proposal, resources=request.resources,
    )
    return (transport, prepared) if prepared is not None else None
