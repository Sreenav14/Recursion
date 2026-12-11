"""Resolve pending Python runs against evaluator-owned, reusable resource policy."""

from dataclasses import dataclass, replace
import json
import re
from uuid import UUID, uuid5

from ..api.object_storage import ObjectRef
from ..evaluation.python_contract_proposal import ApprovedPythonEvaluation, PythonEvaluationProposal
from ..experiments.research_environment import RESOURCE_PROFILE, ResearchEnvironment
from ..experiments.research_objects import verify_dataset_object
from ..experiments.workspace import ExperimentalWorkspace
from ..experiments.workspace_ide import CandidateWorkspaceIDE, GuestCheckRequest
from ..kernel import Scope, fingerprint
from ..persistence.execution_profiles import ExecutionProfiles, ProfileRegistration
from ..persistence.runtime_catalog import RuntimeCatalog
from ..persistence.python_plan_review import allows_baseline
from ..persistence.python_review_status import note_status
from ..persistence.object_result_transport import ObjectResultTransport, _lane_profile
from .reviewed_python_binding import _profile


_SELECTION = ("dataset", "reference_baseline", "resource_profile", "metric", "k", "minimum_improvement")
_COMPATIBILITY = (
    "environment_id", "environment_sha256", "image_digest", "runtime_version", "execution_adapter",
    "dataset_id", "dataset_version_id", "dataset_manifest_sha256", "development_split_id",
    "development_split_sha256", "evaluator_adapter", "evaluator_version", "output_schema_sha256",
    "max_seconds", "max_memory_mib", "max_disk_mib", "max_cpus", "max_output_bytes",
)


def _selection(proposal):
    return tuple(getattr(proposal, field) for field in _SELECTION)


@dataclass(frozen=True, slots=True)
class ReusablePythonPolicy:
    scope: Scope
    selection: tuple
    environment: ResearchEnvironment
    feature: ObjectRef
    baseline_profile: tuple
    cohort_sha256: str
    baseline_manifest: bytes | None = None
    allow_exact_generated_profiles: bool = False


def _uuid(value):
    result = UUID(value)
    if not result.int or str(result) != value:
        raise ValueError("Expected a nonzero canonical UUID")
    return result


def reusable_policies(raw):
    """No plan IDs, candidate IDs, labels, or credentials belong in reusable policy."""
    if not raw:
        return ()
    if type(raw) is not str or len(raw.encode("utf-8")) > 262_144:
        raise ValueError("Invalid bounded evaluator policy")
    entries = json.loads(raw)
    keys = {"workspace_id", "project_id", "selection", "environment", "feature", "baseline_profile", "cohort_sha256"}
    if type(entries) is not list or not 1 <= len(entries) <= 32:
        raise ValueError("Expected a bounded set of reusable evaluator policies")
    policies = {}
    for entry in entries:
        if (type(entry) is not dict or not keys <= set(entry) <= keys | {"baseline_manifest", "allow_exact_generated_profiles"}
                or type(entry["selection"]) is not dict or set(entry["selection"]) != set(_SELECTION)
                or type(entry.get("allow_exact_generated_profiles", False)) is not bool):
            raise ValueError("Unexpected reusable evaluator policy fields")
        scope = Scope(workspace_id=_uuid(entry["workspace_id"]), project_id=_uuid(entry["project_id"]))
        request = PythonEvaluationProposal.model_validate({**entry["selection"], "workload": "Approved evaluator policy"})
        selection = _selection(request)
        environment = ResearchEnvironment.verify_provenance(
            entry["environment"], expected_sha256=entry["environment"]["environment_sha256"],
            workspace_id=scope.workspace_id, project_id=scope.project_id, expected_profile=RESOURCE_PROFILE,
        )
        identity = scope, selection, environment.image_ref
        if identity in policies:
            raise ValueError("Ambiguous reusable evaluator policy for the same exact image")
        feature = ObjectRef(**entry["feature"])
        if (len(environment.datasets) != 1 or environment.datasets[0].purpose != "development_features"
                or type(feature.version_id) is not str or not 1 <= len(feature.version_id) <= 1024
                or not feature.version_id.isprintable() or feature.version_id.casefold() == "null"):
            raise ValueError("Reusable Python policy requires one exact versioned development feature object")
        verify_dataset_object(environment, environment.datasets[0], feature)
        if not re.fullmatch(r"[0-9a-f]{64}", entry["cohort_sha256"]):
            raise ValueError("Expected an independent development cohort digest")
        manifest = entry.get("baseline_manifest")
        if manifest is not None:
            if type(manifest) is not dict:
                raise ValueError("An immutable Python baseline manifest must be an object")
            ExperimentalWorkspace.verify_manifest(manifest, expected_version=manifest.get("version_sha256"))
            manifest = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            if len(manifest) > 48000:
                raise ValueError("The independently owned Python baseline manifest is too large")
        policies[identity] = ReusablePythonPolicy(
            scope, selection, environment, feature, _profile(entry["baseline_profile"]),
            entry["cohort_sha256"], manifest, entry.get("allow_exact_generated_profiles", False),
        )
    return tuple(policies.values())


