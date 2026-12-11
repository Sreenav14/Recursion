"""Publish only exact retained candidates; never grant comparison execution."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import re
from uuid import UUID

from ..api.object_storage import ObjectRef
from ..experiments.workspace import ExperimentalWorkspace
from ..kernel import Scope, fingerprint
from .execution_profiles import ExecutionProfiles


_BUCKET = "ar-artifacts"
_MAX = 48_000
_HASH = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class PublishedExecutionManifest:
    artifact_id: UUID
    reference: ObjectRef
    version_sha256: str


@contextmanager
def _transaction(connect, scope, *, evaluator):
    with connect() as connection, connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE ar_evaluator" if evaluator else "SET LOCAL ROLE ar_control")
        cursor.execute("SELECT set_config('app.workspace_id',%s,true)", (str(scope.workspace_id),))
        yield cursor


def _version(value):
    if (type(value) is not str or not 1 <= len(value) <= 256 or value == "null"
            or not value.strip() or value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError("A confirmed exact versioned storage response is required.")
    return value


class ExecutionManifestPublisher:
    """The caller must use a scope-bound writer/reader, not a general MinIO client."""

    def __init__(self, evaluator_connect, scope: Scope, manifest_store):
        if (type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
                or not callable(getattr(manifest_store, "put_stream", None))
                or not callable(getattr(manifest_store, "copy_verified", None))):
            raise TypeError("A scoped versioned manifest store is required.")
        self._connect, self.scope, self._store = evaluator_connect, scope, manifest_store

    def publish(self, *, plan_id, plan_sha256, manifest):
        """Reserve, use conditional exact-version MinIO and then commit ready metadata.

        A missing migration or unapproved exact plan returns None. An unknown
        storage outcome leaves the DB reservation as-is; a later retry may
        accept the existing deterministic key only through exact content readback.
        No delete, overwrite, profile approval, or queue admission occurs here.
        """
        if (type(plan_id) is not UUID or not plan_id.int or type(plan_sha256) is not str
                or not _HASH.fullmatch(plan_sha256) or type(manifest) is not dict
                or not isinstance(manifest.get("version_sha256"), str)
                or not _HASH.fullmatch(manifest["version_sha256"])):
            raise ValueError("Exact plan and retained candidate pins are required.")
        version = manifest["version_sha256"]
        ExperimentalWorkspace.verify_manifest(manifest, expected_version=version)
        if manifest.get("execution_status") != "awaiting_isolated_runner":
            raise ValueError("Only a retained unexecuted candidate can be published.")
        payload = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if not 2 <= len(payload) <= _MAX:
            raise ValueError("Candidate manifest exceeds its publication bound.")
        digest = sha256(payload).hexdigest()
        scope = self.scope
        ids = (scope.workspace_id, scope.project_id)
        with _transaction(self._connect, scope, evaluator=True) as cursor:
            cursor.execute("SELECT to_regprocedure('ar.reserve_execution_manifest_publication(uuid,uuid,uuid,text,text,bytea)') IS NOT NULL")
            if cursor.fetchone() != (True,):
                return None
            cursor.execute("SELECT ar.reserve_execution_manifest_publication(%s,%s,%s,%s,%s,%s)",
                           (*ids, plan_id, plan_sha256, version, payload))
            reservation = cursor.fetchone()[0]
        if reservation is None:
            return None
        key = f"{ids[0]}/{ids[1]}/execution-manifests/{plan_id}/{version}/{digest}.json"
        required = {"artifact_id", "key", "sha256", "size_bytes", "object_version", "ready"}
        if (type(reservation) is not dict or set(reservation) != required
                or (reservation["key"], reservation["sha256"], reservation["size_bytes"]) != (key, digest, len(payload))
                or type(reservation["size_bytes"]) is not int or type(reservation["ready"]) is not bool
                or (reservation["ready"] and reservation["object_version"] is None)):
            raise PermissionError("The publication reservation returned unapproved pins.")
        artifact = UUID(reservation["artifact_id"])
        if not artifact.int:
            raise PermissionError("The publication reservation has no exact artifact ID.")
        object_version = reservation["object_version"]
        if object_version is None:
            with BytesIO(payload) as stream:
                object_version = self._store.put_stream(_BUCKET, key, stream, size_bytes=len(payload), sha256=digest)
        ref = ObjectRef(_BUCKET, key, _version(object_version), digest, len(payload))
        with BytesIO() as observed:
            self._store.copy_verified(ref, observed, max_bytes=len(payload))
            if observed.getvalue() != payload:
                raise PermissionError("Versioned readback differs from the approved retained manifest.")
        with _transaction(self._connect, scope, evaluator=True) as cursor:
            cursor.execute("SELECT ar.finish_execution_manifest_publication(%s,%s,%s,%s)",
                           (*ids, artifact, ref.version_id))
            if cursor.fetchone() != (True,):
                return None
        return PublishedExecutionManifest(artifact, ref, version)


def build_candidate_manifest_publisher(*, evaluator_connect, resolve_manifest_store):
    """Create a publisher only on an independently enrolled evaluator worker."""
    if not all(callable(callback) for callback in (evaluator_connect, resolve_manifest_store)):
        return None

    def publish(scope, *, plan_id, plan_sha256, manifest):
        if type(scope) is not Scope:
            raise TypeError("Expected a trusted project scope.")
        store = resolve_manifest_store(scope)
        return (None if store is None else ExecutionManifestPublisher(evaluator_connect, scope, store).publish(
            plan_id=plan_id, plan_sha256=plan_sha256, manifest=manifest,
        ))

    return publish


def generated_candidate_profile(plan_id, version_sha256, baseline_profile):
    return "candidate-" + fingerprint([str(plan_id), version_sha256, *baseline_profile])[:40]


def build_candidate_manifest_control_registrar(*, control_connect, resolve_manifest_reader):
    """Create a draft registrar for the existing control worker (not evaluator).

    The resolver must return a scope-bound versioned read-only client for the
    project's execution-manifests prefix, or None. It is not an upload grant.
    """
    if not all(callable(callback) for callback in (control_connect, resolve_manifest_reader)):
        return None

    def register(scope, *, plan_id, plan_sha256, version_sha256, baseline_profile, successor=False):
        if (type(successor) is not bool or type(scope) is not Scope or type(plan_id) is not UUID or not plan_id.int
                or not all(type(x) is str and _HASH.fullmatch(x) for x in (plan_sha256, version_sha256))
                or type(baseline_profile) is not tuple or len(baseline_profile) != 3):
            raise ValueError("Expected exact project, plan, candidate and baseline registry pins.")
        reader = resolve_manifest_reader(scope)
        if reader is None:
            return None
        candidate = generated_candidate_profile(plan_id, version_sha256, baseline_profile)
        slug, revision, digest = baseline_profile
        with _transaction(control_connect, scope, evaluator=False) as cursor:
            cursor.execute("SELECT to_regprocedure('ar.ready_execution_manifest_artifact(uuid,uuid,uuid,text,text)') IS NOT NULL")
            if cursor.fetchone() != (True,):
                return None
            cursor.execute("SELECT ar.ready_execution_manifest_artifact(%s,%s,%s,%s,%s)",
                           (scope.workspace_id, scope.project_id, plan_id, plan_sha256, version_sha256))
            artifact_id = cursor.fetchone()[0]
            if artifact_id is None:
                return None
            return ExecutionProfiles.register_object_candidate(
                cursor, scope, plan_id=plan_id, plan_sha256=plan_sha256,
                baseline_profile=slug, baseline_revision=revision, baseline_contract_sha256=digest,
                candidate_profile=candidate, candidate_revision=1, retained_version_sha256=version_sha256,
                retained_artifact_id=artifact_id, artifact_reader=reader,
                **({'successor': True} if successor else {}),
            )

    return register


def request_candidate_registration(transport, artifact_id, baseline_profile):
    """Persist only the evaluator-selected approved template pin for control."""
    with transport._transaction(evaluating=True) as cursor:
        cursor.execute("SELECT to_regprocedure('ar.request_execution_manifest_registration(uuid,uuid,uuid,text,integer,text)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            return False
        scope = transport.scope
        cursor.execute("SELECT ar.request_execution_manifest_registration(%s,%s,%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, artifact_id, *baseline_profile))
        return cursor.fetchone() == (True,)


def register_next_published_candidate(control_connect, scope, registrar):
    """Poll the existing control worker; no private evaluator configuration is passed."""
    if registrar is None:
        return False
    with _transaction(control_connect, scope, evaluator=False) as cursor:
        cursor.execute("SELECT to_regprocedure('ar.next_execution_manifest_registration(uuid,uuid)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            return False
        cursor.execute("SELECT ar.next_execution_manifest_registration(%s,%s)",
                       (scope.workspace_id, scope.project_id))
        value = cursor.fetchone()[0]
    if not isinstance(value, dict):
        return False
    return registrar(scope, plan_id=UUID(value["plan_id"]), plan_sha256=value["plan_sha256"],
                     version_sha256=value["version_sha256"], baseline_profile=tuple(value["baseline"]),
                     successor=value.get("successor", False)) is not None
