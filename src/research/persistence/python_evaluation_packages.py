"""Exact owner drafts and independently scored development package approval."""
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import json
import re
from types import SimpleNamespace
from typing import Annotated, Literal, NamedTuple, TYPE_CHECKING
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator

from ..evaluation.python_contract_proposal import Key, PythonEvaluationProposal, Short, Threshold
from ..evaluation.research_metrics import Direction, Metric, ResearchMetricSpec, _strict_json
from ..experiments.research_environment import (
    RESOURCE_PROFILE, ObjectDatasetHandle, ResearchEnvironment, ResearchResourceBudget, WheelPin,
)
from ..experiments.workspace import ExperimentalWorkspace
from ..experiments.runtime_catalog import RuntimeRequest
from ..kernel import Problem, Scope, fingerprint
from ..kernel.contracts import Contract
from ..kernel.research_contracts import ClarificationAnswer, Digest, PlanRevision
from .execution_profiles import ExecutionProfiles, ProfileRegistration
from .runtime_catalog import RuntimeCatalog

OBJECT_RANKING_PREDICTION_SCHEMA_SHA256 = fingerprint({
    "schema": "object-ranking-predictions-v1",
    "encoding": "utf-8",
    "format": "strict-json",
    "shape": "ordered-array",
    "length": "exact-development-cohort-size",
    "item": {"type": "ordered-array", "unique": True, "maximum_length": "approved-cutoff",
             "items": "approved-candidate-identifiers"},
})

if TYPE_CHECKING:
    from ..development.reusable_python_policy import ReusablePythonPolicy


class PythonEvaluationMetricIntent(Contract):
    """Owner selected the exact inputs and requested evaluator-side scoring design."""
    dataset: Key
    reference_baseline: Key
    resource_profile: Key
    workload: Short
    minimum_improvement: Threshold = 0.0
    runtime_request: RuntimeRequest | None = None


_SUPPORTED_METRICS = (
    ("mae", r"(?:mae|mean absolute error)"),
    ("rmse", r"(?:rmse|root mean square(?:d)? error)"),
    ("ndcg_at_k", r"(?:ndcg|normalized discounted cumulative gain)"),
    ("recall_at_k", r"recall"),
)


def _metric_names(text):
    return {metric for metric, pattern in _SUPPORTED_METRICS if re.search(rf"\b{pattern}\b", text)}


def _metric_excluded(text):
    metric = "|".join(pattern for _, pattern in _SUPPORTED_METRICS)
    subject = rf"\b(?:{metric})\b"
    verb = r"(?:us(?:e|ing)|measur\w*|scor\w*|report\w*|evaluat\w*|calculat\w*|choos\w*|select\w*)"
    return bool(re.search(
        rf"\b(?:no|not|avoid|exclude|never|without|skip|don't|do not)\s+"
        rf"(?:{verb}\s+)?(?:(?:the|any|a|an)\s+)*{subject}"
        rf"|{subject}(?:@\s*\d+)?\s+(?:(?:must|should|is|shall|will)\s+)?"
        r"(?:not\s+(?:be\s+)?(?:used|measured|reported|scored|selected|allowed)|(?:is\s+)?excluded)\b",
        text,
    ))


def infer_development_metric(objective, *, verified_scalar=False, clarification_answers=None):
    """Only the objective and user answers may supply a metric or cutoff."""
    if type(objective) is not str or not 0 < len(objective) <= 6000:
        return None
    if clarification_answers is None:
        clarification_answers = []
    if not isinstance(clarification_answers, list) or len(clarification_answers) > 6:
        return None
    try:
        answers = [ClarificationAnswer.model_validate(item).answer.casefold() for item in clarification_answers]
    except ValueError:
        return None
    text = "\n".join([objective.casefold(), *answers])
    chosen = _metric_names(text)
    if _metric_excluded(text):
        return None
    if len(chosen) > 1:
        if any(_metric_names(answer) for answer in answers):
            return None  # A verified scalar default cannot override contradictory user answers.
        # Both losses apply to one scalar target. Prefer typical absolute
        # error unless the objective explicitly prioritizes large misses.
        if (not verified_scalar or chosen != {"mae", "rmse"}
                or not re.search(r"\b(?:forecast\w*|predict\w*|regression|estimat\w*)\b", text)
                or re.search(r"\b(?:classification|ranking|retrieval|primary|prioriti[sz]\w*|outlier\w*)\b", text)):
            return None
        chosen = {"mae"}
    raw_cutoffs = re.findall(r"(?:@\s*|\btop[- ]|\b(?:recall|ndcg)\s+at\s+)([0-9]+)\b", text)
    if chosen.intersection({"ndcg_at_k", "recall_at_k"}):
        raw_cutoffs.extend(re.findall(r"\bk\s*=\s*([0-9]+)\b", text))
    if any(len(raw) > 3 for raw in raw_cutoffs):
        return None
    cutoffs = {int(raw) for raw in raw_cutoffs}
    if len(cutoffs) > 1:
        return None
    k = next(iter(cutoffs), None)
    if chosen:
        metric = next(iter(chosen))
    elif (verified_scalar and k is None and re.search(r"\b(?:predict\w*|regression|estimat\w*)\b", text)
          and not re.search(r"\b(?:classif\w*|rank\w*|retrieval|asymmetr\w*|quantile\w*|distribution|"
                            r"squared|mse|mape|r2|r²|r-squared|outlier\w*|auc|f1|median|percentage)\b", text)):
        metric = "mae"
    elif k is not None and re.search(r"\b(?:rank|ranking|retrieval|recommendations?|search results)\b", text):
        metric = "ndcg_at_k" if re.search(r"\b(?:graded relevance|rank order|ranking quality)\b", text) else "recall_at_k"
    elif k is None and re.search(r"\b(?:forecast|predict|estimate)\b", text) and re.search(
        r"\b(?:numeric|continuous|regression|time series)\b", text,
    ) and not re.search(r"\b(?:classification|asymmetr\w*|quantile|distribution|squared)\b", text):
        metric = "mae"
    else:
        return None
    try:
        return ResearchMetricSpec(metric, k)
    except ValueError:
        return None


def infer_plan_development_metric(cursor, scope, objective, selected, *, clarification_answers=None):
    """Require a trusted attestation for the exact dataset before defaulting."""
    explicit = infer_development_metric(objective, clarification_answers=clarification_answers)
    if explicit is not None or selected is None:
        return explicit, False
    inferred = infer_development_metric(objective, verified_scalar=True, clarification_answers=clarification_answers)
    if inferred is None:
        return None, False
    from .research_intake import _trusted_scalar_reference

    if _trusted_scalar_reference(cursor, scope, selected, inferred.metric) is None:
        return None, False
    return inferred, True


