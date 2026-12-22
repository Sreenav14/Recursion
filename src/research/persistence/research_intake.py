"""Immutable scoped source registration and research-plan proposals."""

import json
from contextlib import contextmanager
from typing import NamedTuple
from uuid import NAMESPACE_URL, UUID, uuid5

from ..api.object_storage import ObjectRef, ObjectStorageError, baseline_source_metadata_eligible, sha256_hex
from ..experiments.research_environment import ExecutionBudget, ResearchResourceBudget
from ..evaluation.repository_fixtures import DEFAULT_FIXTURE, FIXTURES
from ..kernel import Problem, fingerprint
from ..kernel.research_contracts import (
    ExperimentalExecutionScope, PlannedGeneratedReference, PlannedPythonReferenceBaseline, PlannedScalarReference,
    RepositorySnapshot, RepositoryUpload, ResearchIntake, ResearchPlan, ResearchSource, SourcePath,
)
from ..knowledge.repository_analysis import propose_scope
from ..knowledge.repository_snapshot import InvalidRepository, inspect_zip, read_source_entry
from ..orchestration.repository_review import adopt_test_scope
from ..orchestration.objective_plan import (OBJECTIVE_METHODS, legacy_keyword_method, objective_plan,
                                            python_scope_conflicts, resolve_method, reviewed_python_draft)
from .staged_assets import StagedAssets
from .jobs import PostgresJobs
from .research_memory import research_memory


def _pin_python_reference_baseline(cursor, scope, artifact_id):
    cursor.execute("""
        SELECT bucket, object_key, object_version, sha256, size_bytes FROM ar.artifacts
        WHERE (workspace_id,project_id,id)=(%s,%s,%s)
          AND bucket='ar-artifacts' AND kind='manual_evidence'
          AND media_type='application/json' AND status='ready' AND size_bytes BETWEEN 2 AND 48000
          AND (retention_until IS NULL OR retention_until>clock_timestamp())
    """, (scope.workspace_id, scope.project_id, artifact_id))
    row = cursor.fetchone()
    ref = ObjectRef(*row) if row else None
    if ref is None or not baseline_source_metadata_eligible(scope.workspace_id, scope.project_id, ref, "application/json"):
        raise Problem(404, "REFERENCE_BASELINE_UNAVAILABLE", "Not Found",
                      "The exact versioned reference workspace is not available in this project.")
    return PlannedPythonReferenceBaseline(artifact_id=artifact_id, object_version=ref.version_id,
                                          artifact_sha256=ref.sha256, size_bytes=ref.size_bytes)


def _trusted_scalar_reference(cursor, scope, selected, metric):
    if selected is None or metric not in ("mae", "rmse"):
        return None
    cursor.execute("SELECT to_regprocedure('ar.scalar_reference_attestation(uuid,uuid,uuid,uuid,text)') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return None
    cursor.execute("SELECT ar.scalar_reference_attestation(%s,%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, UUID(selected["dataset_id"]),
                    UUID(selected["version_id"]), selected["manifest_sha256"]))
    row = cursor.fetchone()
    if not row or type(row[0]) is not dict:
        return None
    receipt = row[0]
    try:
        return PlannedScalarReference.model_validate({
            **{key: receipt[key] for key in ("format", "feature_sha256", "training_sha256",
                                             "training_count", "development_count")},
            **receipt[metric], "metric": metric,
        })
    except (KeyError, TypeError, ValueError):
        return None


class GeneratedReferenceSelection(NamedTuple):
    reference: PlannedGeneratedReference
    dataset_bytes: int
    max_candidates: int


