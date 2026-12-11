"""Typed access to the independently approved research execution profile registry."""

import json
from hashlib import sha256
from io import BytesIO
from re import fullmatch
from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator
from psycopg.types.json import Jsonb

from ..kernel.contracts import Contract

ProfileSlug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
ProfileRevision = Annotated[int, Field(ge=1, le=1_000_000)]
PinnedVersion = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
ImageDigest = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]


class ProfileRegistration(Contract):
    profile: ProfileSlug
    revision: ProfileRevision
    workspace_manifest_id: UUID
    workspace_manifest_sha256: Digest
    environment_id: UUID
    environment_sha256: Digest
    dataset_id: UUID
    dataset_version_id: UUID
    dataset_manifest_sha256: Digest
    development_split_id: UUID
    development_split_sha256: Digest
    execution_adapter: ProfileSlug
    runtime_version: PinnedVersion
    image_digest: ImageDigest
    evaluator_adapter: ProfileSlug
    evaluator_version: PinnedVersion
    output_schema_sha256: Digest
    max_seconds: Annotated[int, Field(ge=1, le=600)]
    max_memory_mib: Annotated[int, Field(ge=64, le=4096)]
    max_disk_mib: Annotated[int, Field(ge=16, le=8192)]
    max_cpus: Annotated[int, Field(ge=1, le=4)]
    max_output_bytes: Annotated[int, Field(ge=1, le=33_554_432)]

    @model_validator(mode="after")
    def independent_artifact_inputs(self):
        if self.workspace_manifest_id == self.environment_id:
            raise ValueError("Workspace manifest and environment are separate registered artifacts")
        return self


_RUNNER_FIELDS = frozenset({
    "profile", "revision", "contract_sha256", "execution_adapter", "runtime_version", "image_digest",
    "workspace_manifest_id", "workspace_manifest_sha256", "environment_id", "environment_sha256",
    "output_schema_sha256", "max_seconds", "max_memory_mib", "max_disk_mib", "max_cpus", "max_output_bytes",
})