class PythonFeatureObjectPins(Contract):
    bucket: Literal["ar-sources"]
    key: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    version_id: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    sha256: Digest
    size_bytes: Annotated[int, Field(ge=1, le=33554432)]


class PythonEvaluationPackageRequest(Contract):
    plan_sha256: Digest
    revision: PlanRevision
    proposal: PythonEvaluationProposal | PythonEvaluationMetricIntent
    profile: ProfileRegistration
    environment: dict
    baseline_manifest: dict
    feature_object: PythonFeatureObjectPins
    approved_baseline_contract_sha256: Digest | None = None

    @field_validator("profile", mode="before")
    @classmethod
    def _profile_json(cls, value):
        if type(value) is dict:
            return ProfileRegistration.model_validate_json(json.dumps(value, allow_nan=False))
        return value


class PythonEvaluationPackageView(Contract):
    plan_sha256: Digest
    package_sha256: Digest
    profile: str
    profile_revision: int
    status: str


class PythonEvaluationPackageDiscovery(Contract):
    status: Literal["unavailable", "missing_assets", "existing_profile_needs_package", "package_requested"]
    package: PythonEvaluationPackageView | None = None
    suggested_metric: str | None = None
    suggested_k: int | None = None
    suggested_metric_reason: Literal["verified_scalar_typical_error"] | None = None
    development_dataset: Literal["not_selected", "not_ready", "ready"] = "not_selected"
    requirements: "PythonObjectiveEvaluationRequirements | None" = None
    feature_receipt: Literal["not_applicable", "unavailable", "missing", "ready"] = "not_applicable"
    runtime_catalog: Literal["unchecked", "needs_review", "missing", "available"] = Field(
        default="unchecked", exclude=True,
    )
    baseline_catalog: Literal["unchecked", "unavailable", "missing", "available"] = Field(
        default="unchecked", exclude=True,
    )
    automatic_setup_blocker: Literal[
        "select_development_dataset", "development_dataset_not_ready", "feature_receipt_unavailable",
        "feature_receipt_missing", "confirm_independent_scoring_rule", "approved_runtime_required",
        "runtime_catalog_needs_review", "approved_baseline_required", "exact_profile_compatibility_unverified",
    ] | None = None

    def setup_checks(self) -> list[dict[str, str]]:
        """Describe observed prerequisites without turning discovery into an execution grant."""
        checks = {
            "dataset": ("waiting", "Dataset discovery is unavailable."),
            "feature": ("waiting", "Feature validation requires a ready development split."),
            "metric": ("waiting", "The scoring rule has not been checked here."),
            "runtime": ("waiting", "Exact runtime compatibility has not been verified."),
            "baseline": ("waiting", "An exact baseline match has not been verified."),
        }
        if self.status != "unavailable":
            checks["dataset"] = {
                "not_selected": ("blocked", "Select a development dataset for this plan."),
                "not_ready": ("blocked", "The selected dataset has no available pinned development split."),
                "ready": ("ready", "The pinned development split is available."),
            }[self.development_dataset]
            if self.development_dataset == "ready":
                checks["feature"] = {
                    "not_applicable": ("waiting", "The feature receipt has not been checked."),
                    "unavailable": ("blocked", "Feature receipt verification is unavailable."),
                    "missing": ("blocked", "The selected dataset needs a feature receipt."),
                    "ready": ("ready", "A feature receipt exists for the selected dataset."),
                }[self.feature_receipt]
            requirements = self.requirements
            if requirements or self.automatic_setup_blocker == "confirm_independent_scoring_rule":
                checks["metric"] = ("blocked", "Confirm the scoring rule for independent evaluation.")
            if (requirements and requirements.score_design == "inferred" and requirements.metric
                    and self.automatic_setup_blocker != "confirm_independent_scoring_rule"):
                try:
                    spec = ResearchMetricSpec(requirements.metric, requirements.cutoff)
                except ValueError:
                    spec = None
                if spec and requirements.direction in (None, spec.direction):
                    cutoff = f"@{spec.k}" if spec.k is not None else ""
                    name = spec.metric.removesuffix("_at_k").upper()
                    checks["metric"] = ("ready", f"The proposed scoring rule is {name}{cutoff}.")
            if (self.runtime_catalog == "needs_review"
                    or self.automatic_setup_blocker == "runtime_catalog_needs_review"):
                checks["runtime"] = ("blocked", "The runtime catalog needs review.")
            elif (self.runtime_catalog == "missing"
                    or self.automatic_setup_blocker == "approved_runtime_required"):
                checks["runtime"] = ("blocked", "The project needs an approved Python runtime.")
            elif self.runtime_catalog == "available":
                checks["runtime"] = ("waiting", "An approved Python runtime exists. Exact compatibility is pending.")
            if self.baseline_catalog == "missing" or self.automatic_setup_blocker == "approved_baseline_required":
                checks["baseline"] = ("blocked", "The project needs an approved baseline for this evaluation.")
            elif self.baseline_catalog == "unavailable":
                checks["baseline"] = ("waiting", "The baseline catalog is unavailable.")
            elif self.baseline_catalog == "available":
                checks["baseline"] = ("waiting", "An approved baseline exists. An exact match is pending.")
        return [{"key": key, "state": state, "detail": detail} for key, (state, detail) in checks.items()]


class NumericDevelopmentFeatureReceipt(PythonFeatureObjectPins):
    schema_sha256: Digest
    media_type: Literal["application/json", "application/x-ndjson", "text/csv", "text/tab-separated-values"]


_FEATURE_READ = "ar.numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text)"
_FEATURE_HAS = "ar.has_numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text)"


def _receipt_exists(cursor, scope, selected):
    cursor.execute("SELECT to_regprocedure(%s) IS NOT NULL", (_FEATURE_HAS,))
    if cursor.fetchone() != (True,):
        return "unavailable"
    cursor.execute("SELECT ar.has_numeric_development_feature_receipt(%s,%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, UUID(selected["dataset_id"]), UUID(selected["version_id"]),
                    selected["manifest_sha256"]))
    return "ready" if cursor.fetchone() == (True,) else "missing"


def read_numeric_development_feature(cursor, scope, profile):
    """Exact evaluator-only feature receipt. An absent legacy row is not a source."""
    cursor.execute("SELECT to_regprocedure(%s) IS NOT NULL", (_FEATURE_READ,))
    if cursor.fetchone() != (True,):
        return None
    cursor.execute("SELECT ar.numeric_development_feature_receipt(%s,%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, profile.dataset_id, profile.dataset_version_id,
                    profile.dataset_manifest_sha256))
    row = cursor.fetchone()
    if not row or row == (None,):
        return None
    receipt = NumericDevelopmentFeatureReceipt.model_validate(row[0])
    if (receipt.key != f"research-features/{scope.workspace_id}/{scope.project_id}/"
                       f"{profile.dataset_id}/{profile.dataset_version_id}/{receipt.sha256}"
            or not receipt.version_id.isprintable() or receipt.version_id.casefold() == "null"):
        raise PermissionError("The imported feature receipt does not match the exact numeric dataset")
    return receipt