def _trusted_generated_reference(cursor, scope, selected, metric, *, method, period, source_store):
    """Propose a comparator using only an exact, scoped importer's public feature object."""
    if source_store is None:
        return None
    from ..evaluation.reference_manifests import propose_development_reference
    from ..evaluation.research_metrics import MAX_PUBLIC_INPUT_BYTES, _strict_json
    from ..evaluation.scalar_reference_proposal import scalar_reference_feature_schema
    from .python_evaluation_packages import NumericDevelopmentFeatureReceipt

    cursor.execute("SELECT to_regprocedure('ar.plan_development_feature_receipt(uuid,uuid,uuid,uuid,text)') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return None
    dataset_id, version_id = UUID(selected["dataset_id"]), UUID(selected["version_id"])
    cursor.execute("SELECT ar.plan_development_feature_receipt(%s,%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, dataset_id, version_id, selected["manifest_sha256"]))
    row = cursor.fetchone()
    if not row or row[0] is None:
        return None
    try:
        receipt = NumericDevelopmentFeatureReceipt.model_validate(row[0])
        key = f"research-features/{scope.workspace_id}/{scope.project_id}/{dataset_id}/{version_id}/{receipt.sha256}"
        if (receipt.key != key or receipt.media_type != "application/json" or not receipt.version_id.isprintable()
                or receipt.version_id.strip() != receipt.version_id or receipt.version_id.casefold() == "null"
                or receipt.size_bytes > MAX_PUBLIC_INPUT_BYTES):
            return None
        feature = source_store.read(ObjectRef(receipt.bucket, key, receipt.version_id, receipt.sha256, receipt.size_bytes))
        if type(feature) is not bytes or len(feature) != receipt.size_bytes or sha256_hex(feature) != receipt.sha256:
            return None
        document = _strict_json(feature.decode("ascii"))
        if type(document) is not dict:
            return None
        schema = (document.get("schema") if metric.k is not None
                  else scalar_reference_feature_schema(fingerprint(document["training"])))
        if type(schema) is not dict or fingerprint(schema) != receipt.schema_sha256:
            return None
        manifest = propose_development_reference(feature_bytes=feature, feature_schema=schema,
                                                 feature_sha256=receipt.sha256, metric=metric,
                                                 method=method, period=period)
        reference = PlannedGeneratedReference(
            method=manifest.method, metric=manifest.metric, k=manifest.k, period=manifest.period,
            feature_sha256=manifest.feature_sha256, training_sha256=manifest.training_sha256,
            workspace_version_sha256=manifest.workspace_version_sha256, manifest_sha256=manifest.manifest_sha256,
            schema_sha256=receipt.schema_sha256,
        )
        breadth = max(len(item["candidate_ids"]) for item in document["development"]) if metric.k is not None else 1
    except (KeyError, TypeError, ValueError, ObjectStorageError):
        return None
    return GeneratedReferenceSelection(reference, receipt.size_bytes, breadth)


def _suggest_reference_setup_resources(cursor, scope, selected, generated=None):
    """Propose existing small native ceilings, never an authorization or a fallback."""
    from ..evaluation.development_inputs import MAX_BUNDLE_BYTES
    from .python_evaluation_packages import NumericDevelopmentFeatureReceipt, _pinned_development_split
    split = _pinned_development_split(cursor, scope, selected)
    if split is None:
        return None
    cursor.execute("""
        SELECT query_count FROM ar.benchmark_splits
        WHERE (workspace_id,project_id,id,split_sha256)=(%s,%s,%s,%s) AND split='development'
    """, (scope.workspace_id, scope.project_id, *split))
    row = cursor.fetchone()
    if not row or type(row[0]) is not int or not 1 <= row[0] <= 1000:
        return None
    native = ExecutionBudget()
    cursor.execute("SELECT to_regprocedure('ar.plan_development_feature_receipt(uuid,uuid,uuid,uuid,text)') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return None
    dataset_id, version = UUID(selected["dataset_id"]), UUID(selected["version_id"])
    cursor.execute("SELECT ar.plan_development_feature_receipt(%s,%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, dataset_id, version, selected["manifest_sha256"]))
    feature = cursor.fetchone()
    try:
        receipt = NumericDevelopmentFeatureReceipt.model_validate(feature[0] if feature else None)
    except ValueError:
        return None
    if (receipt.key != f"research-features/{scope.workspace_id}/{scope.project_id}/"
                       f"{dataset_id}/{version}/{receipt.sha256}"
            or not receipt.version_id.isprintable() or receipt.version_id.casefold() == "null"
            or receipt.size_bytes > MAX_BUNDLE_BYTES
            or (generated is not None and generated.dataset_bytes != receipt.size_bytes)):
        return None
    # Reserve ordinary scalar JSON (one finite bounded float plus separator
    # per case, allowing up to 32 bytes per token). The runner still enforces
    # bytes, and the independent evaluator verifies case count and values.
    ranking = generated is not None and generated.reference.k is not None
    prediction_bytes = native.max_file_bytes if ranking else max(native.max_capture_bytes, 2 + 32 * row[0])
    file_bytes = max(native.max_file_bytes, receipt.size_bytes)
    if prediction_bytes > file_bytes or receipt.size_bytes + prediction_bytes > native.overlay_bytes:
        return None
    return ResearchResourceBudget(
        vcpus=native.vcpus, memory_bytes=native.memory_bytes, overlay_bytes=native.overlay_bytes,
        wall_seconds=native.wall_seconds, command_seconds=native.command_seconds, cpu_seconds=native.cpu_seconds,
        address_space_bytes=native.address_space_bytes, open_files=native.open_files, processes=native.processes,
        max_file_bytes=file_bytes, max_dataset_bytes=receipt.size_bytes,
        max_prediction_bytes=prediction_bytes, max_artifact_bytes=0, max_artifacts=0,
        artifact_retention_seconds=0, max_log_bytes=native.max_capture_bytes,
        max_evaluation_samples=row[0], max_candidates_per_sample=generated.max_candidates if generated else 1,
        max_evaluation_bytes=native.max_file_bytes,
    )


def experiment_setup_refresh_available(plan, *, allow_replay=False):
    """Re-derive only the lane missed by an older server; this grants no approval."""
    if (plan.objective_understanding is None or plan.objective_review_pending
            or plan.requested_domain != "auto" or plan.fixture_sha256 or plan.linked_campaign_id
            or plan.budget_authorization is not None or plan.prior_evidence is not None
            or (plan.superseded_by_id and not allow_replay)
            or plan.experimental_execution_scope is None
            or plan.experimental_execution_scope.mode != "investigation_only"
            or plan.experimental_execution_scope.requirement != "not_requested"):
        return False
    return reviewed_python_draft(ResearchIntake(
        objective=plan.objective, domain="auto", objective_understanding=plan.objective_understanding,
        snapshot_id=plan.snapshot_id, constraints=plan.constraints, external_references=plan.external_references,
        decision_benchmark=plan.decision_benchmark,
        restricted_contract_id=plan.restricted_contract.id if plan.restricted_contract else None,
        python_evaluation_draft=plan.python_evaluation_draft, experiment_required=plan.experiment_required,
        generate_workspace=plan.generate_workspace, require_objective_completeness=plan.require_objective_completeness,
        work_limits=plan.work_limits,
    ))


class PostgresResearchIntake:
    def __init__(self, authorize, connect=None, *, source_store=None):
        self._authorize = authorize
        self._connect = connect
        self._source_store = source_store

    @contextmanager
    def _project(self, scope, who, *, write=False, lock_project=True):
        with self._authorize(scope.workspace_id, who, write=write) as authorized:
            if authorized is None:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Project not found.")
            cursor, actor = authorized
            lock = " FOR UPDATE" if write and lock_project else ""
            try:
                cursor.execute("SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s)" + lock,
                               (scope.workspace_id, scope.project_id))
            except Exception as exc:
                if not lock or getattr(exc, "sqlstate", None) != "55P03":
                    raise
                raise Problem(503, "PROJECT_TEMPORARILY_BUSY", "Project temporarily busy",
                              "Another operation is updating this project. Try again shortly.") from None
            row = cursor.fetchone()
            if row is None or row[0] not in ("active", "archived"):
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Project not found.")
            if write and row[0] != "active":
                raise Problem(409, "PROJECT_ARCHIVED", "Conflict", "The project is archived.")
            yield cursor, actor

    @staticmethod
    def _snapshot_view(snapshot_id, digest, analysis):
        return RepositorySnapshot(
            id=snapshot_id, archive_sha256=digest, manifest_sha256=analysis["manifest_sha256"],
            file_count=len(analysis["files"]), analyzed_files=sum("python" in record for record in analysis["files"]),
        )

    def ingest(self, scope, who, objects, archive):
        scoped = (scope.workspace_id, scope.project_id)
        digest = sha256_hex(archive)
        snapshot_id = uuid5(NAMESPACE_URL, f"recursion:repository:{scope.workspace_id}:{scope.project_id}:{digest}")
        bucket, key = "ar-artifacts", f"{scoped[0]}/{scoped[1]}/repository/{digest}"
        with self._project(scope, who, write=True) as (cursor, _):
            cursor.execute("""
                SELECT analysis FROM ar.repository_snapshots
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (*scoped, snapshot_id))
            if (previous := cursor.fetchone()) is not None:
                return self._snapshot_view(snapshot_id, digest, previous[0])

        analysis = inspect_zip(archive)

        @contextmanager
        def staging_transaction():
            with self._project(scope, who, write=True) as (cursor, _):
                yield cursor

        staged = StagedAssets(staging_transaction, scope)
        staged.begin(bucket, key)
        with self._project(scope, who, write=True) as (cursor, actor):
            cursor.execute("""SELECT analysis FROM ar.repository_snapshots
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)""", (*scoped, snapshot_id))
            if (previous := cursor.fetchone()) is not None:
                return self._snapshot_view(snapshot_id, digest, previous[0])
            version = self._archive_version(cursor, scoped, bucket, key, objects, archive)
            if objects.read(ObjectRef(bucket, key, version, digest, len(archive))) != archive:
                raise ObjectStorageError("The versioned archive failed verification.")
            cursor.execute("""
                INSERT INTO ar.repository_snapshots
                    (workspace_id, project_id, id, created_by, archive_sha256, archive_size, object_key,
                     object_version, manifest_sha256, analysis)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (workspace_id, project_id, id) DO NOTHING
            """, (*scoped, snapshot_id, actor, digest, len(archive), key, version,
                  analysis["manifest_sha256"], json.dumps(analysis)))
            cursor.execute("""
                SELECT object_version, analysis FROM ar.repository_snapshots
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (*scoped, snapshot_id))
            saved_version, saved_analysis = cursor.fetchone()
            if saved_version != version:
                raise ObjectStorageError("The archive operation resolved to a different object version.")
            staged.registered(cursor, bucket, key, version)
        return self._snapshot_view(snapshot_id, digest, saved_analysis)

    def create(self, scope, who, body, key, *, require_python_plan_review=False):
        return self._save_plan(scope, who, body, key, require_python_plan_review=require_python_plan_review)

    def objective_preview_actor(self, scope, who, *, require_owner=False, lock_project=True):
        # The capability probe is advisory; require an active project and write authorization
        # without taking the dispatch path's project row lock.
        with self._project(scope, who, write=True, lock_project=lock_project) as (cursor, actor):
            if require_owner:
                cursor.execute("SELECT role FROM ar.memberships WHERE (workspace_id, user_id) = (%s, %s)",
                               (scope.workspace_id, actor))
                if cursor.fetchone() != ("owner",):
                    raise Problem(403, "OBJECTIVE_PREVIEW_OWNER_REQUIRED", "Forbidden",
                                  "Only the workspace owner can use the metered interpretation approval.")
            return actor

    @staticmethod
    def _study_attachments(cursor, scope, body):
        ids = scope.workspace_id, scope.project_id
        metadata = {"contents_included": False}
        if body.source_version_ids:
            cursor.execute("""
                SELECT v.id, s.name FROM ar.source_versions v
                JOIN ar.sources s ON (s.workspace_id,s.project_id,s.id)=(v.workspace_id,v.project_id,v.source_id)
                JOIN ar.artifacts a ON (a.workspace_id,a.project_id,a.id)=(v.workspace_id,v.project_id,v.parsed_artifact_id)
                WHERE (v.workspace_id,v.project_id)=(%s,%s) AND v.id=ANY(%s::uuid[])
                  AND s.status='active' AND v.status='ready' AND a.status='ready'
            """, (*ids, body.source_version_ids))
            names = dict(cursor.fetchall())
            if set(names) != set(body.source_version_ids):
                raise Problem(404, "DOCUMENT_NOT_AVAILABLE", "Not Found", "Choose active documents from this project.")
            metadata["documents"] = [names[v][:120] for v in body.source_version_ids]
        if body.repo_context_id:
            cursor.execute("SELECT analysis FROM ar.repository_snapshots WHERE (workspace_id,project_id,id)=(%s,%s,%s)",
                           (*ids, body.repo_context_id))
            if not (row := cursor.fetchone()):
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Repository attachment not found.")
            files = row[0]["files"]
            metadata["repository"] = {"file_count": len(files), "paths": [f["path"][:120] for f in files[:12]]}
        return metadata

    def preview_study_attachments(self, scope, who, body):
        with self._project(scope, who) as (cursor, _):
            metadata = self._study_attachments(cursor, scope, body)
            if body.dataset_version_id:
                cursor.execute("""
                    SELECT d.name, d.id, v.manifest_sha256 FROM ar.dataset_versions v JOIN ar.datasets d
                      ON (d.workspace_id,d.project_id,d.id)=(v.workspace_id,v.project_id,v.dataset_id)
                    WHERE (v.workspace_id,v.project_id,v.id)=(%s,%s,%s)
                        AND v.status='frozen' AND v.corpus_version_id IS NULL
                """, (scope.workspace_id, scope.project_id, body.dataset_version_id))
                if not (row := cursor.fetchone()):
                    raise Problem(404, "DATASET_VERSION_NOT_AVAILABLE", "Not Found", "Choose a frozen development dataset.")
                metadata["development_dataset"] = row[0][:120]
                # Reuse the exact frozen scalar attestation. The preview only
                # needs the presence of a binding, not its pin or comparator.
                selected = {"dataset_id": str(row[1]), "version_id": str(body.dataset_version_id),
                            "manifest_sha256": row[2]}
                if _trusted_scalar_reference(cursor, scope, selected, "mae") is not None:
                    metadata["frozen_development_binding"] = True
            if body.reference_baseline_artifact_id is not None:
                _pin_python_reference_baseline(cursor, scope, body.reference_baseline_artifact_id)
                metadata["selected_reference_present"] = True
            return metadata

    def preview_attachment_metadata(self, scope, who, snapshot_id):
        if snapshot_id is None:
            return None
        with self._project(scope, who) as (cursor, _):
            cursor.execute("""
                SELECT jsonb_array_length(analysis->'files')
                FROM ar.repository_snapshots WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (scope.workspace_id, scope.project_id, snapshot_id))
            row = cursor.fetchone()
            if row is None:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Repository attachment not found.")
            return {"kind": "repository_snapshot", "file_count": row[0], "contents_included": False}

    def verify_free_objective_preview(self, scope, who, route):
        from ..intelligence.provider_approval import require_verified_zero_rate

        with self._project(scope, who, write=True) as (cursor, _):
            require_verified_zero_rate(
                cursor, account=route.provider, route=route.route_id, model=route.model, feature=route.feature,
                pricing_version=route.rate_card_version, expires_at=route.expires_at,
                data_policy_ref=route.data_policy_ref, eligibility_ref=route.capability_evidence_ref,
                approved_contract={"objective_research": True},
            )

    def memory(self, scope, who):
        with self._project(scope, who) as (cursor, _):
            return research_memory(cursor, scope)

    def queue_upload(self, scope, who, objects, archive):
        scoped = (scope.workspace_id, scope.project_id)
        digest = sha256_hex(archive)
        snapshot = uuid5(NAMESPACE_URL, f"recursion:repository:{scoped[0]}:{scoped[1]}:{digest}")
        bucket, key = "ar-artifacts", f"{scoped[0]}/{scoped[1]}/repository/{digest}"
        operation = f"repository-intake:{digest}"
        queue = PostgresJobs(self._connect, scope)

        @contextmanager
        def stage_transaction():
            with self._project(scope, who, write=True) as (cursor, _):
                yield cursor

        staged = StagedAssets(stage_transaction, scope)
        staged.begin(bucket, key)
        with self._project(scope, who, write=True) as (cursor, actor):
            cursor.execute("SELECT analysis FROM ar.repository_snapshots WHERE (workspace_id, project_id, id) = (%s, %s, %s)",
                           (*scoped, snapshot))
            if (existing := cursor.fetchone()) is not None:
                return RepositoryUpload(status="succeeded", snapshot=self._snapshot_view(snapshot, digest, existing[0]))
            cursor.execute("SELECT id FROM ar.jobs WHERE (workspace_id, project_id, operation_key) = (%s, %s, %s)",
                           (*scoped, operation))
            if (prior := cursor.fetchone()) is not None:
                return self._upload_view(cursor, queue._get(cursor, prior[0]), scoped)
            version = self._archive_version(cursor, scoped, bucket, key, objects, archive)
            staged.registered(cursor, bucket, key, version)
            job = queue._enqueue(cursor, operation, "repository_intake", {
                "snapshot_id": str(snapshot), "archive_sha256": digest, "size": len(archive),
                "version": version, "created_by": str(actor),
            })
            return self._upload_view(cursor, job, scoped)

    @staticmethod
    def _archive_version(cursor, scoped, bucket, key, objects, archive):
        cursor.execute("""
            SELECT object_version FROM ar.staged_assets
            WHERE (workspace_id, project_id, bucket, object_key) = (%s, %s, %s, %s)
                AND state IN ('staging', 'registered') FOR UPDATE
        """, (*scoped, bucket, key))
        reserved = cursor.fetchone()
        if reserved is None:
            raise ObjectStorageError("The source upload could not be staged.")
        version = reserved[0] or objects.put(bucket, key, archive)
        if not version or version == "null":
            raise ObjectStorageError("The archive write did not return an exact version.")
        return version

    def upload_status(self, scope, who, job_id):
        with self._project(scope, who) as (cursor, _):
            try:
                job = PostgresJobs(self._connect, scope)._get(cursor, job_id)
            except KeyError:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Repository upload not found.") from None
            return self._upload_view(cursor, job, (scope.workspace_id, scope.project_id))

    def _upload_view(self, cursor, job, scoped):
        if job.job_type != "repository_intake":
            raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Repository upload not found.")
        snapshot = None
        if job.status == "succeeded":
            snapshot_id = UUID(job.payload["snapshot_id"])
            cursor.execute("SELECT analysis FROM ar.repository_snapshots WHERE (workspace_id, project_id, id) = (%s, %s, %s)",
                           (*scoped, snapshot_id))
            record = cursor.fetchone()
            if record is None:
                raise ObjectStorageError("The registered repository snapshot is unavailable.")
            snapshot = self._snapshot_view(snapshot_id, job.payload["archive_sha256"], record[0])
        return RepositoryUpload(id=job.id, status=job.status, snapshot=snapshot,
                                error=job.last_error_code if job.status == "failed" else None)

    @staticmethod
    def _unstarted_plan(cursor, scope, plan_id):
        cursor.execute("""
            SELECT NOT EXISTS (SELECT FROM ar.research_runs WHERE (workspace_id,project_id,plan_id)=(%s,%s,%s))
        """, (scope.workspace_id, scope.project_id, plan_id))
        return cursor.fetchone() == (True,)

    @classmethod
    def _refresh_resource_proposal(cls, cursor, scope, plan):
        """Use immutable scalar feature receipts; never amend an existing grant."""
        if (not plan.inferred_python_draft or not plan.development_dataset
                or plan.budget_authorization is not None or plan.prior_evidence is not None
                or plan.linked_campaign_id or plan.objective_review_pending
                or not cls._unstarted_plan(cursor, scope, plan.id)):
            return None
        from .python_plan_review import read_authorization

        authorization = read_authorization(cursor, (scope.workspace_id, scope.project_id, plan.id), plan.plan_sha256)
        if authorization is not None and authorization[3] != "revoked":
            return None
        selected = plan.development_dataset.model_dump(mode="json")
        saved = plan.python_execution_resources
        if not plan.python_scalar_reference or not saved:
            # Recover only an unstarted, pending draft with neither pin. Its
            # signed objective and exact imported data, not user-supplied
            # resource overrides, must independently yield a scalar recipe.
            if (plan.python_scalar_reference is not None or saved is not None
                    or plan.python_reference_baseline is not None or plan.python_generated_reference is not None
                    or plan.objective_understanding is None or authorization is not None):
                return None
            from ..evaluation.baseline_intent import requires_selected_reference
            from .python_evaluation_packages import infer_plan_development_metric
            from .python_plan_review import read_review

            review = read_review(cursor, (scope.workspace_id, scope.project_id, plan.id), plan.plan_sha256)
            answers = plan.objective_understanding.clarification_answers
            if review is None or review.status != "pending" or requires_selected_reference(
                    plan.objective, answers, plan.constraints):
                return None
            metric, _ = infer_plan_development_metric(
                cursor, scope, plan.objective, selected, clarification_answers=answers)
            if metric is None or metric.k is not None or not _trusted_scalar_reference(cursor, scope, selected, metric.metric):
                return None
            proposed = _suggest_reference_setup_resources(cursor, scope, selected)
            return (proposed if proposed is not None and plan.work_limits is not None
                    and proposed.wall_seconds <= plan.work_limits.max_elapsed_seconds else None)

        proposal = _suggest_reference_setup_resources(cursor, scope, selected)
        if proposal is None or proposal.max_dataset_bytes <= min(saved.max_dataset_bytes, saved.max_file_bytes):
            return None
        from dataclasses import asdict

        updated = asdict(saved) | {
            field: max(getattr(saved, field), getattr(proposal, field))
            for field in ("max_dataset_bytes", "max_file_bytes", "max_prediction_bytes")
        }
        if updated["max_dataset_bytes"] + updated["max_prediction_bytes"] > saved.overlay_bytes:
            return None
        return ResearchResourceBudget(**updated)

    def can_refresh_experiment_setup(self, scope, who, plan):
        if plan.superseded_by_id:
            return False
        if not experiment_setup_refresh_available(plan) and not plan.inferred_python_draft:
            return False
        with self._project(scope, who) as (cursor, _):
            return ((experiment_setup_refresh_available(plan) and self._unstarted_plan(cursor, scope, plan.id))
                    or self._refresh_resource_proposal(cursor, scope, plan) is not None)

    def revise(self, scope, who, plan_id, revision, key, *, objective_understanding=None, verify_objective_review=None,
               dataset_setup=False):
        previous = self.read(scope, who, plan_id)
        if previous.plan_sha256 != revision.plan_sha256:
            raise Problem(409, "PLAN_CHANGED", "Conflict", "Review the current plan before revising it.")
        prior_documents = getattr(previous, "source_version_ids", [])
        documents = revision.source_version_ids
        changing_documents = documents is not None and documents != prior_documents
        if documents is not None and (not previous.objective_review_pending
                or len(set(documents)) != len(documents) or not set(documents).issubset(prior_documents)
                or revision.budget_authorization is not None or verify_objective_review is not None
                or revision.clear_python_evaluation or revision.adopt_specialist_scope):
            raise Problem(422, "RESEARCH_DOCUMENT_REVISION_INVALID", "Cannot change draft documents",
                          "Only remove documents already attached to this pending objective, without a new approval or interpretation.")
        clear_python = revision.clear_python_evaluation
        if clear_python and (not previous.objective_review_pending or not previous.python_evaluation_draft
                or previous.inferred_python_draft or verify_objective_review is not None or dataset_setup
                or revision.adopt_specialist_scope or revision.generate_workspace is True
                or revision.require_objective_completeness is True or revision.budget_authorization is not None
                or revision.dataset_version_id is not None or revision.reference_baseline_artifact_id is not None
                or revision.python_execution_resources is not None):
            raise Problem(422, "PYTHON_EVALUATION_CLEAR_INVALID", "Cannot clear Python evaluation",
                          "Clear only an explicitly selected Python evaluation on a pending objective, without adding execution inputs or approval.")
        snapshot_id = revision.snapshot_id or previous.snapshot_id
        work_limits = revision.work_limits or previous.work_limits
        generate_workspace = previous.generate_workspace if revision.generate_workspace is None else revision.generate_workspace
        require_completeness = (previous.require_objective_completeness if revision.require_objective_completeness is None
                                else revision.require_objective_completeness)
        references = list(dict.fromkeys([*previous.external_references, *revision.external_references]))
        constraints = list(dict.fromkeys([*previous.constraints, *revision.constraints]))
        if len(references) > 12 or len(constraints) > 12:
            raise Problem(422, "RESEARCH_GUIDANCE_LIMIT", "Validation Failed", "A plan can contain up to twelve references and twelve constraints.")
        previous_dataset = previous.development_dataset.version_id if previous.development_dataset else None
        dataset_id = revision.dataset_version_id or previous_dataset
        same_inputs = (previous.objective == revision.objective and previous.snapshot_id == snapshot_id
                       and dataset_id == previous_dataset)
        prior_reference_id = previous.python_reference_baseline.artifact_id if previous.python_reference_baseline else None
        reference_id = (revision.reference_baseline_artifact_id if "reference_baseline_artifact_id" in revision.model_fields_set
                        else prior_reference_id if same_inputs else None)
        resources = (revision.python_execution_resources if "python_execution_resources" in revision.model_fields_set
                     else previous.python_execution_resources if same_inputs else None)
        if revision.adopt_specialist_scope and (not same_inputs or snapshot_id is None):
            raise Problem(422, "SPECIALIST_SCOPE_INPUTS_CHANGED", "Validation Failed",
                          "Use the same objective and snapshot when adopting discovered tests.")
        refresh_setup = False
        refresh_resources = False
        if (same_inputs and not changing_documents and not clear_python and verify_objective_review is None and not revision.adopt_specialist_scope and work_limits == previous.work_limits
            and references == previous.external_references and constraints == previous.constraints
            and generate_workspace == previous.generate_workspace
            and require_completeness == previous.require_objective_completeness and reference_id == prior_reference_id
            and resources == previous.python_execution_resources):
            refresh_setup = (revision.budget_authorization is None
                             and experiment_setup_refresh_available(previous, allow_replay=True))
            if (not refresh_setup and previous.inferred_python_draft and revision.budget_authorization is None
                    and "python_execution_resources" not in revision.model_fields_set):
                with self._project(scope, who) as (cursor, _):
                    updated = self._refresh_resource_proposal(cursor, scope, previous)
                if updated is not None:
                    resources = updated
                    refresh_setup = refresh_resources = True
            if not refresh_setup:
                raise Problem(422, "RESEARCH_PLAN_UNCHANGED", "Validation Failed",
                              "Change the objective, attached resources, work limits or guidance.")
        domain = previous.requested_domain or previous.domain
        if domain == "repository" and snapshot_id is None:
            domain = "auto"
        same_objective_inputs = (previous.objective == revision.objective and previous.snapshot_id == snapshot_id
                                 and references == previous.external_references and constraints == previous.constraints
                                 and previous.generate_workspace == generate_workspace and not changing_documents)
        # Inferred execution is a property of the reviewed objective, not a
        # permanent user preference. Do not carry it or its inputs into a new
        # objective or changed guidance. Resource-only revisions keep the lane.
        reset_inferred = getattr(previous, "inferred_python_draft", False) and (
            not same_objective_inputs or (verify_objective_review is not None
                                         and objective_understanding != previous.objective_understanding))
        if reset_inferred:
            same_objective_inputs = False
            generate_workspace = revision.generate_workspace is True
            require_completeness = revision.require_objective_completeness is True
            dataset_id = revision.dataset_version_id
            reference_id = revision.reference_baseline_artifact_id
            resources = revision.python_execution_resources
        if clear_python:
            same_objective_inputs = False
            domain = "repository" if snapshot_id is not None else "auto"
            generate_workspace = require_completeness = False
            dataset_id = reference_id = resources = None
        clear_execution = clear_python or reset_inferred
        understood = (objective_understanding if verify_objective_review is not None else
                      previous.objective_understanding if same_objective_inputs else None)
        body = ResearchIntake(objective=revision.objective, domain=domain, objective_understanding=understood,
                              reference_baseline_artifact_id=reference_id, python_execution_resources=resources,
                              dataset_version_id=dataset_id,
                              snapshot_id=snapshot_id, work_limits=work_limits,
                              source_version_ids=prior_documents if documents is None else documents,
                              repo_context_id=getattr(previous, "repo_context_id", None),
                              external_references=references,
                              constraints=constraints,
                              decision_benchmark=None if clear_python else previous.decision_benchmark,
                              restricted_contract_id=(previous.restricted_contract.id
                                                      if previous.restricted_contract and not clear_python else None),
                              python_evaluation_draft=previous.python_evaluation_draft and not clear_execution,
                              experiment_required=previous.experiment_required and not clear_execution,
                              generate_workspace=generate_workspace,
                              require_objective_completeness=require_completeness,
                              attachments_note=previous.attachments_note,
                              budget_authorization=None if clear_python or changing_documents else revision.budget_authorization or previous.budget_authorization)
        if verify_objective_review is not None:
            verify_objective_review(body)
        return self._save_plan(scope, who, body, key, previous=previous,
                               objective_changed=not same_objective_inputs, dataset_setup=dataset_setup, refresh_setup=refresh_setup, refresh_resources=refresh_resources,
                               adopt_scope=revision.adopt_specialist_scope,
                               require_python_plan_review=previous.python_plan_review_required and not clear_execution,
                               clear_python_evaluation=clear_python, removing_draft_documents=changing_documents)

    @staticmethod
    def _check_revision(cursor, scope, previous):
        identity = (scope.workspace_id, scope.project_id, previous.id)
        require_current_plan(cursor, identity)
        cursor.execute("""
            SELECT EXISTS (SELECT 1 FROM ar.research_campaign_links
                WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s))
                OR EXISTS (SELECT 1 FROM ar.research_runs r
                WHERE (r.workspace_id, r.project_id, r.plan_id) = (%s, %s, %s)
                  AND ((r.analysis_sha256 IS NULL AND NOT r.objective_review) OR EXISTS (
                    SELECT 1 FROM ar.jobs j WHERE (j.workspace_id, j.project_id) = (r.workspace_id, r.project_id)
                      AND j.id IN (r.investigation_job_id, r.experiment_job_id, r.specialist_job_id,
                                   r.adaptive_job_id, r.confirmation_job_id)
                      AND j.status IN ('queued', 'running', 'reconciling')
                  )))
        """, (*identity, *identity))
        has_run = cursor.fetchone()[0]
        if previous.fixture_sha256 is not None or has_run:
            raise Problem(409, "RESEARCH_REVISION_UNAVAILABLE", "Conflict",
                          "Finish the active research run before revising it. Bundled and retrieval runs keep their original plans.")

    @staticmethod
    def _require_python_clear_owner(cursor, scope, actor):
        cursor.execute("SELECT role FROM ar.memberships WHERE (workspace_id,user_id)=(%s,%s)",
                       (scope.workspace_id, actor))
        if cursor.fetchone() != ("owner",):
            raise Problem(403, "PYTHON_EVALUATION_CLEAR_OWNER_REQUIRED", "Forbidden",
                          "Only the current workspace owner can clear Python evaluation.")

    @staticmethod
    def _check_python_clear_authority(cursor, scope, previous):
        from .python_plan_review import read_authorization, read_review

        identity = (scope.workspace_id, scope.project_id, previous.id)
        review = read_review(cursor, identity, previous.plan_sha256)
        authorization = read_authorization(cursor, identity, previous.plan_sha256)
        if review is not None or (authorization is not None and authorization[3] not in ("expired", "revoked")):
            raise Problem(409, "PYTHON_EVALUATION_CLEAR_AUTHORITY_EXISTS", "Python evaluation setup already requested",
                          "Clear Python before requesting independent review. A draft with a review request or active automatic-start authorization cannot be reset here.")

    @staticmethod
    def _replay_plan(cursor, identity, request_sha, legacy_request_sha=None):
        cursor.execute("""
            SELECT request_sha256, plan FROM ar.research_intakes WHERE (workspace_id, project_id, id) = (%s, %s, %s)
        """, identity)
        if (saved := cursor.fetchone()) is None:
            return None
        legacy_match = (legacy_request_sha is not None and saved[0] == legacy_request_sha
                        and "requested_domain" not in saved[1])
        if saved[0] != request_sha and not legacy_match:
            raise Problem(409, "IDEMPOTENCY_MISMATCH", "Conflict",
                          "The idempotency key belongs to a different research objective.")
        return ResearchPlan.model_validate_json(json.dumps(saved[1]))

    def _save_plan(self, scope, who, body, key, *, previous=None, adopt_scope=False,
                   require_python_plan_review=False, objective_changed=False, dataset_setup=False, refresh_setup=False,
                   refresh_resources=False, clear_python_evaluation=False, removing_draft_documents=False):
        review_pending = (body.objective_understanding is None and body.fixture is None and
                          (previous is None or previous.objective_review_pending or objective_changed))
        requested_limits = body.work_limits
        inferred_now = not review_pending and reviewed_python_draft(body)
        inferred_draft = inferred_now or (previous is not None and not objective_changed
            and getattr(previous, "inferred_python_draft", False) and body.python_evaluation_draft)
        if inferred_now:
            body = body.model_copy(update={"python_evaluation_draft": True, "experiment_required": True,
                                           "generate_workspace": True, "require_objective_completeness": True})
        if inferred_draft:
            require_python_plan_review = True
        scoped = (scope.workspace_id, scope.project_id)
        data_in = body.model_dump(mode="json", exclude={"fixture", "work_limits", "prior_plan_id", "restricted_contract_id", "dataset_version_id",
                                                                  "reference_baseline_artifact_id"},
                                  exclude_defaults=True)
        if body.restricted_contract_id:
            from ..evaluation.registered_decision_contract import LAB_WORKSPACE_ID, public_descriptor
            from ..kernel.research_contracts import ResearchWorkLimits

            if (str(scope.workspace_id) != LAB_WORKSPACE_ID or body.domain != "greenfield_engineering"
                    or body.snapshot_id or body.fixture or body.decision_benchmark or body.require_objective_completeness
                    or body.external_references or (body.work_limits and body.work_limits.max_elapsed_seconds > 900)):
                raise Problem(422, "REGISTERED_CONTRACT_SCOPE_INVALID", "Validation Failed",
                              "Use the registered contract on a repository-free lab objective with at most 15 minutes.")
            descriptor = public_descriptor()
            if descriptor["id"] != body.restricted_contract_id:
                raise Problem(422, "REGISTERED_CONTRACT_UNKNOWN", "Validation Failed", "Unknown registered development contract.")
            data_in["restricted_contract"] = descriptor
            body = body.model_copy(update={"generate_workspace": True,
                "work_limits": body.work_limits or ResearchWorkLimits(max_stages=4, max_elapsed_seconds=900)})
        if body.python_evaluation_draft:
            # Drafting needs project membership and a compatible methodology;
            # execution remains independently reviewed and deployment-scoped.
            if (resolve_method(body) not in OBJECTIVE_METHODS
                    or body.snapshot_id or body.fixture or body.decision_benchmark or body.restricted_contract_id
                    or not body.generate_workspace or not body.require_objective_completeness
                    or (body.work_limits is not None and (body.work_limits.max_stages != 4
                                                          or body.work_limits.max_elapsed_seconds > 900))):
                raise Problem(422, "PYTHON_EVALUATION_DRAFT_SCOPE_INVALID", "Validation Failed",
                              "Draft Python evaluation only for a new, isolated objective with four bounded stages and completeness checks.")
            from ..kernel.research_contracts import ResearchWorkLimits
            body = body.model_copy(update={"work_limits": body.work_limits or
                                            ResearchWorkLimits(max_stages=4, max_elapsed_seconds=900)})
        data_in.update(objective=body.objective, domain=body.domain,
                       snapshot_id=str(body.snapshot_id) if body.snapshot_id else None)
        method = resolve_method(body)
        if (body.source_version_ids or body.repo_context_id) and (
                body.fixture or body.snapshot_id or body.restricted_contract_id or method not in OBJECTIVE_METHODS):
            raise Problem(422, "ATTACHMENT_SCOPE_INVALID", "Validation Failed",
                          "Use an objective study for attached documents and read-only repository context.")
        generate_workspace = body.generate_workspace
        former_method = legacy_keyword_method(body.objective) if body.domain == "auto" else body.domain
        # The oldest saved requests included a synthetic draft flag in their digest.
        legacy_implicit_workspace = (not generate_workspace and former_method == "greenfield_engineering"
                                     and not (body.snapshot_id or body.fixture or body.decision_benchmark))
        if body.require_objective_completeness and not generate_workspace:
            raise Problem(422, "OBJECTIVE_COMPLETENESS_REQUIRES_WORKSPACE", "Validation Failed",
                          "Completeness review requires a generated objective workspace.")
        if generate_workspace:
            data_in["generate_workspace"] = True
        if method == "repository_optimization":
            method = "repository"
        if body.decision_benchmark is not None and (method not in OBJECTIVE_METHODS or body.snapshot_id or body.fixture):
            raise Problem(422, "DECISION_BENCHMARK_METHOD_UNSUPPORTED", "Validation Failed",
                          "The benchmark is supported on a repository-free objective study.")
        if generate_workspace and (method not in OBJECTIVE_METHODS or body.snapshot_id or body.fixture or body.decision_benchmark):
            raise Problem(422, "EXPERIMENTAL_WORKSPACE_METHOD_UNSUPPORTED", "Validation Failed",
                          "Use a repository-free objective without a decision benchmark to generate experimental code.")
        if body.budget_authorization == "approved_budget":
            raise Problem(422, "RESEARCH_BUDGET_APPROVAL_REQUIRED", "Validation Failed",
                          "This plan cannot authorize paid model calls. Use a separately approved model workflow.")
        if body.dataset_version_id is not None:
            if not body.python_evaluation_draft:
                raise Problem(422, "DATASET_EXECUTION_SCOPE_REQUIRED", "Validation Failed",
                              "Select development data only for a plan with independent evaluation.")
        if body.python_execution_resources is not None:
            if (not body.python_evaluation_draft or body.work_limits is None
                    or body.python_execution_resources.max_artifacts > 1
                    or body.python_execution_resources.wall_seconds > body.work_limits.max_elapsed_seconds):
                raise Problem(422, "PYTHON_GUEST_RESOURCE_SCOPE_INVALID", "Validation Failed",
                              "Request bounded guest resources within the exact independently reviewed Python plan.")
        if body.work_limits is not None:
            data_in["work_limits"] = body.work_limits.model_dump(mode="json")
        request = data_in if body.fixture is None else data_in | {"fixture": body.fixture}
        if body.dataset_version_id is not None:
            request = request | {"dataset_version_id": str(body.dataset_version_id)}
        if body.reference_baseline_artifact_id is not None:
            if not body.python_evaluation_draft or body.dataset_version_id is None:
                raise Problem(422, "REFERENCE_BASELINE_SCOPE_REQUIRED", "Validation Failed",
                              "Select a reference workspace only for independently evaluated Python with prepared development data.")
            request = request | {"reference_baseline_artifact_id": str(body.reference_baseline_artifact_id)}
        if body.prior_plan_id is not None:
            request = request | {"prior_plan_id": str(body.prior_plan_id)}
        if previous is not None:
            request = request | {"supersedes_plan_id": str(previous.id), "previous_plan_sha256": previous.plan_sha256}
        if adopt_scope:
            request["adopt_specialist_scope"] = True
        if inferred_now:
            # Keep the request identity tied to the submitted preferences, not
            # to server-derived proposal flags or a default resource ceiling.
            request = {name: value for name, value in request.items() if name not in (
                "python_evaluation_draft", "experiment_required", "generate_workspace",
                "require_objective_completeness")}
            if requested_limits is None:
                request.pop("work_limits", None)
        if clear_python_evaluation:
            request["clear_python_evaluation"] = True
        request_sha = fingerprint(request)
        legacy_request_sha = fingerprint(request | {"generate_workspace": True}) if legacy_implicit_workspace else None
        if body.snapshot_id is not None and method != "repository":
            raise Problem(422, "SNAPSHOT_DOMAIN_MISMATCH", "Validation Failed",
                          "A repository snapshot is only valid for repository research.")
        fixture = FIXTURES[body.fixture] if body.fixture else None
        if fixture and (body.snapshot_id is not None or body.domain != fixture.option.domain or body.objective != fixture.option.objective):
            raise Problem(422, "FIXTURE_PLAN_MISMATCH", "Validation Failed",
                          "Use the selected bundled objective without an uploaded snapshot.")
        with self._project(scope, who, write=True) as (cursor, actor):
            if clear_python_evaluation:
                self._require_python_clear_owner(cursor, scope, actor)
            plan_id = uuid5(NAMESPACE_URL, fingerprint(["recursion:research-intake", *map(str, scoped),
                                                        str(actor), key]))
            identity = (*scoped, plan_id)
            if (saved := self._replay_plan(cursor, identity, request_sha, legacy_request_sha)) is not None:
                return saved
            if body.python_evaluation_draft and python_scope_conflicts(body):
                raise Problem(422, "PYTHON_EVALUATION_DRAFT_CONFLICT", "Conflicting Python evaluation scope",
                              "The requested Python experiment conflicts with the stated objective or constraints. "
                              "Choose a compatible scope before saving.")
            if previous is not None:
                self._check_revision(cursor, scope, previous)

            prior = previous.prior_evidence if previous else None
            if body.prior_plan_id is not None:
                records = research_memory(cursor, scope, plan_id=body.prior_plan_id)
                if not records:
                    raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Completed research evidence not found.")
                prior = records[0]
            if body.source_version_ids or body.repo_context_id:
                attachments = self._study_attachments(cursor, scope, body)
                if "repository" in attachments:
                    data_in["repo_context"] = attachments["repository"]
            selected_dataset = None
            if body.dataset_version_id is not None:
                cursor.execute("""
                    SELECT d.id,v.id,d.name,v.manifest_sha256,
                      (SELECT r.request_sha256 FROM ar.content_requests r JOIN ar.benchmark_imports b
                         ON (b.workspace_id,b.project_id,b.id)=(r.workspace_id,r.project_id,r.result_id)
                       WHERE (b.workspace_id,b.project_id,b.id,b.dataset_id)=(v.workspace_id,v.project_id,v.id,v.dataset_id)
                         AND r.operation='dataset_import' AND b.status='ready' LIMIT 1), v.development_source
                    FROM ar.dataset_versions v JOIN ar.datasets d
                     ON (v.workspace_id,v.project_id,v.dataset_id)=(d.workspace_id,d.project_id,d.id)
                    WHERE (v.workspace_id,v.project_id,v.id)=(%s,%s,%s)
                      AND v.status='frozen' AND v.corpus_version_id IS NULL
                """, (*scoped, body.dataset_version_id))
                row = cursor.fetchone()
                if row is None:
                    raise Problem(404, "DATASET_VERSION_NOT_AVAILABLE", "Not Found",
                                  "The prepared development dataset is not available in this project.")
                selected_dataset = {"dataset_id": str(row[0]), "version_id": str(row[1]),
                                    "name": row[2], "manifest_sha256": row[3]}
                from ..evaluation.dataset_discovery import verified_dataset_label
                label = verified_dataset_label(row[4], declaration=row[5] if len(row) > 5 else None,
                                               title=row[2]) if len(row) > 4 else None
                if label:
                    selected_dataset["verified_source"] = label
            chosen_reference = (_pin_python_reference_baseline(cursor, scope, body.reference_baseline_artifact_id)
                                if body.reference_baseline_artifact_id is not None else None)
            suggested_resources = None
            scalar_reference = None
            generated_reference = None
            if selected_dataset is not None and body.python_evaluation_draft and not review_pending:
                from ..evaluation.baseline_intent import generated_reference_intent, requires_selected_reference
                from .python_evaluation_packages import infer_plan_development_metric
                review = body.objective_understanding
                answers = review.clarification_answers if review else None
                metric, _ = infer_plan_development_metric(
                    cursor, scope, body.objective, selected_dataset, clarification_answers=answers)
                if metric is not None:
                    if chosen_reference is None:
                        choice = generated_reference_intent(
                            body.objective, answers, body.constraints, ranking=metric.k is not None)
                        if choice is not None:
                            reference_method, period = choice
                            generated_reference = _trusted_generated_reference(
                                cursor, scope, selected_dataset, metric, method=reference_method, period=period,
                                source_store=self._source_store)
                    if (chosen_reference is None and generated_reference is None and metric.k is None
                            and not requires_selected_reference(body.objective, answers, body.constraints)):
                        scalar_reference = _trusted_scalar_reference(cursor, scope, selected_dataset, metric.metric)
                    may_infer_resources = (generated_reference is not None or scalar_reference is not None
                                           or (chosen_reference is not None and metric.k is None))
                    if may_infer_resources and body.python_execution_resources is None:
                        suggested_resources = _suggest_reference_setup_resources(
                            cursor, scope, selected_dataset, generated_reference)
                        if suggested_resources is not None and suggested_resources.wall_seconds > body.work_limits.max_elapsed_seconds:
                            suggested_resources = None
            evidence, specialist = None, None
            if body.snapshot_id is not None:
                cursor.execute("""
                    SELECT analysis FROM ar.repository_snapshots WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                """, (*scoped, body.snapshot_id))
                if (snapshot := cursor.fetchone()) is None:
                    raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Repository snapshot not found.")
                evidence = snapshot[0]
            reuse_prior = body.prior_plan_id and body.snapshot_id and prior and prior.evidence == "static"
            if adopt_scope or reuse_prior:
                source_plan = previous.id if adopt_scope else prior.plan_id
                cursor.execute("""
                    SELECT r.specialist_evidence FROM ar.research_runs r
                    JOIN ar.research_intakes i ON (i.workspace_id, i.project_id, i.id) = (r.workspace_id, r.project_id, r.plan_id)
                    JOIN ar.jobs j ON (j.workspace_id, j.project_id, j.id) = (r.workspace_id, r.project_id, r.specialist_job_id)
                    WHERE (r.workspace_id, r.project_id, r.plan_id) = (%s, %s, %s)
                        AND i.snapshot_id = %s AND (%s OR r.control_state <> 'cancelled')
                        AND j.status = 'succeeded' AND r.specialist_evidence IS NOT NULL
                """, (*scoped, source_plan, body.snapshot_id, adopt_scope))
                if (saved := cursor.fetchone()) is not None:
                    specialist = saved[0]
                elif adopt_scope:
                    raise Problem(409, "SPECIALIST_SCOPE_UNAVAILABLE", "Conflict", "Complete the specialist follow-up first.")

        paths, findings, hypothesis = propose_scope(body.objective, evidence) if evidence else ([], [], None)
        if specialist is not None:
            try:
                paths = adopt_test_scope(paths, evidence, specialist)
            except ValueError as error:
                if adopt_scope:
                    raise Problem(409, "SPECIALIST_SCOPE_UNAVAILABLE", "Conflict", str(error)) from None
                specialist = None
            else:
                findings.append("The scope includes tests and import links identified by the previous specialist review.")
        next_action = {
            "repository": ("Review the proposed scope. Uploaded-repository execution requires separate approval."
                           if paths else "Attach a repository snapshot and identify a supported Python source path."),
            "rag_retrieval": "Open Retrieval campaigns to select a frozen corpus and evaluation protocol.",
            "controlled_computation": "Select the registered integer-deduplication example to review its inputs and timing policy.",
        }.get(method, "Approve to start the project evidence and evaluation criteria review."
              if method in OBJECTIVE_METHODS else "Choose a supported research method.")
        if generate_workspace:
            next_action = "Start model research to generate experimental code and a proposed evaluation design."
        fixture_sha = None
        if fixture:
            fixture_sha = fixture.fingerprint()
            paths = [SourcePath(path=fixture.path, reason="Bundled source and two registered alternatives")]
            findings = [fixture.finding, "This uses a bundled public fixture and does not load uploaded source."]
            hypothesis = fixture.hypothesis
            next_action = "Review and approve the bundled experiment to queue both work lanes."
        experiment_scope = ExperimentalExecutionScope.from_intake(body)
        if experiment_scope.mode == "unsupported":
            next_action = experiment_scope.blockers[0]
        data = data_in | objective_plan(method, has_snapshot=bool(body.snapshot_id), has_fixture=bool(fixture),
                                        automatic=body.domain == "auto") | {
            "domain": method, "requested_domain": body.domain,
            "experimental_execution_scope": experiment_scope.model_dump(mode="json"),
            "id": str(plan_id), "revision": 1, "scope": [path.model_dump(mode="json") for path in paths],
            "findings": findings, "hypothesis": hypothesis, "next_action": next_action,
            "state": "scope_proposed" if paths else "plan_ready" if method in OBJECTIVE_METHODS else "needs_input",
        }
        if review_pending or (body.domain == "auto" and not any((
            body.snapshot_id, fixture, body.decision_benchmark, body.experiment_required, body.generate_workspace,
            body.python_evaluation_draft, body.restricted_contract_id
        ))):
            for field in ("methodology", "methodology_label", "methodology_rationale", "research_questions",
                          "evaluation_criteria", "plan_steps", "required_resources", "blockers"):
                data.pop(field, None)
        if not review_pending and body.objective_understanding is not None:
            from ..orchestration.resource_routing import plan_requirements

            from .python_evaluation_packages import infer_development_metric

            review = body.objective_understanding
            prepared_reference = (generated_reference.reference if generated_reference is not None else scalar_reference)
            scoring = infer_development_metric(body.objective,
                verified_scalar=prepared_reference is not None and getattr(prepared_reference, "k", None) is None,
                clarification_answers=review.clarification_answers)
            metric_name = None
            if scoring is not None:
                metric_name = scoring.metric.removesuffix("_at_k").upper()
                if scoring.k is not None:
                    metric_name += f"@{scoring.k}"
            requirements = plan_requirements(
                review, objective=body.objective, constraints=body.constraints,
                python_draft=body.python_evaluation_draft, dataset=selected_dataset,
                reference=chosen_reference, metric=metric_name, prepared_reference=prepared_reference,
            )
            if requirements is not None:
                data["required_resources"] = requirements
        if selected_dataset is not None:
            data["development_dataset"] = selected_dataset
        if chosen_reference is not None:
            data["python_reference_baseline"] = chosen_reference.model_dump(mode="json")
        if scalar_reference is not None:
            data["python_scalar_reference"] = scalar_reference.model_dump(mode="json")
        if generated_reference is not None:
            data["python_generated_reference"] = generated_reference.reference.model_dump(mode="json")
        if suggested_resources is not None:
            from dataclasses import asdict
            data["python_execution_resources"] = asdict(suggested_resources)
        if inferred_draft:
            data["inferred_python_draft"] = True
        if body.python_evaluation_draft and require_python_plan_review:
            data["python_plan_review_required"] = True
            data["next_action"] = "Request independent review of this exact plan before approving research."
        if fixture_sha is not None:
            data["fixture_sha256"] = fixture_sha
            data["fixture"] = body.fixture
        if review_pending:
            data.pop("experimental_execution_scope")
            data.pop("execution_capabilities", None)
            data.update(title="Objective review", domain="auto", objective_review_pending=True, state="needs_input",
                        next_action="Complete objective interpretation before preparing research.")
        if previous is not None:
            data.update(revision=previous.revision + 1, supersedes_plan_id=str(previous.id))
        if specialist is not None:
            data["adopted_specialist_sha256"] = fingerprint(specialist)
        if prior is not None:
            data["prior_evidence"] = prior.model_dump(mode="json")
        pins = {"scope": scope.model_dump(mode="json"), "plan": data,
                "manifest": evidence["manifest_sha256"] if evidence else None}
        if previous is not None:
            pins["previous_plan_sha256"] = previous.plan_sha256
        digest = fingerprint(pins)
        with self._project(scope, who, write=True) as (cursor, current_actor):
            if current_actor != actor:
                raise Problem(409, "ACTOR_CHANGED", "Conflict", "The authorized account changed.")
            if clear_python_evaluation:
                self._require_python_clear_owner(cursor, scope, current_actor)
            if previous is not None:
                if (saved := self._replay_plan(cursor, identity, request_sha, legacy_request_sha)) is not None:
                    return saved
                self._check_revision(cursor, scope, previous)
                if removing_draft_documents and not self._unstarted_plan(cursor, scope, previous.id):
                    raise Problem(409, "RESEARCH_PLAN_ALREADY_STARTED", "Conflict",
                                  "Documents cannot be removed after research has started.")
                if (refresh_setup or clear_python_evaluation) and not self._unstarted_plan(cursor, scope, previous.id):
                    raise Problem(409, "RESEARCH_PLAN_ALREADY_STARTED", "Conflict",
                                  ("Python evaluation cannot be cleared after research has started." if clear_python_evaluation
                                   else "Evaluation setup cannot be refreshed after research has started."))
                if clear_python_evaluation:
                    self._check_python_clear_authority(cursor, scope, previous)
                if refresh_resources and self._refresh_resource_proposal(cursor, scope, previous) != body.python_execution_resources:
                    raise Problem(409, "RESEARCH_RESOURCE_REFRESH_CHANGED", "Conflict",
                                  "The exact resource proposal or authorization changed. Reopen the current plan.")
                if (refresh_resources and previous.python_scalar_reference is None
                        and (scalar_reference is None or selected_dataset is None
                             or selected_dataset["manifest_sha256"] != previous.development_dataset.manifest_sha256)):
                    raise Problem(409, "RESEARCH_RESOURCE_REFRESH_CHANGED", "Conflict",
                                  "The exact baseline proposal changed. Reopen the current plan.")
                if dataset_setup:
                    # The import may finish after an owner revokes consent. Recheck
                    # in the same project lock as revocation and revision insertion.
                    from .python_plan_review import read_review

                    original = (*scoped, previous.id)
                    review = read_review(cursor, original, previous.plan_sha256, include_authorization=True)
                    cursor.execute("""
                        SELECT role FROM ar.memberships WHERE (workspace_id,user_id)=(%s,%s)
                    """, (scope.workspace_id, actor))
                    if (cursor.fetchone() != ("owner",) or not review or review.status != "pending"
                            or review.automatic_start not in (None, "authorized")):
                        raise Problem(409, "DATASET_SETUP_INACTIVE", "Review inactive",
                                      "Open the current plan and review its authorization before preparing data.")
            cursor.execute("""
                INSERT INTO ar.research_intakes
                    (workspace_id, project_id, id, created_by, snapshot_id, request_sha256, plan_sha256, supersedes_plan_id, plan)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (workspace_id, project_id, id) DO NOTHING
            """, (*scoped, plan_id, actor, body.snapshot_id, request_sha, digest, previous.id if previous else None,
                  json.dumps(data | {"plan_sha256": digest})))
            saved = self._replay_plan(cursor, identity, request_sha, legacy_request_sha)
            if saved is None:
                raise RuntimeError("The saved plan is not visible in its project.")
            return saved

    def read(self, scope, who, plan_id):
        with self._project(scope, who) as (cursor, _):
            cursor.execute("""
                SELECT i.plan, l.campaign_id, successor.id
                FROM ar.research_intakes i LEFT JOIN ar.research_campaign_links l
                    ON (l.workspace_id, l.project_id, l.plan_id) = (i.workspace_id, i.project_id, i.id)
                LEFT JOIN ar.research_intakes successor ON (successor.workspace_id, successor.project_id,
                    successor.supersedes_plan_id) = (i.workspace_id, i.project_id, i.id)
                WHERE (i.workspace_id, i.project_id, i.id) = (%s, %s, %s)
            """, (scope.workspace_id, scope.project_id, plan_id))
            if (row := cursor.fetchone()) is None:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Research plan not found.")
        return _project_plan(*row)

    def source(self, scope, who, plan_id, path, objects):
        with self._project(scope, who) as (cursor, _):
            cursor.execute("""
                SELECT i.plan, s.archive_sha256, s.archive_size, s.object_key, s.object_version, s.analysis,
                    CASE WHEN r.confirmation_required THEN r.confirmation_evidence->'patch'
                         ELSE r.experiment_evidence->'patch' END
                FROM ar.research_intakes i
                LEFT JOIN ar.repository_snapshots s ON (s.workspace_id, s.project_id, s.id) =
                    (i.workspace_id, i.project_id, i.snapshot_id)
                LEFT JOIN ar.research_runs r ON (r.workspace_id, r.project_id, r.plan_id) =
                    (i.workspace_id, i.project_id, i.id)
                WHERE (i.workspace_id, i.project_id, i.id) = (%s, %s, %s)
            """, (scope.workspace_id, scope.project_id, plan_id))
            row = cursor.fetchone()
        if row is None or not any(item["path"] == path for item in row[0]["scope"]):
            raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Source is outside the proposed scope.")
        plan, digest, size, key, version, analysis, historical_patch = row
        if plan.get("fixture_sha256"):
            fixture = FIXTURES.get(plan.get("fixture") or DEFAULT_FIXTURE)
            if fixture is None or path != fixture.path:
                raise Problem(409, "FIXTURE_CHANGED", "Conflict", "Prepare a fresh plan for the current fixture.")
            text = fixture.source()
            sha = sha256_hex(text.encode())
            previous = historical_patch or {}
            matches_completed_source = (previous.get("status") == "verified_fixture_patch" and
                                        previous.get("path") == path and previous.get("base_sha256") == sha)
            if not matches_completed_source and plan["fixture_sha256"] != fixture.fingerprint():
                raise Problem(409, "FIXTURE_CHANGED", "Conflict", "Prepare a fresh plan for the current fixture.")
            return ResearchSource(path=path, sha256=sha, text=text)
        entry = next((item for item in (analysis or {}).get("files", []) if item["path"] == path), None)
        if entry is None:
            raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Source is absent from the pinned snapshot.")
        if entry["bytes"] > 128 * 1024:
            raise Problem(422, "SOURCE_PREVIEW_LIMIT", "Validation Failed", "The source file exceeds 128 KiB.")
        archive = objects.read(ObjectRef("ar-artifacts", key, version, digest, size))
        try:
            text = read_source_entry(archive, entry)
        except InvalidRepository as error:
            raise Problem(422, "SOURCE_PREVIEW_UNAVAILABLE", "Validation Failed", str(error)) from error
        return ResearchSource(path=path, sha256=entry["sha256"], text=text)

    def list(self, scope, who, *, after=None, limit=51):
        scoped = (scope.workspace_id, scope.project_id)
        anchor = None
        with self._project(scope, who) as (cursor, _):
            if after is not None:
                cursor.execute("""
                    SELECT created_at FROM ar.research_intakes
                    WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                """, (*scoped, after))
                row = cursor.fetchone()
                if row is None:
                    raise Problem(400, "INVALID_CURSOR", "Bad Request", "Research history cursor is no longer valid.")
                anchor = row[0]
            cursor.execute("""
                SELECT i.plan, l.campaign_id, successor.id
                FROM ar.research_intakes i LEFT JOIN ar.research_campaign_links l
                    ON (l.workspace_id, l.project_id, l.plan_id) = (i.workspace_id, i.project_id, i.id)
                LEFT JOIN ar.research_intakes successor ON (successor.workspace_id, successor.project_id,
                    successor.supersedes_plan_id) = (i.workspace_id, i.project_id, i.id)
                WHERE (i.workspace_id, i.project_id) = (%s, %s)
                  AND (%s::timestamptz IS NULL OR (i.created_at, i.id) <= (%s, %s::uuid))
                ORDER BY i.created_at DESC, i.id DESC LIMIT %s
            """, (*scoped, anchor, anchor, after, limit))
            rows = cursor.fetchall()
        return [_project_plan(*row) for row in rows]


def require_current_plan(cursor, identity):
    cursor.execute("""
        SELECT id FROM ar.research_intakes WHERE (workspace_id, project_id, supersedes_plan_id) = (%s, %s, %s)
    """, identity)
    if cursor.fetchone() is not None:
        raise Problem(409, "RESEARCH_PLAN_SUPERSEDED", "Conflict", "Open the revised plan to continue.")


def _project_plan(plan, campaign_id, successor_id):
    data = plan | {"linked_campaign_id": str(campaign_id) if campaign_id else None,
                   "superseded_by_id": str(successor_id) if successor_id else None}
    return ResearchPlan.model_validate_json(json.dumps(data))
