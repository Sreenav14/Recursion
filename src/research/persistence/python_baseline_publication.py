"""Versioned publication of an exact independently prepared baseline pair."""
from hashlib import sha256
from io import BytesIO
import json
import re
from uuid import UUID

from ..api.object_storage import ObjectRef
from ..evaluation.object_research_metrics import OBJECT_NUMERIC_EVALUATOR_VERSION
from ..evaluation.research_metrics import ResearchMetricSpec, _strict_json
from ..experiments.microsandbox_local import _VERSION as MICROSANDBOX_VERSION
from ..experiments.research_environment import MIB
from ..kernel import Scope, fingerprint
from .execution_manifest_publisher import _transaction, _version
from .execution_profiles import ExecutionProfiles, ProfileRegistration
from .object_research_launch import OBJECT_RESEARCH_ADAPTER
from .python_evaluation_packages import (
    PreparedPythonBaseline, PythonEvaluationPackageRequest, PythonEvaluationPackages, _canonical_python_baseline,
    _check_generated_reference, _packet, _pinned_development_split, _receipt_exists, baseline_prediction_schema,
    infer_development_metric,
)
from .runtime_catalog import RuntimeCatalog


_RESERVE = "ar.reserve_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea)"
_KINDS = ("execution_manifest", "execution_environment")
_FIELDS = {"kind", "key", "sha256", "size_bytes", "object_version", "state"}
_BUCKET = "ar-artifacts"


def reference_manifest_from_study(study, version_sha256):
    """Extract an exact generated workspace as an inert comparator proposal.

    Only a project-authorized, retained investigation may supply this input.
    The caller publishes it through the existing manual-artifact catalog; a
    subsequent exact-plan evaluator review is still mandatory.
    """
    from ..experiments.workspace import ExperimentalWorkspace

    if (type(study) is not dict or study.get("review_kind") != "live_objective_study"
            or type(version_sha256) is not str or re.fullmatch(r"[a-f0-9]{64}", version_sha256) is None):
        raise ValueError("Select a retained generated Python workspace.")
    manifests = study.get("experimental_workspaces", [])
    if type(manifests) is not list:
        raise ValueError("Invalid retained workspace list.")
    matches = [manifest for manifest in manifests if type(manifest) is dict
               and manifest.get("version_sha256") == version_sha256]
    if len(matches) != 1:
        raise ValueError("The selected generated reference workspace is missing or ambiguous.")
    try:
        workspace = ExperimentalWorkspace.verify_manifest(matches[0], expected_version=version_sha256)
        canonical = workspace.manifest(matches[0]["parent_sha256"])
        return _canonical_python_baseline(canonical, version_sha256)
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError("The selected workspace is not a canonical Python reference.") from error


def read_python_baseline_source(scope, *, ref, media_type, source_store, reference_source_reader=None):
    """Read only the owner's exact ready workspace JSON artifact. Never list alternatives.

    Caller must resolve `ref` from the trusted scoped source pin in the current
    review; no evaluator/guest receives the source reader's credentials.
    """
    if (type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
            or type(ref) is not ObjectRef or ref.bucket != _BUCKET or type(ref.key) is not str
            or re.fullmatch(rf"{scope.workspace_id}/{scope.project_id}/(?:manual/[0-9a-f]{{64}}|"
                            r"reference-workspaces/[0-9a-f]{64}|"
                            r"execution-manifests/[0-9a-f-]{36}/(?:[0-9a-f]{64}|"
                            r"baseline-v1/[0-9a-f]{64}/execution_manifest)/[0-9a-f]{64}\.json)", ref.key) is None
            or not isinstance(ref.sha256, str) or re.fullmatch(r"[0-9a-f]{64}", ref.sha256) is None
            or type(ref.size_bytes) is not int or not 2 <= ref.size_bytes <= 48_000
            or media_type != "application/json"):
        raise PermissionError("Select one ready in-project Python workspace manifest JSON artifact")
    _version(ref.version_id)
    if ref.key.split("/")[2] == "reference-workspaces":
        if ref.key.rsplit("/", 1)[1] != ref.sha256 or not callable(reference_source_reader):
            raise PermissionError("No exact-project reference staging reader is authorized")
        source_store = reference_source_reader(scope)
    if not callable(getattr(source_store, "copy_verified", None)):
        raise PermissionError("Select one ready in-project Python workspace manifest JSON artifact")
    with BytesIO() as stream:
        source_store.copy_verified(ref, stream, max_bytes=ref.size_bytes)
        body = stream.getvalue()
    if len(body) != ref.size_bytes or sha256(body).hexdigest() != ref.sha256:
        raise PermissionError("The selected baseline artifact no longer matches its verified object pin")
    try:
        manifest = _strict_json(body.decode("ascii"))
        if type(manifest) is not dict:
            raise ValueError("Expected a Python workspace object")
        version = manifest["version_sha256"]
        if _canonical_python_baseline(manifest, version) != body:
            raise ValueError("Expected exact canonical workspace JSON bytes")
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise ValueError(
            "Choose a canonical Recursion Python workspace manifest JSON; formatted JSON or raw Python is not supported here."
        ) from None
    return manifest, version