def baseline_prediction_schema(spec):
    from ..evaluation.object_research_metrics import OBJECT_SCALAR_PREDICTION_SCHEMA_SHA256

    return (OBJECT_SCALAR_PREDICTION_SCHEMA_SHA256 if spec.k is None
            else OBJECT_RANKING_PREDICTION_SCHEMA_SHA256)


def _read_generated_reference_pin(cursor, scope, plan_id, plan_sha):
    cursor.execute("SELECT to_regprocedure('ar.python_generated_reference_pin(uuid,uuid,uuid,text)') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return None
    cursor.execute("SELECT ar.python_generated_reference_pin(%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, plan_id, plan_sha))
    row = cursor.fetchone()
    return row[0] if row else None


def _check_generated_reference(raw, proposal, receipt, *, manifest_sha, workspace_sha, output_schema=None):
    """Rebuild the exact registered template. A pin is not execution consent."""
    from ..evaluation.reference_manifests import reference_manifest_from_pins
    from ..kernel.research_contracts import PlannedGeneratedReference

    recipe = PlannedGeneratedReference.model_validate(raw)
    spec = ResearchMetricSpec(proposal.metric, proposal.k)
    if (receipt is None or (recipe.metric, recipe.k) != (spec.metric, spec.k)
            or (recipe.feature_sha256, recipe.schema_sha256) != (receipt.sha256, receipt.schema_sha256)
            or (output_schema is not None and output_schema != baseline_prediction_schema(spec))):
        raise PermissionError("The generated baseline does not match its exact feature or metric pins")
    built = reference_manifest_from_pins(method=recipe.method, feature_sha256=recipe.feature_sha256,
                                         training_sha256=recipe.training_sha256, metric=spec, period=recipe.period)
    if ((built.manifest_sha256, built.workspace_version_sha256)
            != (recipe.manifest_sha256, recipe.workspace_version_sha256)
            or (manifest_sha, workspace_sha) != (recipe.manifest_sha256, recipe.workspace_version_sha256)):
        raise PermissionError("The generated baseline does not match its canonical template")


def _check_numeric_development_feature(cursor, scope, request, environment, *, plan_id=None, plan_sha=None):
    receipt = read_numeric_development_feature(cursor, scope, request.profile)
    ds = environment.datasets[0]
    if receipt is not None and (
        receipt.model_dump(exclude={"schema_sha256", "media_type"}) != request.feature_object.model_dump()
        or (receipt.schema_sha256, receipt.media_type) != (ds.schema_sha256, ds.media_type)
    ):
        raise PermissionError("The evaluation package does not match its imported feature receipt")
    generated = _read_generated_reference_pin(cursor, scope, plan_id, plan_sha) if plan_id is not None else None
    if generated is not None:
        _check_generated_reference(
            generated, request.proposal, receipt,
            manifest_sha=request.profile.workspace_manifest_sha256,
            workspace_sha=request.baseline_manifest.get("version_sha256"),
            output_schema=request.profile.output_schema_sha256,
        )
    return generated is not None


class PythonObjectiveEvaluationRequirements(Contract):
    """A bounded plan-side proposal, never a grant of execution or scoring authority."""
    score_design: Literal["inferred", "needs_review"]
    metric: Metric | None = None
    cutoff: int | None = None
    direction: Direction | None = None
    requires_exact_approved_baseline: Literal[True] = True
    requires_exact_approved_runtime: Literal[True] = True


def objective_evaluation_requirements(objective, *, verified_scalar=False):
    return _metric_requirements(infer_development_metric(objective, verified_scalar=verified_scalar))


def _metric_requirements(metric):
    if metric is None:
        return PythonObjectiveEvaluationRequirements(score_design="needs_review")
    return PythonObjectiveEvaluationRequirements(score_design="inferred", metric=metric.metric,
                                                 cutoff=metric.k, direction=metric.direction)


def _runtime_catalog_status(cursor, scope):
    """Check scoped catalog presence without selecting or approving an image."""
    try:
        return "available" if RuntimeCatalog.python_images(cursor, scope) else "missing"
    except (PermissionError, ValueError):
        return "needs_review"


def _automatic_setup_blocker(dataset, feature, requirements, runtime_catalog, baseline_catalog):
    """Keep the primary blocker for clients that display one next action."""
    if dataset == "not_selected":
        return "select_development_dataset"
    if dataset != "ready":
        return "development_dataset_not_ready"
    if feature == "unavailable":
        return "feature_receipt_unavailable"
    if feature != "ready":
        return "feature_receipt_missing"
    if requirements.score_design != "inferred":
        return "confirm_independent_scoring_rule"
    if runtime_catalog == "needs_review":
        return "runtime_catalog_needs_review"
    if runtime_catalog == "missing":
        return "approved_runtime_required"
    if baseline_catalog == "missing":
        return "approved_baseline_required"
    # Registry presence is not an exact domain/metric/baseline match. Only
    # the evaluator's immutable package reuse/approval can settle this.
    return "exact_profile_compatibility_unverified"


def _pinned_development_split(cursor, scope, selected):
    """Resolve public registry metadata only; verifier-only case pointers stay in the vault."""
    if type(selected) is not dict:
        return None
    try:
        dataset_id, version_id = UUID(selected["dataset_id"]), UUID(selected["version_id"])
        digest = selected["manifest_sha256"]
        if not dataset_id.int or not version_id.int or not re.fullmatch(r"[0-9a-f]{64}", digest):
            return None
    except (AttributeError, TypeError, KeyError, ValueError):
        return None
    cursor.execute("""
        SELECT s.id,s.split_sha256
        FROM ar.dataset_versions v
        JOIN ar.benchmark_splits s
          ON (s.workspace_id,s.project_id,s.dataset_version_id)=(v.workspace_id,v.project_id,v.id)
        WHERE (v.workspace_id,v.project_id,v.dataset_id,v.id,v.manifest_sha256)=(%s,%s,%s,%s,%s)
          AND v.status='frozen' AND v.input_kind='numeric_development' AND v.corpus_version_id IS NULL
          AND s.split='development' AND s.query_count > 0
        LIMIT 2
    """, (scope.workspace_id, scope.project_id, dataset_id, version_id, digest))
    rows = cursor.fetchall()
    return rows[0] if len(rows) == 1 else None


@dataclass(frozen=True, slots=True)
class BaselinePublicationPayload:
    kind: Literal["execution_manifest", "execution_environment"]
    sha256: str
    body: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class PreparedPythonBaseline:
    """Verified inputs for reserve/finalize, not a profile or approval."""
    scope: Scope
    plan_id: UUID
    plan_sha256: str
    dataset_manifest_sha256: str
    development_split_id: UUID
    development_split_sha256: str
    proposal: PythonEvaluationProposal
    runtime_sha256: str
    workspace_version_sha256: str
    feature_object: PythonFeatureObjectPins = field(repr=False)
    environment: ResearchEnvironment = field(repr=False)
    artifacts: tuple[BaselinePublicationPayload, BaselinePublicationPayload] = field(repr=False)


def _canonical_python_baseline(manifest, expected_version):
    workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=expected_version)
    canonical = workspace.manifest(manifest["parent_sha256"])
    if (manifest != canonical
            or any(file.kind != "test" and (file.kind != "source" or not file.path.endswith(".py"))
                   for file in workspace.files)):
        raise ValueError("The baseline manifest must contain only canonical Python source and inert tests")
    body = json.dumps(canonical, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if not 2 <= len(body) <= 48_000:
        raise ValueError("The baseline manifest exceeds the publication bound")
    return body


def prepare_python_baseline(
    transport, *, plan_id, plan_sha256, selected_dataset, baseline_manifest, baseline_version_sha256,
    baseline_manifest_sha256, runtime_sha256, proposal, resources,
):
    """Assemble one exact owner-selected comparator in the independent review lane.

    Consume pins only from a trusted durable owner handoff; a pending plan shows
    readiness for review, not authority to choose these pins. Reserve/finalize
    must independently match them again against that same unsuperseded request.
    This reads public feature metadata but never reads case objects, writes to
    MinIO, registers profiles, approves evaluation, or dispatches execution.
    """
    from ..api.object_storage import ObjectRef
    from ..experiments.research_objects import verify_dataset_object

    scope = transport.scope
    if (type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
            or type(plan_id) is not UUID or not plan_id.int
            or any(type(pin) is not str or re.fullmatch(r"[0-9a-f]{64}", pin) is None
                   for pin in (plan_sha256, baseline_version_sha256, baseline_manifest_sha256, runtime_sha256))
            or type(proposal) is not PythonEvaluationProposal or type(resources) is not ResearchResourceBudget
            or resources.max_artifacts > 1 or type(baseline_manifest) is not dict):
        raise ValueError("Expected one immutable owner-selected development baseline and bounded resources")

    body = _canonical_python_baseline(baseline_manifest, baseline_version_sha256)
    if sha256(body).hexdigest() != baseline_manifest_sha256:
        raise ValueError("The selected baseline bytes do not match the approved artifact pin or publication bound")

    with transport._transaction(evaluating=True) as cursor:
        cursor.execute("""
            SELECT 1 FROM ar.pending_python_plan_reviews(%s,%s,20)
            WHERE plan_id=%s AND plan_sha256=%s
        """, (scope.workspace_id, scope.project_id, plan_id, plan_sha256))
        if cursor.fetchone() != (1,):
            return None  # missing, superseded, decided, or outside the bounded review window
        split = _pinned_development_split(cursor, scope, selected_dataset)
        if split is None:
            return None
        dataset = SimpleNamespace(
            dataset_id=UUID(selected_dataset["dataset_id"]), dataset_version_id=UUID(selected_dataset["version_id"]),
            dataset_manifest_sha256=selected_dataset["manifest_sha256"],
        )
        receipt = read_numeric_development_feature(cursor, scope, dataset)
        if receipt is None:
            return None  # No invented/backfilled feature pin for a legacy import.
        generated = _read_generated_reference_pin(cursor, scope, plan_id, plan_sha256)
        if generated is not None:
            _check_generated_reference(generated, proposal, receipt, manifest_sha=baseline_manifest_sha256,
                                       workspace_sha=baseline_version_sha256)
        runtime = RuntimeCatalog.approved(cursor, scope, transport.expected_image_ref).get(runtime_sha256)
        if (runtime is None or runtime.digest != runtime_sha256 or runtime.image_ref != transport.expected_image_ref
                or not RuntimeCatalog._python_eligible(runtime)):
            return None
        features = ObjectDatasetHandle(
            scope.workspace_id, scope.project_id, dataset.dataset_id, dataset.dataset_version_id, receipt.sha256,
            receipt.schema_sha256, receipt.size_bytes, receipt.media_type, "development_features",
        )
        env = ResearchEnvironment(
            scope.workspace_id, scope.project_id, runtime.image_ref, resources, runtime.dependency_roots,
            tuple(WheelPin(dep.name, dep.version, dep.filename, dep.sha256, dep.requires)
                  for dep in runtime.dependencies), (features,),
        )
        ref = PythonFeatureObjectPins.model_validate(receipt.model_dump(exclude={"schema_sha256", "media_type"}))
        verify_dataset_object(env, features, ObjectRef(**ref.model_dump()))
        if RuntimeCatalog.match_environment(cursor, scope, env, request=proposal.runtime_request) is not True:
            return None

    # The profile registry expects object bytes whose checksum equals the logical
    # environment digest. The self-pin belongs in provenance, not the object.
    env_body = json.dumps({key: value for key, value in env.provenance().items() if key != "environment_sha256"},
                          sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if not 2 <= len(env_body) <= 48_000 or sha256(env_body).hexdigest() != env.environment_sha256:
        raise ValueError("The prepared environment does not match its canonical publication pin")
    return PreparedPythonBaseline(
        scope, plan_id, plan_sha256, dataset.dataset_manifest_sha256, *split, proposal, runtime_sha256,
        baseline_version_sha256, ref, env,
        (BaselinePublicationPayload("execution_manifest", baseline_manifest_sha256, body),
         BaselinePublicationPayload("execution_environment", env.environment_sha256, env_body)),
    )


def public_approved_selector(cursor, scope, plan_id):
    cursor.execute("SELECT to_regprocedure('ar.approved_python_package_selector(uuid,uuid,uuid)') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return None
    cursor.execute("SELECT ar.approved_python_package_selector(%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, plan_id))
    row = cursor.fetchone()
    if not row or type(row[0]) is not dict:
        return None
    parsed = PythonEvaluationProposal.model_validate({**row[0], "workload": "Approved development workload"})
    return parsed.model_dump(mode="json", exclude={"workload"})


def _packet(scope, request):
    from ..api.object_storage import ObjectRef
    from ..experiments.research_objects import verify_dataset_object
    from .object_result_transport import _lane_profile

    if type(request.proposal) is not PythonEvaluationProposal:
        raise PermissionError("A supported frozen evaluation metric is required before profile registration")
    env = ResearchEnvironment.verify_provenance(
        request.environment, expected_sha256=request.profile.environment_sha256,
        workspace_id=scope.workspace_id, project_id=scope.project_id, expected_profile=RESOURCE_PROFILE,
    )
    profile = request.profile.model_dump(mode="json")
    manifest = request.baseline_manifest
    ExperimentalWorkspace.verify_manifest(manifest, expected_version=manifest.get("version_sha256"))
    if (profile["execution_adapter"] != "research-python-v2"
            or profile["evaluator_adapter"] != "numeric-metrics"
            or not request.profile.development_split_id.int
            or len(env.datasets) != 1 or env.datasets[0].purpose != "development_features"
            or env.resources.max_artifacts > 1
            or (env.datasets[0].dataset_id, env.datasets[0].version_id)
               != (request.profile.dataset_id, request.profile.dataset_version_id)):
        raise PermissionError("Only exact scoped development profiles are eligible")
    verify_dataset_object(env, env.datasets[0], ObjectRef(**request.feature_object.model_dump()))
    ref = request.feature_object.version_id
    if type(ref) is not str or not 0 < len(ref) <= 1024 or not ref.isprintable() or ref.casefold() == "null":
        raise PermissionError("Missing immutable development feature object")
    _lane_profile(profile, manifest, env, profile["runtime_version"])
    payload = {"proposal": request.proposal.model_dump(mode="json"), "profile": profile,
               "environment": request.environment, "baseline_manifest": manifest,
               "feature_object": request.feature_object.model_dump(mode="json")}
    if request.approved_baseline_contract_sha256 is not None:
        payload["approved_baseline_contract_sha256"] = request.approved_baseline_contract_sha256
    if len(json.dumps(payload, sort_keys=True, ensure_ascii=True).encode()) > 110_000:
        raise ValueError("Python package exceeds its storage bound")
    return env, payload


class PythonEvaluationPackages:
    def __init__(self, project_access):
        self._project = project_access

    @staticmethod
    def _available(cursor):
        cursor.execute("SELECT to_regprocedure('ar.pending_python_evaluation_packages(uuid,uuid,integer)') IS NOT NULL")
        return cursor.fetchone() == (True,)

    @staticmethod
    def _read(cursor, identity):
        cursor.execute("""
            SELECT q.plan_sha256,q.package_sha256,q.profile,q.profile_revision,coalesce(r.status,'pending')
            FROM ar.python_evaluation_packages q
            LEFT JOIN LATERAL ar.python_plan_review_view(q.workspace_id,q.project_id,q.plan_id,q.plan_sha256) r ON true
            WHERE (q.workspace_id,q.project_id,q.plan_id)=(%s,%s,%s)
        """, identity)
        row = cursor.fetchone()
        return (PythonEvaluationPackageView(plan_sha256=row[0], package_sha256=row[1],
                                            profile=row[2], profile_revision=row[3], status=row[4])
                if row else None)

    def read(self, scope, who, plan_id):
        with self._project(scope, who) as (cursor, _):
            return self._read(cursor, (scope.workspace_id, scope.project_id, plan_id)) if self._available(cursor) else None

    def discover(self, scope, who, plan_id):
        identity = (scope.workspace_id, scope.project_id, plan_id)
        with self._project(scope, who) as (cursor, _):
            if not self._available(cursor):
                return PythonEvaluationPackageDiscovery(status="unavailable")
            view = self._read(cursor, identity)
            cursor.execute("""SELECT plan->>'objective',plan->'development_dataset',
                                     plan#>'{objective_understanding,clarification_answers}'
                              FROM ar.research_intakes WHERE (workspace_id,project_id,id)=(%s,%s,%s)""",
                           identity)
            plan = cursor.fetchone()
            if plan is None:
                raise Problem(404,"RESOURCE_NOT_FOUND","Not Found","Research plan not found.")
            selected = plan[1]
            dataset_state = ("not_selected" if selected is None else
                             "ready" if _pinned_development_split(cursor, scope, selected) else "not_ready")
            feature_state = _receipt_exists(cursor, scope, selected) if dataset_state == "ready" else "not_applicable"
            if view is not None:
                return PythonEvaluationPackageDiscovery(status="package_requested", package=view,
                                                        development_dataset=dataset_state,
                                                        feature_receipt=feature_state)
            cursor.execute("SELECT to_regprocedure('ar.python_project_has_review_profile(uuid,uuid)') IS NOT NULL")
            baseline_catalog = "unavailable"
            if cursor.fetchone() == (True,):
                cursor.execute("SELECT ar.python_project_has_review_profile(%s,%s)", identity[:2])
                baseline_catalog = "available" if cursor.fetchone() == (True,) else "missing"
            runtime_catalog = _runtime_catalog_status(cursor, scope)
            metric, verified_scalar = infer_plan_development_metric(
                cursor, scope, plan[0], selected if feature_state == "ready" else None,
                clarification_answers=plan[2] if len(plan) > 2 else None)
            requirements = _metric_requirements(metric)
            return PythonEvaluationPackageDiscovery(
                status="existing_profile_needs_package" if baseline_catalog == "available" else "missing_assets",
                suggested_metric=requirements.metric,
                suggested_k=requirements.cutoff,
                suggested_metric_reason="verified_scalar_typical_error" if verified_scalar else None,
                development_dataset=dataset_state,
                requirements=requirements,
                feature_receipt=feature_state,
                runtime_catalog=runtime_catalog,
                baseline_catalog=baseline_catalog,
                automatic_setup_blocker=_automatic_setup_blocker(
                    dataset_state, feature_state, requirements, runtime_catalog, baseline_catalog),
            )

    def propose(self, scope, who, plan_id, request):
        from psycopg.errors import CheckViolation, ForeignKeyViolation, UniqueViolation
        from .research_intake import require_current_plan
        identity = (scope.workspace_id, scope.project_id, plan_id)
        try:
            with self._project(scope, who, write=True) as (cursor, actor):
                if not self._available(cursor):
                    raise Problem(409, "PYTHON_PACKAGE_UNAVAILABLE", "Conflict", "Evaluation package review is not enabled.")
                require_current_plan(cursor, identity)
                cursor.execute("""
                    SELECT i.plan_sha256,(i.plan->>'revision')::bigint,i.plan->>'objective',i.plan->'development_dataset',
                           i.plan->'python_reference_baseline',i.plan->'python_execution_resources',i.plan->'python_scalar_reference',
                           i.plan#>'{objective_understanding,clarification_answers}',i.plan->'constraints',
                           i.plan->'python_generated_reference'
                    FROM ar.research_intakes i JOIN ar.python_plan_review_requests q
                      ON (i.workspace_id,i.project_id,i.id,i.plan_sha256)=(q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)
                    JOIN ar.memberships m ON m.workspace_id=i.workspace_id AND m.user_id=%s AND m.role='owner'
                    WHERE (i.workspace_id,i.project_id,i.id)=(%s,%s,%s)
                      AND q.requested_by=%s AND i.plan->'python_evaluation_draft'='true'::jsonb
                      AND NOT EXISTS (SELECT FROM ar.research_runs r
                                      WHERE (r.workspace_id,r.project_id,r.plan_id)=(i.workspace_id,i.project_id,i.id))
                """, (actor, *identity, actor))
                saved_plan = cursor.fetchone()
                if not saved_plan or saved_plan[:2] != (request.plan_sha256, request.revision):
                    raise Problem(409, "PYTHON_PACKAGE_PLAN_INELIGIBLE", "Conflict",
                                  "Request independent review as the owner of the current unstarted plan first.")
                selected = saved_plan[3] if len(saved_plan) > 3 else None
                if selected is not None and (selected["dataset_id"], selected["version_id"],
                                             selected["manifest_sha256"]) != (
                        str(request.profile.dataset_id), str(request.profile.dataset_version_id),
                        request.profile.dataset_manifest_sha256):
                    raise Problem(409, "PYTHON_PACKAGE_DATASET_CHANGED", "Conflict",
                                  "The evaluator package must use the dataset version pinned by the research plan.")
                if selected is not None and _pinned_development_split(cursor, scope, selected) != (
                        request.profile.development_split_id, request.profile.development_split_sha256):
                    raise Problem(409, "PYTHON_PACKAGE_DEVELOPMENT_SPLIT_UNAVAILABLE", "Conflict",
                                  "The plan's exact frozen numeric development split is not available for this package.")
                if type(request.proposal) is PythonEvaluationMetricIntent:
                    metric, _ = infer_plan_development_metric(
                        cursor, scope, saved_plan[2], selected,
                        clarification_answers=saved_plan[7] if len(saved_plan) > 7 else None)
                    if metric is None:
                        raise Problem(409, "PYTHON_PACKAGE_METRIC_AMBIGUOUS", "Conflict",
                                      "Choose an independent scoring rule; the saved objective does not uniquely support one.")
                    proposal = PythonEvaluationProposal.model_validate({
                        **request.proposal.model_dump(), "metric": metric.metric, "k": metric.k,
                    })
                    request = request.model_copy(update={"proposal": proposal})
                environment, draft = _packet(scope, request)
                source = saved_plan[4] if len(saved_plan) > 4 else None
                resources = saved_plan[5] if len(saved_plan) > 5 else None
                if resources is not None and environment.provenance()["resources"] != resources:
                    raise Problem(409, "PYTHON_PACKAGE_COMPUTE_CHANGED", "Conflict",
                                  "Use the exact guest limits shown on the signed research plan.")
                if source is not None:
                    from .research_intake import _pin_python_reference_baseline

                    pinned = _pin_python_reference_baseline(cursor, scope, UUID(source["artifact_id"]))
                    if (pinned.model_dump(mode="json") != source
                            or request.profile.workspace_manifest_sha256 != pinned.artifact_sha256):
                        raise Problem(409, "PYTHON_PACKAGE_REFERENCE_CHANGED", "Conflict",
                                      "Use the exact reference workspace pinned by the research plan.")
                recipe = saved_plan[6] if len(saved_plan) > 6 else None
                generated = saved_plan[9] if len(saved_plan) > 9 else None
                if generated is not None:
                    if source is not None or recipe is not None:
                        raise PermissionError("The plan selected conflicting reference sources")
                    _check_generated_reference(
                        generated, request.proposal,
                        SimpleNamespace(sha256=request.feature_object.sha256,
                                        schema_sha256=environment.datasets[0].schema_sha256),
                        manifest_sha=request.profile.workspace_manifest_sha256,
                        workspace_sha=request.baseline_manifest.get("version_sha256"),
                        output_schema=request.profile.output_schema_sha256,
                    )
                if recipe is not None:
                    from ..evaluation.baseline_intent import requires_selected_reference
                    if requires_selected_reference(saved_plan[2], saved_plan[7] if len(saved_plan) > 7 else None,
                                                   saved_plan[8] if len(saved_plan) > 8 else None):
                        raise Problem(409, "REFERENCE_BASELINE_REQUIRED", "Select the requested comparator",
                                      "The default constant predictor cannot verify the requested comparison.")
                    from .research_intake import _trusted_scalar_reference

                    trusted_recipe = _trusted_scalar_reference(cursor, scope, selected, request.proposal.metric)
                    if (trusted_recipe is None or trusted_recipe.model_dump(mode="json") != recipe
                            or (trusted_recipe.manifest_sha256, trusted_recipe.feature_sha256) != (
                                request.profile.workspace_manifest_sha256, request.feature_object.sha256)):
                        raise Problem(409, "PYTHON_PACKAGE_RECIPE_CHANGED", "Conflict",
                                      "Use the exact verified training reference shown on the research plan.")
                digest = fingerprint(draft)
                existing = self._read(cursor, identity)
                if existing is not None:
                    if existing.package_sha256 == digest:
                        return existing
                    raise Problem(409, "PYTHON_PACKAGE_CHANGED", "Conflict", "An exact package is already awaiting review.")
                if not RuntimeCatalog.match_environment(cursor, scope, environment, request=request.proposal.runtime_request):
                    raise Problem(409, "PYTHON_PACKAGE_RUNTIME_MISSING", "Conflict", "No eligible approved runtime matches the package.")
                if request.approved_baseline_contract_sha256 is not None:
                    profile = _resolve_designated_baseline(cursor, scope, request)
                    if profile is None:
                        raise Problem(409, "PYTHON_PACKAGE_APPROVED_BASELINE_UNAVAILABLE", "Conflict",
                                      "The exact selected baseline approval no longer matches these scoped inputs.")
                else:
                    profile = ExecutionProfiles.register(cursor, scope, request.profile)
                cursor.execute("SELECT set_config('app.user_id', %s, true)", (str(actor),))
                cursor.execute("""
                    INSERT INTO ar.python_evaluation_packages
                      (workspace_id,project_id,plan_id,plan_sha256,package_sha256,profile,profile_revision,contract_sha256,draft,requested_by)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                    ON CONFLICT (workspace_id,project_id,plan_id) DO NOTHING
                """, (*identity, request.plan_sha256, digest, profile["profile"], profile["revision"],
                      profile["contract_sha256"], json.dumps(draft, allow_nan=False), actor))
                saved = self._read(cursor, identity)
                if saved is None or saved.package_sha256 != digest:
                    raise Problem(409, "PYTHON_PACKAGE_CHANGED", "Conflict", "Another exact package was saved first.")
                return saved
        except (TypeError, ValueError, KeyError, PermissionError, CheckViolation, ForeignKeyViolation, UniqueViolation):
            raise Problem(409, "PYTHON_PACKAGE_INPUTS_INVALID", "Conflict",
                          "The development data, baseline, environment or output contract is missing or does not match the approved pins.") from None


class _PackageNotSettled(Exception):
    pass


def _read_pending(transport, limit):
    if type(limit) is not int or not 1 <= limit <= 8:
        raise ValueError("Expected bounded package review count")
    with transport._transaction(evaluating=True) as cursor:
        if not PythonEvaluationPackages._available(cursor):
            return ()
        cursor.execute("SELECT * FROM ar.pending_python_evaluation_packages(%s,%s,%s)",
                       (transport.scope.workspace_id, transport.scope.project_id, limit))
        pending = cursor.fetchall()
        result = []
        for *package, split_id in pending:
            # Access development descriptors as ar_evaluator, not by extending
            # the migration/definer role into the protected vault.
            cursor.execute('''
                SELECT jsonb_build_object('bucket',o.bucket,'key',o.object_key,'version_id',o.object_version,
                                          'sha256',o.sha256,'size_bytes',o.size_bytes),s.query_count
                FROM ar.benchmark_splits s
                JOIN vault.split_objects o
                  ON (o.workspace_id,o.project_id,o.split_id)=(s.workspace_id,s.project_id,s.id)
                WHERE (s.workspace_id,s.project_id,s.id)=(%s,%s,%s)
                  AND s.split='development' AND o.kind='qrels' AND o.bucket='ar-benchmarks'
            ''', (transport.scope.workspace_id, transport.scope.project_id, split_id))
            cases = cursor.fetchall()
            if len(cases) == 1:
                result.append((*package, *cases[0]))
        return tuple(result)


def _case_descriptor(scope, raw_cases, env, split, rows_expected):
    from ..api.object_storage import ObjectRef

    case = ObjectRef(**raw_cases)
    expected_key = f"research-development-cases/{scope.workspace_id}/{scope.project_id}/{split}/{case.sha256}"
    if (case.bucket != "ar-benchmarks" or case.key != expected_key
            or not re.fullmatch(r"[0-9a-f]{64}", case.sha256)
            or type(case.version_id) is not str or not 0 < len(case.version_id) <= 1024
            or not case.version_id.isprintable() or case.version_id.casefold() == "null"
            or type(case.size_bytes) is not int or not 1 <= case.size_bytes <= env.resources.max_evaluation_bytes
            or type(rows_expected) is not int or not 1 <= rows_expected <= env.resources.max_evaluation_samples):
        raise PermissionError("Missing exact versioned development cases")
    return case


def _restore_request(draft, plan_sha):
    return PythonEvaluationPackageRequest.model_validate_json(json.dumps({
        **draft, "plan_sha256": plan_sha, "revision": 1,
    }, allow_nan=False))


def reviewable_package_storage_ready(transport):
    """Allow least-privilege storage bootstrap for exact intact inputs, not execution."""
    for plan_id, plan_sha, package_sha, slug, rev, contract, draft, raw_cases, rows_expected in _read_pending(transport, 4):
        try:
            request = _restore_request(draft, plan_sha)
            env, payload = _packet(transport.scope, request)
            if fingerprint(payload) != package_sha or (request.profile.profile, request.profile.revision) != (slug, rev):
                continue
            _case_descriptor(transport.scope, raw_cases, env, request.profile.development_split_id, rows_expected)
            with transport._transaction(evaluating=True) as cursor:
                _check_numeric_development_feature(cursor, transport.scope, request, env,
                                                   plan_id=plan_id, plan_sha=plan_sha)
                if (request.approved_baseline_contract_sha256 is not None
                        and (request.approved_baseline_contract_sha256 != contract
                             or _resolve_designated_baseline(cursor, transport.scope, request) is None)):
                    continue
                profile = ExecutionProfiles.read_registered(cursor, transport.scope, slug, rev)
                if (profile and profile.get("contract_sha256") == contract
                        and all(profile.get(key) == value for key, value in request.profile.model_dump(mode="json").items())
                        and RuntimeCatalog.match_environment(cursor, transport.scope, env,
                                                             request=request.proposal.runtime_request) is True):
                    return True
        except (AttributeError, KeyError, TypeError, ValueError, PermissionError):
            continue
    return False


def work_python_evaluation_package(transport, *, case_store, limit=4):
    """Read case bytes only as evaluator. Commit profile and route approvals together."""
    from ..api.object_storage import ObjectStorageError
    from ..evaluation.object_research_metrics import object_development_cohort_sha256
    from .python_plan_review import decide_review

    if case_store is None:
        return False
    for plan_id, plan_sha, package_sha, slug, rev, contract, draft, raw_cases, rows_expected in _read_pending(transport, limit):
        try:
            request = _restore_request(draft, plan_sha)
            env, payload = _packet(transport.scope, request)
            if (fingerprint(payload) != package_sha or (request.profile.profile, request.profile.revision) != (slug, rev)
                    or transport.expected_image_ref != env.image_ref):
                continue
            split = request.profile.development_split_id
            case = _case_descriptor(transport.scope, raw_cases, env, split, rows_expected)
            with BytesIO() as spool:
                case_store.copy_verified(case, spool, max_bytes=env.resources.max_evaluation_bytes)
                # Storage/read failures stay retryable. Only unscorable bytes
                # already verified against the immutable development pin can
                # produce a terminal, sanitized evaluator decision.
                try:
                    cases = _strict_json(spool.getvalue().decode("utf-8"))
                    if type(cases) is not list or len(cases) != rows_expected:
                        raise ValueError("Case count does not match the registered split")
                    metric = ResearchMetricSpec(request.proposal.metric, request.proposal.k)
                    cohort = object_development_cohort_sha256(
                        environment=env, spec=metric, development_split_id=split, cases=cases)
                    if (metric.k is not None
                            and request.profile.output_schema_sha256 == OBJECT_RANKING_PREDICTION_SCHEMA_SHA256
                            and any(len(row["candidate_ids"]) < metric.k for row in cases)):
                        raise ValueError("The approved ranking cutoff exceeds a development candidate universe")
                except (ValueError, RecursionError):
                    if decide_review(transport, plan_id, plan_sha, decline_reason="policy_mismatch"):
                        return True
                    continue
            with transport._transaction(evaluating=True) as cursor:
                _check_numeric_development_feature(cursor, transport.scope, request, env,
                                                   plan_id=plan_id, plan_sha=plan_sha)
                if not RuntimeCatalog.match_environment(cursor, transport.scope, env, request=request.proposal.runtime_request):
                    continue
                registration = ExecutionProfiles.read_registered(cursor, transport.scope, slug, rev)
                expected = request.profile.model_dump(mode="json")
                if (not registration or registration.get("contract_sha256") != contract
                        or any(registration.get(key) != value for key, value in expected.items())):
                    continue
                if request.approved_baseline_contract_sha256 is not None:
                    if (contract != request.approved_baseline_contract_sha256
                            or _resolve_designated_baseline(cursor, transport.scope, request) is None):
                        continue
                else:
                    approval = ExecutionProfiles.resolve(cursor, transport.scope, slug, rev)
                    if approval is None and not ExecutionProfiles.approve(cursor, transport.scope, slug, rev, contract):
                        continue
                cursor.execute("SELECT ar.finish_python_evaluation_package(%s,%s,%s,%s,%s,%s)",
                               (transport.scope.workspace_id, transport.scope.project_id, plan_id, plan_sha, package_sha, cohort))
                if cursor.fetchone() != (True,):
                    raise _PackageNotSettled()
            return True
        except (AttributeError, KeyError, TypeError, ValueError, PermissionError, ObjectStorageError, _PackageNotSettled):
            continue
    return False


def _matching_approved_baseline(cursor, scope, request, profile_sha):
    if type(profile_sha) is not str or not re.fullmatch(r"[a-f0-9]{64}", profile_sha):
        return None
    profile = ExecutionProfiles.resolve(cursor, scope, request.profile.profile, request.profile.revision)
    if (type(profile) is not dict or profile.get("contract_sha256") != profile_sha
            or any(profile.get(key) != value for key, value in request.profile.model_dump(mode="json").items())):
        return None
    return profile


def _resolve_designated_baseline(cursor, scope, request):
    """Only exact owner-designated, already approved pins may use direct reuse."""
    return _matching_approved_baseline(cursor, scope, request, request.approved_baseline_contract_sha256)


def _approved_package_pins_live(cursor, scope, request, env, profile_sha):
    """Require the frozen runtime request and the whole approved baseline profile."""
    designated = request.approved_baseline_contract_sha256
    return (not (designated is not None and designated != profile_sha)
            and RuntimeCatalog.match_environment(cursor, scope, env, request=request.proposal.runtime_request) is True
            and _matching_approved_baseline(cursor, scope, request, profile_sha) is not None)


class ApprovedPackageResolution(NamedTuple):
    status: Literal["missing", "invalid", "ready"]
    policy: "ReusablePythonPolicy | None" = None


def resolve_approved_package_policy(cursor, scope, plan_id, plan_sha):
    """Distinguish an absent package from a present, unusable pinned policy."""
    from ..api.object_storage import ObjectRef
    from ..development.reusable_python_policy import ReusablePythonPolicy, _selection
    signature = "ar.approved_python_evaluation_package(uuid,uuid,uuid,text)"
    cursor.execute("SELECT to_regprocedure(%s) IS NOT NULL", (signature,))
    if cursor.fetchone() != (True,):
        return ApprovedPackageResolution("missing")
    cursor.execute("SELECT * FROM ar.approved_python_evaluation_package(%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, plan_id, plan_sha))
    row = cursor.fetchone()
    if row is None:
        return ApprovedPackageResolution("missing")
    if len(row) != 7 or row[:2] != (plan_id, plan_sha):
        return ApprovedPackageResolution("invalid")
    try:
        _, _, slug, rev, digest, draft, cohort = row
        request = _restore_request(draft, plan_sha)
        env, _ = _packet(scope, request)
        if (slug, rev) != (request.profile.profile, request.profile.revision):
            return ApprovedPackageResolution("invalid")
        if (not re.fullmatch(r"[a-f0-9]{64}", cohort)
                or not _approved_package_pins_live(cursor, scope, request, env, digest)):
            return ApprovedPackageResolution("invalid")
        _check_numeric_development_feature(cursor, scope, request, env, plan_id=plan_id, plan_sha=plan_sha)
        manifest = json.dumps(request.baseline_manifest, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False).encode("utf-8")
        policy = ReusablePythonPolicy(scope, _selection(request.proposal), env,
                                      ObjectRef(**request.feature_object.model_dump()),
                                      (slug, rev, digest), cohort, manifest, True)
    except (AttributeError, KeyError, TypeError, ValueError, PermissionError):
        return ApprovedPackageResolution("invalid")
    return ApprovedPackageResolution("ready", policy)


def approved_package_policy(cursor, scope, plan_id, plan_sha):
    """Legacy policy lookup; admission must use the explicit resolution status."""
    return resolve_approved_package_policy(cursor, scope, plan_id, plan_sha).policy

def _approved_reusable_package(cursor, scope, plan_id, plan_digest, *, expected_image=None):
    """Look up one same-scope prior receipt; match frozen inputs and runtime again."""
    cursor.execute("SELECT to_regprocedure('ar.reusable_python_evaluation_package(uuid,uuid,uuid,text)') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return None
    cursor.execute("SELECT * FROM ar.reusable_python_evaluation_package(%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, plan_id, plan_digest))
    rows = cursor.fetchall()
    if len(rows) != 1:
        return None
    source_plan, package_sha, cohort, slug, rev, profile_sha, draft = rows[0]
    try:
        request = _restore_request(draft, plan_digest)
        environment, frozen = _packet(scope, request)
        if (source_plan == plan_id or fingerprint(frozen) != package_sha
                or not re.fullmatch(r"[0-9a-f]{64}", cohort)
                or (slug, rev) != (request.profile.profile, request.profile.revision)
                or (expected_image is not None and environment.image_ref != expected_image)
                or not _approved_package_pins_live(cursor, scope, request, environment, profile_sha)):
            return None
        _check_numeric_development_feature(cursor, scope, request, environment, plan_id=plan_id, plan_sha=plan_digest)
    except (AttributeError, KeyError, TypeError, ValueError, PermissionError):
        return None
    return source_plan, package_sha


def work_reusable_python_package(transport, *, storage_probe=False, limit=4):
    """Reuse an unchanged, independently approved package without running a model.

    Storage probes only confirm readiness for scoped readers. They never
    register a profile, approve a review, or trigger execution.
    """
    from psycopg.errors import SerializationFailure
    from .python_plan_review import pending_reviews

    if type(storage_probe) is not bool or type(limit) is not int or not 1 <= limit <= 8:
        raise ValueError("Expected bounded evaluator review discovery")
    expected_image = None if storage_probe else transport.expected_image_ref
    if not storage_probe and (not transport.has_pinned_runtime_policy or expected_image is None):
        return False
    for plan_id, plan_digest, _ in pending_reviews(transport, limit=limit):
        try:
            with transport._transaction(evaluating=True) as cursor:
                match = _approved_reusable_package(cursor, transport.scope, plan_id, plan_digest,
                                                   expected_image=expected_image)
                if match is None:
                    continue
                if storage_probe:
                    return True
                cursor.execute("SELECT ar.reuse_python_evaluation_package(%s,%s,%s,%s,%s,%s)",
                               (transport.scope.workspace_id, transport.scope.project_id, plan_id, plan_digest, *match))
                if cursor.fetchone() == (True,):
                    return True
        except SerializationFailure:
            # An owner change or concurrent review won; transaction was rolled back.
            continue
    return False