class ExecutionProfiles:
    """Use a scoped transaction and the connection assigned to the caller's service role."""

    @staticmethod
    def register(cursor, scope, spec: ProfileRegistration):
        if not isinstance(spec, ProfileRegistration):
            raise TypeError("A validated execution profile registration is required")
        cursor.execute("SELECT ar.register_execution_profile(%s,%s,%s::jsonb)",
                       (scope.workspace_id, scope.project_id, Jsonb(spec.model_dump(mode="json"))))
        return cursor.fetchone()[0]

    @staticmethod
    def register_object_candidate(cursor, scope, *, plan_id, plan_sha256, baseline_profile, baseline_revision,
                                  baseline_contract_sha256, candidate_profile, candidate_revision,
                                  retained_version_sha256, retained_artifact_id, artifact_reader, successor=False):
        """Register a draft for one exact retained candidate; never publish or approve.

        Use the control transaction. A separate authorized publisher must have
        stored the exact canonical manifest and its immutable ready artifact
        row. The scoped reader must independently verify that object version.
        The baseline policy must already be independently approved; only its
        source input and registry identity may differ in the candidate draft.
        Successors require the separate independently measured parent proof.
        """
        from ..api.object_storage import ObjectRef
        from ..experiments.workspace import ExperimentalWorkspace
        from ..kernel import Scope
        from .object_research_launch import OBJECT_RESEARCH_ADAPTER

        if (type(successor) is not bool or type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
                or any(type(x) is not UUID or not x.int for x in (plan_id, retained_artifact_id))
                or any(type(x) is not str or not fullmatch(r"[0-9a-f]{64}", x)
                       for x in (plan_sha256, baseline_contract_sha256, retained_version_sha256))
                or any(type(x) is not str or not fullmatch(r"[a-z][a-z0-9-]{0,62}", x)
                       for x in (baseline_profile, candidate_profile))
                or any(type(x) is not int or not 1 <= x <= 1_000_000
                       for x in (baseline_revision, candidate_revision))
                or (baseline_profile, baseline_revision) == (candidate_profile, candidate_revision)
                or not callable(getattr(artifact_reader, "copy_verified", None))):
            raise ValueError("Exact scoped candidate, plan, registry, and object reader pins are required.")

        baseline = ExecutionProfiles.resolve(cursor, scope, baseline_profile, baseline_revision)
        if (type(baseline) is not dict
                or (baseline.get("profile"), baseline.get("revision"), baseline.get("contract_sha256"))
                   != (baseline_profile, baseline_revision, baseline_contract_sha256)
                or baseline.get("execution_adapter") != OBJECT_RESEARCH_ADAPTER
                or baseline.get("evaluator_adapter") != "numeric-metrics"):
            raise PermissionError("An active independently approved compatible baseline template is required.")
        # PostgreSQL returns UUID columns embedded in JSON as strings.
        spec = ProfileRegistration.model_validate_json(json.dumps(
            {field: baseline[field] for field in ProfileRegistration.model_fields}, allow_nan=False))
        if spec.workspace_manifest_id == retained_artifact_id:
            raise ValueError("The candidate must have its own retained manifest artifact.")

        if successor:
            cursor.execute("SELECT to_regprocedure('ar.control_retained_successor_manifest"
                           "(uuid,uuid,uuid,text,text,uuid,text,integer,text)') IS NOT NULL")
            if cursor.fetchone() != (True,):
                raise PermissionError("Successor manifest registration is not available.")
            cursor.execute("SELECT ar.control_retained_successor_manifest(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                           (scope.workspace_id, scope.project_id, plan_id, plan_sha256, retained_version_sha256,
                            retained_artifact_id, baseline_profile, baseline_revision, baseline_contract_sha256))
            row = cursor.fetchone()
            rows = [row] if row and isinstance(row[0], dict) else []
        else:
            cursor.execute("""
                SELECT m.value FROM ar.research_runs r
                JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
                JOIN ar.restricted_auto_admissions a ON (a.workspace_id,a.project_id,a.plan_id)=
                    (r.workspace_id,r.project_id,r.plan_id)
                JOIN ar.jobs investigation ON (investigation.workspace_id,investigation.project_id,investigation.id)=
                    (r.workspace_id,r.project_id,r.investigation_job_id)
                JOIN ar.jobs criteria ON (criteria.workspace_id,criteria.project_id,criteria.id)=
                    (r.workspace_id,r.project_id,r.experiment_job_id)
                CROSS JOIN LATERAL jsonb_array_elements(CASE
                    WHEN jsonb_typeof(r.investigation_evidence->'experimental_workspaces')='array'
                    THEN r.investigation_evidence->'experimental_workspaces' END) m(value)
                WHERE (r.workspace_id,r.project_id,r.plan_id,r.plan_sha256)=(%s,%s,%s,%s)
                  AND i.plan_sha256=r.plan_sha256 AND (a.plan_sha256,a.deadline,a.approved_by)=
                      (r.plan_sha256,r.work_deadline,r.approved_by)
                  AND r.objective_review AND r.control_state='running' AND r.stage_limit=4
                  AND r.work_deadline>clock_timestamp()+interval '10 seconds'
                  AND i.plan->'generate_workspace'='true'::jsonb AND i.plan->'python_evaluation_draft'='true'::jsonb
                  AND i.plan->'require_objective_completeness'='true'::jsonb
                  AND investigation.job_type='repository_fixture_investigation' AND investigation.status='succeeded'
                  AND investigation.lease_owner IS NULL AND investigation.lease_until IS NULL
                  AND investigation.payload->'automatic_restricted_execution'='true'::jsonb
                  AND investigation.payload->>'model_execution'='local_development'
                  AND criteria.job_type='repository_fixture_experiment' AND criteria.status='succeeded'
                  AND criteria.lease_owner IS NULL AND criteria.lease_until IS NULL
                  AND r.investigation_evidence->>'review_kind'='live_objective_study'
                  AND r.investigation_evidence#>'{objective_completeness,version}'='1'::jsonb
                  AND jsonb_typeof(r.investigation_evidence#>'{proposal,python_evaluation_proposal}')='object'
                  AND m.value->>'version_sha256'=%s AND m.value->>'execution_status'='awaiting_isolated_runner'
                  AND octet_length(m.value::text) BETWEEN 2 AND 48000
                  AND NOT EXISTS (SELECT FROM ar.research_intakes n
                      WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(r.workspace_id,r.project_id,r.plan_id))
                  AND (SELECT count(*)=1 AND bool_and(
                             check_row.value->>'status'='ready_for_admission_review'
                             AND check_row.value->>'specialist_id'=m.value->>'specialist_id')
                       FROM jsonb_array_elements(CASE
                            WHEN jsonb_typeof(r.investigation_evidence#>'{objective_completeness,workspaces}')='array'
                            THEN r.investigation_evidence#>'{objective_completeness,workspaces}' END) check_row(value)
                       WHERE check_row.value->>'workspace_version_sha256'=m.value->>'version_sha256')
                LIMIT 2 FOR SHARE OF r
            """, (scope.workspace_id, scope.project_id, plan_id, plan_sha256, retained_version_sha256))
            rows = cursor.fetchall()
        if len(rows) != 1 or type(rows[0][0]) is not dict:
            raise PermissionError("The active exact plan has no single reviewed retained candidate.")
        manifest = rows[0][0]
        if successor and (not isinstance(manifest.get("parent_sha256"), str)
                          or not fullmatch(r"[0-9a-f]{64}", manifest["parent_sha256"])):
            raise PermissionError("The successor has no exact retained parent.")
        ExperimentalWorkspace.verify_manifest(manifest, expected_version=retained_version_sha256)
        payload = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        payload_sha = sha256(payload).hexdigest()
        if len(payload) > 48_000 or payload_sha == spec.workspace_manifest_sha256:
            raise ValueError("The retained manifest exceeds limits or repeats the baseline.")

        cursor.execute("""
            SELECT bucket,object_key,object_version,sha256,size_bytes FROM ar.artifacts
            WHERE (workspace_id,project_id,id,sha256,size_bytes)=(%s,%s,%s,%s,%s)
              AND kind='execution_manifest' AND status='ready' AND media_type='application/json'
              AND (retention_until IS NULL OR retention_until>clock_timestamp())
        """, (scope.workspace_id, scope.project_id, retained_artifact_id, payload_sha, len(payload)))
        row = cursor.fetchone()
        if row is None:
            raise PermissionError("No matching immutable retained workspace artifact has been published.")
        ref = ObjectRef(*row)
        if (ref.bucket not in {"ar-sources", "ar-artifacts"} or type(ref.key) is not str
                or not ref.key.startswith(f"{scope.workspace_id}/{scope.project_id}/")
                or ref.key.endswith("/") or any(segment in ("", ".", "..") for segment in ref.key.split("/"))
                or type(ref.version_id) is not str or not ref.version_id or ref.version_id == "null"
                or (ref.sha256, ref.size_bytes) != (payload_sha, len(payload))):
            raise PermissionError("The retained workspace has no approved exact scoped object location.")
        with BytesIO() as destination:
            artifact_reader.copy_verified(ref, destination, max_bytes=len(payload))
            if destination.getvalue() != payload:
                raise PermissionError("The retained object bytes do not match the reviewed manifest.")
        if ExecutionProfiles.resolve(cursor, scope, baseline_profile, baseline_revision) != baseline:
            raise PermissionError("The independent baseline approval changed during retained object verification.")
        draft = ProfileRegistration(**(spec.model_dump() | {"profile": candidate_profile, "revision": candidate_revision,
                                     "workspace_manifest_id": retained_artifact_id, "workspace_manifest_sha256": payload_sha}))
        return ExecutionProfiles.register(cursor, scope, draft)


    @staticmethod
    def read_registered(cursor, scope, profile, revision):
        """Read draft or previously approved metadata for independent evaluator review."""
        cursor.execute("SELECT ar.read_registered_execution_profile(%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, profile, revision))
        return cursor.fetchone()[0]

    @staticmethod
    def approve(cursor, scope, profile, revision, contract_sha256):
        cursor.execute("SELECT ar.approve_execution_profile(%s,%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, profile, revision, contract_sha256))
        return bool(cursor.fetchone()[0])

    @staticmethod
    def revoke(cursor, scope, profile, revision, contract_sha256, reason_code):
        cursor.execute("SELECT ar.revoke_execution_profile(%s,%s,%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, profile, revision, contract_sha256, reason_code))
        return bool(cursor.fetchone()[0])

    @staticmethod
    def resolve(cursor, scope, profile, revision):
        cursor.execute("SELECT ar.approved_execution_profile(%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, profile, revision))
        return cursor.fetchone()[0]

    @staticmethod
    def resolve_runner(cursor, scope, profile, revision):
        cursor.execute("SELECT ar.approved_runner_profile(%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, profile, revision))
        resolved = cursor.fetchone()[0]
        if resolved is not None and (not isinstance(resolved, dict) or set(resolved) != _RUNNER_FIELDS):
            raise PermissionError("Runner profile has missing or unapproved fields")
        return resolved