def _reservation_pair(rows, prepared, handoff_sha256):
    """Check the full pair before any write; no path comes from an API caller."""
    if type(rows) is not list or len(rows) != 2 or any(type(row) is not dict or set(row) != _FIELDS for row in rows):
        raise PermissionError("Invalid scoped baseline staging receipts")
    kinds = [row["kind"] for row in rows]
    if any(type(kind) is not str or kind not in _KINDS for kind in kinds) or len(set(kinds)) != 2:
        raise PermissionError("The two baseline staging receipts must identify distinct expected artifacts")
    indexed = {row["kind"]: row for row in rows}
    scope = prepared.scope
    prefix = (f"{scope.workspace_id}/{scope.project_id}/execution-manifests/"
              f"{prepared.plan_id}/baseline-v1/{handoff_sha256}/")
    pairs = []
    for artifact in prepared.artifacts:
        row = indexed[artifact.kind]
        if (row["key"] != f"{prefix}{artifact.kind}/{artifact.sha256}.json"
                or row["sha256"] != artifact.sha256 or type(row["size_bytes"]) is not int
                or row["size_bytes"] != len(artifact.body) or row["state"] not in ("staging", "registered")
                or row["state"] == "registered" and row["object_version"] is None):
            raise PermissionError("The baseline staging receipt differs from the exact reserved input")
        if row["object_version"] is not None:
            _version(row["object_version"])
        pairs.append((artifact, row))
    return pairs


def _handoff_digest(prepared):
    pins = [prepared.plan_sha256, *(artifact.sha256 for artifact in prepared.artifacts)]
    return sha256(":".join(pins).encode("ascii")).hexdigest()


def publish_python_baseline(transport, *, prepared, manifest_store):
    """Conditionally publish verified objects; only the scoped SQL settles artifacts.

    Failed or interrupted attempts leave staging intact for exact retry/cleanup.
    A successful result is two artifact identifiers, never a profile or grant.
    """
    if (type(prepared) is not PreparedPythonBaseline or prepared.scope != transport.scope
            or prepared.environment.image_ref != transport.expected_image_ref
            or not isinstance(prepared.plan_sha256, str) or re.fullmatch(r"[a-f0-9]{64}", prepared.plan_sha256) is None
            or tuple(a.kind for a in prepared.artifacts) != _KINDS
            or any(type(a.body) is not bytes or not 2 <= len(a.body) <= 48_000
                   or sha256(a.body).hexdigest() != a.sha256 for a in prepared.artifacts)
            or prepared.artifacts[1].sha256 != prepared.environment.environment_sha256):
        raise PermissionError("Expected a validated baseline for this exact plan and evaluator scope")
    if not all(callable(getattr(manifest_store, name, None)) for name in ("put_stream", "copy_verified")):
        return None  # No authorized per-project writer/reader. Do not provision here.

    handoff_sha256 = _handoff_digest(prepared)
    args = (prepared.scope.workspace_id, prepared.scope.project_id, prepared.plan_id,
            prepared.plan_sha256, handoff_sha256)
    with transport._transaction(evaluating=True) as cursor:
        cursor.execute("SELECT to_regprocedure(%s) IS NOT NULL", (_RESERVE,))
        if cursor.fetchone() != (True,):
            return None
        cursor.execute("SELECT ar.reserve_python_baseline(%s,%s,%s,%s,%s,%s,%s)",
                       (*args, *(a.body for a in prepared.artifacts)))
        row = cursor.fetchone()
    if not row or row == (None,):
        return None

    for artifact, reserved in _reservation_pair(row[0], prepared, handoff_sha256):
        key, version, size = reserved["key"], reserved["object_version"], reserved["size_bytes"]
        if version is None:
            with BytesIO(artifact.body) as stream:
                version = manifest_store.put_stream(_BUCKET, key, stream, size_bytes=size, sha256=artifact.sha256)
        ref = ObjectRef(_BUCKET, key, _version(version), artifact.sha256, size)
        with BytesIO() as observed:
            manifest_store.copy_verified(ref, observed, max_bytes=size)
            if observed.getvalue() != artifact.body:
                raise PermissionError("The versioned baseline readback differs from the reserved bytes")
        with transport._transaction(evaluating=True) as cursor:
            cursor.execute("SELECT ar.record_python_baseline_version(%s,%s,%s,%s,%s,%s,%s,%s)",
                           (*args, artifact.kind, artifact.sha256, ref.version_id))
            if cursor.fetchone() != (True,):
                return None

    with transport._transaction(evaluating=True) as cursor:
        cursor.execute("SELECT ar.finish_python_baseline(%s,%s,%s,%s,%s,%s,%s)",
                       (*args, *(a.body for a in prepared.artifacts)))
        row = cursor.fetchone()
    if not row or row == (None,):
        return None
    ids = row[0]
    if type(ids) is not dict or set(ids) != set(_KINDS) or any(type(val) is not str for val in ids.values()):
        raise PermissionError("The settled baseline must return exactly two artifact identities")
    try:
        result = tuple(UUID(ids[kind]) for kind in _KINDS)
    except ValueError:
        raise PermissionError("The settled baseline artifact identity is invalid") from None
    if any(not ident.int or str(ident) != ids[kind] for ident, kind in zip(result, _KINDS)) or result[0] == result[1]:
        raise PermissionError("The settled baseline artifact identities are not distinct immutable pins")
    return result