def resolve_python_execution_policy(cursor, scope, proposal, entries):
    """Select only among exact evaluator-owned policies and still-approved runtimes.

    The logical names supplied by a model can request selection but never
    create, approve, or change scope, data, metric, or a baseline. Choose
    independently of which worker image happens to poll first.
    """
    if type(scope) is not Scope or type(proposal) is not PythonEvaluationProposal:
        raise PermissionError("A scoped structured Python evaluation request is required")
    selection = _selection(proposal)
    candidates = [policy for policy in entries if policy.scope == scope and policy.selection == selection]
    if not candidates:
        return None, "object_review_policy_missing"
    eligible = [policy for policy in candidates if RuntimeCatalog.match_environment(
        cursor, scope, policy.environment, request=proposal.runtime_request,
    ) is True]
    if not eligible:
        return None, "object_review_runtime_unapproved"
    if len(eligible) != 1:
        return None, "object_review_pins_invalid"
    return eligible[0], None


def _approved_matches(cursor, scope, manifest):
    cursor.execute("SELECT * FROM ar.python_approved_profiles_for_manifest(%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, fingerprint(manifest)))
    return [row[0] for row in cursor.fetchall()]


def _compatible(baseline, profile):
    return (type(profile) is dict and all(key in baseline and key in profile for key in _COMPATIBILITY)
            and all(baseline[key] == profile[key] for key in _COMPATIBILITY))


def _pair(cursor, policy, manifests, *, why=None, publishable=None, select_initial=False):
    """Do not let a model declare a baseline or choose between approved comparisons."""
    def blocker(code):
        if why is not None:
            why.append(code)
        return None

    if type(manifests) is not list or not 1 <= len(manifests) <= 12:
        return blocker("object_review_pins_invalid")
    source = {}
    for manifest in manifests:
        version = manifest["version_sha256"]
        ExperimentalWorkspace.verify_manifest(manifest, expected_version=version)
        if version in source:
            raise ValueError("Duplicate exact workspace version")
        source[version] = manifest
    scope = policy.scope
    slug, rev, digest = policy.baseline_profile
    baseline = ExecutionProfiles.resolve(cursor, scope, slug, rev)
    if not baseline or baseline.get("contract_sha256") != digest or baseline.get("evaluator_adapter") != "numeric-metrics":
        return blocker("object_review_baseline_unavailable")
    matching_baselines = [m for m in source.values() if fingerprint(m) == baseline.get("workspace_manifest_sha256")]
    if len(matching_baselines) == 1:
        baseline_manifest = matching_baselines[0]
        external = False
    elif not matching_baselines and policy.baseline_manifest is not None:
        baseline_manifest = json.loads(policy.baseline_manifest)
        ExperimentalWorkspace.verify_manifest(baseline_manifest, expected_version=baseline_manifest.get("version_sha256"))
        if (fingerprint(baseline_manifest) != baseline.get("workspace_manifest_sha256")
                or baseline_manifest["version_sha256"] in source):
            return blocker("object_review_pins_invalid")
        external = True
    else:
        return blocker("object_review_baseline_unavailable")
    _lane_profile(baseline, baseline_manifest, policy.environment, baseline["runtime_version"])
    matched = []
    unbound = []
    for version, manifest in source.items():
        if version == baseline_manifest["version_sha256"]:
            continue
        profiles = _approved_matches(cursor, scope, manifest)
        if len(profiles) > 1:
            return blocker("object_review_candidate_ambiguous")
        if not profiles:
            unbound.append(manifest)
        if len(profiles) == 1 and _compatible(baseline, profiles[0]):
            profile = profiles[0]
            _lane_profile(profile, manifest, policy.environment, baseline["runtime_version"])
            matched.append((manifest, profile))
    if len(matched) != 1:
        if not matched and unbound and publishable is not None:
            if len(unbound) == 1:
                publishable.extend(unbound)
            elif select_initial and policy.allow_exact_generated_profiles is True:
                # A reviewed plan authorizes one initial comparison, not one run
                # per suggestion. Deterministically nominate exactly one version
                # for the existing publication and independent review, not execution.
                publishable.append(min(unbound, key=lambda item: item["version_sha256"]))
                return blocker("object_review_candidate_unapproved")
        return blocker("object_review_candidate_ambiguous"
                       if len(matched) > 1 or len(unbound) > 1 else "object_review_candidate_unapproved")
    (candidate, profile), = matched
    return baseline, baseline_manifest, candidate, profile, external


def schedule_workspace_checks(transport, scope, plan_id, candidate, environment, runtime):
    """Submit bounded workspace-only diagnostics, never grant evaluation."""
    if runtime is None or runtime.image_ref != environment.image_ref:
        return
    limits = environment.resources
    # Keep the exact approved software; drop data and artifact channels and
    # reduce the per-operation limits for development diagnostics.
    wall = min(limits.wall_seconds, 30)
    command = min(limits.command_seconds, wall)
    isolated = replace(environment, datasets=(), resources=replace(
        limits, wall_seconds=wall, command_seconds=command, cpu_seconds=min(limits.cpu_seconds, command),
        processes=1, max_artifacts=0, max_artifact_bytes=0, artifact_retention_seconds=0,
        max_log_bytes=min(limits.max_log_bytes, 4096),
    ))
    version = candidate["version_sha256"]
    ide = CandidateWorkspaceIDE(candidate, expected_version=version,
                               workspace_id=scope.workspace_id, project_id=scope.project_id)
    checks = transport.workspace_check_queue()
    for operation, capability in (("python_syntax", "compile"), ("python_development_tests", "test")):
        if capability not in runtime.capabilities:
            continue
        try:
            request = GuestCheckRequest(version_sha256=version, operation=operation)
            diagnostic = ide.guest_plan(request, environment=isolated,
                                         approved_environment_sha256=isolated.environment_sha256)
        except ValueError:
            # No matching test paths is not a passing test.
            continue
        checks.enqueue(plan_id, runtime_sha256=runtime.digest, check=diagnostic, environment=isolated)



def review_generated_profile(transport, policy, plan_id, manifest):
    """Independent review is explicit; a baseline approval alone never grants this."""
    if (policy.allow_exact_generated_profiles is not True or
            transport.scope != policy.scope or transport.expected_image_ref != policy.environment.image_ref):
        return False
    from ..persistence.execution_manifest_publisher import generated_candidate_profile

    version = manifest["version_sha256"]
    ExperimentalWorkspace.verify_manifest(manifest, expected_version=version)
    slug = generated_candidate_profile(plan_id, version, policy.baseline_profile)
    scope = policy.scope
    with transport._transaction(evaluating=True) as cursor:
        base_slug, base_revision, base_digest = policy.baseline_profile
        baseline = ExecutionProfiles.resolve(cursor, scope, base_slug, base_revision)
        candidate = ExecutionProfiles.read_registered(cursor, scope, slug, 1)
        if (not baseline or baseline.get("contract_sha256") != base_digest or
                not candidate or candidate.get("profile") != slug or candidate.get("revision") != 1 or
                baseline.get("workspace_manifest_id") == candidate.get("workspace_manifest_id") or
                candidate.get("evaluator_adapter") != "numeric-metrics" or
                not re.fullmatch(r"[a-f0-9]{64}", candidate.get("contract_sha256", ""))):
            return False
        source_fields = {"profile", "revision", "workspace_manifest_id", "workspace_manifest_sha256"}
        rules = set(ProfileRegistration.model_fields) - source_fields
        if any(key not in baseline or key not in candidate or baseline[key] != candidate[key] for key in rules):
            return False
        _lane_profile(candidate, manifest, policy.environment, baseline["runtime_version"])
        if RuntimeCatalog.match_environment(cursor, scope, policy.environment) is not True:
            return False
        return ExecutionProfiles.approve(cursor, scope, slug, 1, candidate["contract_sha256"])

def reusable_evaluator_loader(raw, *, workspace_diagnostics=False, publish_manifest=None, include_durable=False):
    entries = reusable_policies(raw)
    if not entries and not include_durable:
        return None
    if include_durable:
        from ..persistence.python_evaluation_packages import resolve_approved_package_policy
    by_scope = {}
    for entry in entries:
        by_scope.setdefault(entry.scope, []).append(entry)

    def bind(transport, scope):
        if type(transport) is not ObjectResultTransport or transport.scope != scope:
            raise PermissionError("A scoped independent evaluator transport is required")
        if scope not in by_scope and not include_durable:
            return
        if not transport.has_pinned_runtime_policy:
            raise PermissionError("A scoped, pinned runtime policy is required")
        with transport._transaction(evaluating=True) as cursor:
            cursor.execute("SELECT to_regprocedure('ar.pending_python_evaluation_intents(uuid,uuid,integer)') "
                           "IS NOT NULL AND to_regprocedure('ar.python_approved_profiles_for_manifest(uuid,uuid,text)') IS NOT NULL")
            if cursor.fetchone() != (True,):
                return
            cursor.execute("SELECT * FROM ar.pending_python_evaluation_intents(%s,%s,%s)",
                           (scope.workspace_id, scope.project_id, 8))
            rows = cursor.fetchall()
        for plan_id, plan_sha, raw_proposal, manifests in rows:
            try:
                proposal = PythonEvaluationProposal.model_validate(raw_proposal)
                reasons, publishable = [], []
                runtime = result = None
                with transport._transaction(evaluating=True) as cursor:
                    # A reviewed, plan-bound durable package takes precedence over workspace defaults.
                    durable = resolve_approved_package_policy(cursor, scope, plan_id, plan_sha) if include_durable else None
                    if durable is not None and durable.status == "invalid":
                        policy, blocker = None, "object_review_pins_invalid"
                    else:
                        policies = ((durable.policy,) if durable is not None and durable.status == "ready"
                                    else by_scope.get(scope, ()))
                        policy, blocker = resolve_python_execution_policy(cursor, scope, proposal, policies)
                    if policy is None:
                        reasons.append(blocker)
                    elif transport.expected_image_ref != policy.environment.image_ref:
                        # A different exact approved image owns this pending
                        # package. Do not bind it, or mark it blocked here.
                        continue
                    elif not allows_baseline(cursor, scope, plan_id, plan_sha, policy.baseline_profile):
                        reasons.append("object_review_baseline_unavailable")
                    else:
                        runtime = (RuntimeCatalog.resolve_image(cursor, scope, policy.environment.image_ref)
                                   if workspace_diagnostics else None)
                        result = _pair(
                            cursor, policy, manifests, why=reasons, publishable=publishable,
                            select_initial=durable is not None and durable.status == "ready",
                        )
                if result is None:
                    if publish_manifest is not None and len(publishable) == 1:
                        from ..persistence.execution_manifest_publisher import request_candidate_registration

                        candidate = publishable[0]
                        published = publish_manifest(scope, plan_id=plan_id, plan_sha256=plan_sha, manifest=candidate)
                        if published is not None:
                            request_candidate_registration(transport, published.artifact_id, policy.baseline_profile)
                            review_generated_profile(transport, policy, plan_id, candidate)
                    note_status(transport, plan_id, plan_sha, reasons[0] if reasons else "object_review_pins_invalid")
                    continue
                base, baseline, candidate, profile, external = result
                review = ApprovedPythonEvaluation(
                    workspace_id=scope.workspace_id, project_id=scope.project_id, plan_id=plan_id,
                    plan_sha256=plan_sha, proposal_sha256=fingerprint(proposal.model_dump(mode="json")),
                    dataset=proposal.dataset, reference_baseline=proposal.reference_baseline,
                    resource_profile=proposal.resource_profile, dataset_id=_uuid(base["dataset_id"]),
                    dataset_version_id=_uuid(base["dataset_version_id"]), development_split_id=_uuid(base["development_split_id"]),
                    environment_sha256=policy.environment.environment_sha256, baseline_version_sha256=baseline["version_sha256"],
                    output_schema_sha256=base["output_schema_sha256"], metric=proposal.metric, k=proposal.k,
                    minimum_improvement=proposal.minimum_improvement, split="development",
                )
                if workspace_diagnostics:
                    schedule_workspace_checks(transport, scope, plan_id, candidate, policy.environment, runtime)
                candidate_pin = _profile([profile["profile"], profile["revision"], profile["contract_sha256"]])
                # Existing row lock/permissions recheck active profiles, plan digest,
                # user opt-in, comparison windows, manifest and storage pins.
                admitted = transport.bind_reviewed_comparison(
                    plan_id, uuid5(plan_id, fingerprint([plan_sha, policy.baseline_profile, candidate_pin])),
                    plan_sha256=plan_sha, proposal=proposal, review=review,
                    baseline_profile=policy.baseline_profile, candidate_profile=candidate_pin,
                    baseline=baseline, candidate=candidate, environment=policy.environment,
                    feature_object=policy.feature, protected_cohort_sha256=policy.cohort_sha256,
                    external_baseline=external,
                )
                if admitted is not True:
                    note_status(transport, plan_id, plan_sha, "object_review_binding_pending")
            except (KeyError, AttributeError, TypeError, ValueError, PermissionError):
                note_status(transport, plan_id, plan_sha, "object_review_pins_invalid")
                # A draft, drifted policy, or rejected candidate must not prevent
                # another already approved run from progressing.
                continue

        # Feedback and candidate generation are still handled by the original
        # model worker. Reuse only a separately approved exact child profile.
        if include_durable:
            _bind_approved_revision(transport, scope, entries, publish_manifest=publish_manifest, include_durable=True)
        elif publish_manifest is None:
            _bind_approved_revision(transport, scope, entries)
        else:
            _bind_approved_revision(transport, scope, entries, publish_manifest=publish_manifest)

    return bind


def _bind_approved_revision(transport, scope, entries, *, publish_manifest=None, include_durable=False):
    from ..persistence.object_model_feedback import bind_reviewed_successor, next_successor_review

    proof = next_successor_review(transport)
    if not proof:
        return False
    try:
        baseline_pin = _profile([proof["baseline_profile"], proof["baseline_revision"], proof["baseline_contract_sha256"]])
        template = proof["template_profile"]
        if include_durable:
            from ..persistence.python_evaluation_packages import resolve_approved_package_policy
            with transport._transaction(evaluating=True) as cursor:
                durable = resolve_approved_package_policy(cursor, scope, _uuid(proof["plan_id"]), proof.get("plan_sha256"))
            if durable.status == "invalid":
                return False
            if durable.status == "ready":
                entries = (durable.policy,)
        matches = [policy for policy in entries if policy.scope == scope and policy.baseline_profile == baseline_pin
                   and policy.environment.environment_sha256 == template.get("environment_sha256")]
        if len(matches) != 1:
            return False
        manifest = proof["manifest"]
        ExperimentalWorkspace.verify_manifest(manifest, expected_version=manifest["version_sha256"])
        with transport._transaction(evaluating=True) as cursor:
            if not allows_baseline(cursor, scope, _uuid(proof["plan_id"]),
                                              proof.get("plan_sha256"), baseline_pin):
                return False
            approved = _approved_matches(cursor, scope, manifest)
        if not approved and publish_manifest is not None:
            # The post-score, plan-bound proof exists only after 0098 and is
            # still rechecked by the publisher and by the control registrar.
            plan_sha = proof.get("plan_sha256")
            if (type(plan_sha) is str and re.fullmatch(r"[0-9a-f]{64}", plan_sha)
                    and transport.expected_image_ref == matches[0].environment.image_ref):
                from ..persistence.execution_manifest_publisher import request_candidate_registration

                plan_id = _uuid(proof["plan_id"])
                published = publish_manifest(scope, plan_id=plan_id, plan_sha256=plan_sha, manifest=manifest)
                if published is not None:
                    request_candidate_registration(transport, published.artifact_id, baseline_pin)
                    review_generated_profile(transport, matches[0], plan_id, manifest)
            return False
        if len(approved) != 1 or not _compatible(template, approved[0]):
            return False
        profile = approved[0]
        _lane_profile(profile, manifest, matches[0].environment, template["runtime_version"])
        slug, revision, digest = _profile([profile["profile"], profile["revision"], profile["contract_sha256"]])
        return bind_reviewed_successor(transport, _uuid(proof["plan_id"]), profile_slug=slug,
                                       revision=revision, contract_sha256=digest)
    except (KeyError, AttributeError, TypeError, ValueError, PermissionError):
        return False