def _registered_baseline_pair(cursor, prepared, *, artifacts, reader):
    handoff = _handoff_digest(prepared)
    scope = prepared.scope
    for artifact_id, payload in zip(artifacts, prepared.artifacts, strict=True):
        key = (f"{scope.workspace_id}/{scope.project_id}/execution-manifests/"
               f"{prepared.plan_id}/baseline-v1/{handoff}/{payload.kind}/{payload.sha256}.json")
        cursor.execute("""
            SELECT a.object_version FROM ar.artifacts a
            JOIN ar.staged_assets s
              ON (s.workspace_id,s.project_id,s.bucket,s.object_key,s.object_version)=
                 (a.workspace_id,a.project_id,a.bucket,a.object_key,a.object_version)
            WHERE (a.workspace_id,a.project_id,a.id,a.kind,a.bucket,a.object_key,a.sha256,a.size_bytes)=
                  (%s,%s,%s,%s,%s,%s,%s,%s)
              AND a.status='ready' AND a.media_type='application/json' AND s.state='registered'
              AND a.metadata->>'source'='owner-reviewed-python-baseline'
              AND a.metadata->>'handoff_sha256'=%s
              AND (a.retention_until IS NULL OR a.retention_until>clock_timestamp())
        """, (scope.workspace_id, scope.project_id, artifact_id, payload.kind, _BUCKET, key,
              payload.sha256, len(payload.body), handoff))
        row = cursor.fetchone()
        if not row:
            return False
        ref = ObjectRef(_BUCKET, key, _version(row[0]), payload.sha256, len(payload.body))
        with BytesIO() as observed:
            reader.copy_verified(ref, observed, max_bytes=ref.size_bytes)
            if observed.getvalue() != payload.body:
                raise PermissionError("The baseline artifact differs from the exact ready staged bytes")
    return True


def settle_python_baseline_package(control_connect, *, prepared, artifacts, manifest_reader):
    """Register the draft only; the existing independent 0101 worker decides it.

    Protocol pins come from the concrete native runner and selected evaluator.
    Neither a profile draft nor its package is execution consent or a score.
    """
    if (type(prepared) is not PreparedPythonBaseline or type(artifacts) is not tuple or len(artifacts) != 2
            or any(type(ident) is not UUID or not ident.int for ident in artifacts) or artifacts[0] == artifacts[1]):
        raise ValueError("Two exact independently settled baseline artifact identifiers are required")
    if not callable(getattr(manifest_reader, "copy_verified", None)):
        return None  # No scoped readback capability on the control lane.
    env = prepared.environment
    dataset, = env.datasets
    budget = env.resources
    manifest, provenance = prepared.artifacts
    metric = ResearchMetricSpec(prepared.proposal.metric, prepared.proposal.k)
    if metric.k is not None and metric.k > budget.max_candidates_per_sample:
        return None  # The requested cutoff cannot fit the exact review limits.
    profile = ProfileRegistration(
        profile="baseline-" + _handoff_digest(prepared)[:40], revision=1,
        workspace_manifest_id=artifacts[0], workspace_manifest_sha256=manifest.sha256,
        environment_id=artifacts[1], environment_sha256=provenance.sha256,
        dataset_id=dataset.dataset_id, dataset_version_id=dataset.version_id,
        dataset_manifest_sha256=prepared.dataset_manifest_sha256,
        development_split_id=prepared.development_split_id, development_split_sha256=prepared.development_split_sha256,
        execution_adapter=OBJECT_RESEARCH_ADAPTER, runtime_version=MICROSANDBOX_VERSION, image_digest=env.image_digest,
        evaluator_adapter="numeric-metrics", evaluator_version=OBJECT_NUMERIC_EVALUATOR_VERSION,
        output_schema_sha256=baseline_prediction_schema(metric),
        max_seconds=budget.wall_seconds, max_memory_mib=budget.memory_bytes // MIB, max_disk_mib=budget.overlay_bytes // MIB,
        max_cpus=budget.vcpus, max_output_bytes=budget.max_prediction_bytes,
    )
    scope = prepared.scope
    identity = (scope.workspace_id, scope.project_id, prepared.plan_id)
    with _transaction(control_connect, scope, evaluator=False) as cursor:
        if not PythonEvaluationPackages._available(cursor):
            return None
        cursor.execute("SELECT 1 FROM ar.projects WHERE (workspace_id,id,status)=(%s,%s,'active') FOR UPDATE",
                       identity[:2])
        if cursor.fetchone() != (1,):
            return None
        cursor.execute("""
            SELECT q.requested_by,(i.plan->>'revision')::bigint,i.plan->>'objective',
                   i.plan->'development_dataset',i.plan->'python_execution_resources',i.plan->'python_scalar_reference',
                   i.plan->'python_generated_reference',i.plan#>'{objective_understanding,clarification_answers}'
            FROM ar.research_intakes i
            JOIN ar.python_plan_review_requests q
              ON (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=(i.workspace_id,i.project_id,i.id,i.plan_sha256)
            JOIN ar.memberships m ON (m.workspace_id,m.user_id)=(q.workspace_id,q.requested_by) AND m.role='owner'
            LEFT JOIN ar.artifacts src ON (src.workspace_id,src.project_id)=(i.workspace_id,i.project_id)
              AND src.id::text=i.plan#>>'{python_reference_baseline,artifact_id}'
            CROSS JOIN LATERAL ar.python_plan_review_view(i.workspace_id,i.project_id,i.id,i.plan_sha256) review
            WHERE (i.workspace_id,i.project_id,i.id,i.plan_sha256)=(%s,%s,%s,%s)
              AND i.plan->'python_evaluation_draft'='true'::jsonb AND review.status='pending'
              AND ((i.plan->'python_scalar_reference' IS NULL AND i.plan->'python_generated_reference' IS NULL
                    AND src.bucket='ar-artifacts' AND src.kind='manual_evidence'
                    AND src.status='ready' AND src.media_type='application/json'
                    AND (src.retention_until IS NULL OR src.retention_until>clock_timestamp())
                    AND (src.sha256,src.size_bytes)=(%s,%s)
                    AND src.sha256=i.plan#>>'{python_reference_baseline,artifact_sha256}'
                    AND src.object_version=i.plan#>>'{python_reference_baseline,object_version}'
                    AND src.media_type=i.plan#>>'{python_reference_baseline,media_type}'
                    AND to_jsonb(src.size_bytes)=i.plan#>'{python_reference_baseline,size_bytes}')
                   OR (src.id IS NULL AND i.plan->'python_reference_baseline' IS NULL AND
                        ((jsonb_typeof(i.plan->'python_scalar_reference')='object'
                          AND i.plan->'python_generated_reference' IS NULL)
                         OR (jsonb_typeof(i.plan->'python_generated_reference')='object'
                             AND i.plan->'python_scalar_reference' IS NULL))))
              AND NOT EXISTS (SELECT FROM ar.research_intakes n
                   WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(i.workspace_id,i.project_id,i.id))
              AND NOT EXISTS (SELECT FROM ar.research_runs r
                   WHERE (r.workspace_id,r.project_id,r.plan_id)=(i.workspace_id,i.project_id,i.id))
        """, (*identity, prepared.plan_sha256, manifest.sha256, len(manifest.body)))
        row = cursor.fetchone()
        if not row:
            return None
        actor, rev, objective, selected, resources = row[:5]
        designed_recipe = row[5] if len(row) > 5 else None
        generated_recipe = row[6] if len(row) > 6 else None
        answers = row[7] if len(row) > 7 else None
        if (type(actor) is not UUID or not actor.int or type(selected) is not dict
                or (selected.get("dataset_id"), selected.get("version_id"), selected.get("manifest_sha256"))
                   != (str(dataset.dataset_id), str(dataset.version_id), prepared.dataset_manifest_sha256)
                or resources != env.provenance()["resources"]):
            return None
        if designed_recipe is not None:
            from .research_intake import _trusted_scalar_reference

            trusted_recipe = _trusted_scalar_reference(cursor, scope, selected, prepared.proposal.metric)
            if (trusted_recipe is None or trusted_recipe.model_dump(mode="json") != designed_recipe
                    or (trusted_recipe.manifest_sha256, trusted_recipe.workspace_version_sha256,
                        trusted_recipe.feature_sha256) != (manifest.sha256, prepared.workspace_version_sha256,
                                                         prepared.feature_object.sha256)):
                return None
        if generated_recipe is not None:
            from types import SimpleNamespace

            try:
                _check_generated_reference(
                    generated_recipe, prepared.proposal,
                    SimpleNamespace(sha256=dataset.content_sha256, schema_sha256=dataset.schema_sha256),
                    manifest_sha=manifest.sha256, workspace_sha=prepared.workspace_version_sha256,
                    output_schema=profile.output_schema_sha256,
                )
            except (ValueError, PermissionError):
                return None
        if infer_development_metric(objective, verified_scalar=(designed_recipe is not None or
                                                               (generated_recipe is not None and metric.k is None)),
                                    clarification_answers=answers) != metric:
            return None  # Ambiguous metrics require the existing explicit independent review path.
        if (not RuntimeCatalog.match_environment(cursor, scope, env, request=prepared.proposal.runtime_request)
                or _pinned_development_split(cursor, scope, selected)
                   != (prepared.development_split_id, prepared.development_split_sha256)
                or _receipt_exists(cursor, scope, selected) != "ready"):
            return None
        runtime = RuntimeCatalog.resolve_image(cursor, scope, env.image_ref)
        if (runtime is None or runtime.digest != prepared.runtime_sha256
                or not _registered_baseline_pair(cursor, prepared, artifacts=artifacts, reader=manifest_reader)):
            return None
        request = PythonEvaluationPackageRequest(
            plan_sha256=prepared.plan_sha256, revision=rev, proposal=prepared.proposal, profile=profile,
            environment=env.provenance(), baseline_manifest=_strict_json(manifest.body.decode("ascii")),
            feature_object=prepared.feature_object,
        )
        _, draft = _packet(scope, request)
        digest = fingerprint(draft)
        if (existing := PythonEvaluationPackages._read(cursor, identity)) is not None:
            return existing if existing.package_sha256 == digest else None
        registered = ExecutionProfiles.register(cursor, scope, profile)
        if (type(registered) is not dict
                or any(registered.get(key) != value for key, value in profile.model_dump(mode="json").items())):
            raise PermissionError("The draft execution profile differs from the reviewed baseline")
        cursor.execute("SELECT set_config('app.user_id', %s, true)", (str(actor),))
        cursor.execute("""
            INSERT INTO ar.python_evaluation_packages
              (workspace_id,project_id,plan_id,plan_sha256,package_sha256,profile,profile_revision,contract_sha256,draft,requested_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
            ON CONFLICT (workspace_id,project_id,plan_id) DO NOTHING
        """, (*identity, prepared.plan_sha256, digest, profile.profile, profile.revision,
              registered["contract_sha256"], json.dumps(draft, allow_nan=False), actor))
        saved = PythonEvaluationPackages._read(cursor, identity)
        if saved is None or saved.package_sha256 != digest:
            raise PermissionError("The exact owner-reviewed evaluation package could not be settled")
        return saved
