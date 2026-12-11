"""Fenced publication and evaluator-only object references for object-backed research."""

import json
import re
from dataclasses import asdict
from hashlib import sha256
from uuid import UUID

from psycopg.types.json import Jsonb

from ..api.object_storage import ObjectRef
from ..evaluation.object_research_metrics import ObjectMetricLane, object_input_sha256
from ..evaluation.research_metrics import ResearchMetricResult, ResearchMetricSpec
from ..experiments.object_research_runner import ObjectGuestResult
from ..experiments.research_environment import RESOURCE_PROFILE, ResearchEnvironment
from ..experiments.research_objects import verify_dataset_object
from ..experiments.workspace import ExperimentalWorkspace
from ..kernel import fingerprint
from .execution_profiles import ExecutionProfiles
from .jobs import PostgresJobs
from .restricted_execution import JOB_KIND, RestrictedAdmissionError
from .restricted_transport import RestrictedTransport

OBJECT_EXECUTION_PROFILE = "research-python-v2"
_LANES = ("baseline", "candidate")
_EVALUATOR_FIELDS = frozenset({"metric", "k", "samples", "case_object", "development_split_id",
                              "protected_cohort_sha256", "pair", "baseline_receipt_sha256",
                              "candidate_receipt_sha256", "labels", "protected_labels", "qrels"})


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _expected_attempt(scope, plan_id, comparison_id, lane):
    namespace = UUID(str(comparison_id))
    name = f"{OBJECT_EXECUTION_PROFILE}:{scope.workspace_id}:{scope.project_id}:{plan_id}:{lane}"
    digest = bytearray(sha256(namespace.bytes + name.encode("utf-8")).digest()[:16])
    digest[6] = (digest[6] & 0x0F) | 0x80
    digest[8] = (digest[8] & 0x3F) | 0x80
    return UUID(bytes=bytes(digest))


def _lane_profile(profile, manifest, environment, runtime_version):
    budget = environment.resources
    if (profile.get("execution_adapter") != OBJECT_EXECUTION_PROFILE or
            (profile.get("runtime_version"), profile.get("image_digest"), profile.get("environment_sha256"),
             profile.get("workspace_manifest_sha256"), profile.get("max_seconds"), profile.get("max_memory_mib"),
             profile.get("max_disk_mib"), profile.get("max_cpus"), profile.get("max_output_bytes")) != (
                runtime_version, environment.image_digest, environment.environment_sha256, fingerprint(manifest),
                budget.wall_seconds, budget.memory_bytes // 1048576, budget.overlay_bytes // 1048576,
                budget.vcpus, budget.max_prediction_bytes)):
        raise PermissionError("The exact v2 workspace, environment and resource profile were not independently approved")


def _scoped_environment(claim, scope):
    environment = ResearchEnvironment.verify_provenance(
        claim["environment"], expected_sha256=claim["environment_sha256"],
        workspace_id=scope.workspace_id, project_id=scope.project_id, expected_profile=RESOURCE_PROFILE,
    )
    if (environment.profile != RESOURCE_PROFILE or len(environment.datasets) != 1
            or environment.datasets[0].purpose != "development_features"
            or environment.resources.max_artifacts > 1
            or environment.image_digest != claim["image_digest"]
            or object_input_sha256(environment) != claim["input_sha256"]):
        raise PermissionError("The claimed environment is not a bounded development v2 profile")
    return environment


def _verify_object_ref(ref, *, scope, attempt, channel, maximum):
    if (type(ref) is not ObjectRef or ref.bucket != "ar-artifacts"
            or not isinstance(ref.sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", ref.sha256)
            or type(ref.size_bytes) is not int or not 1 <= ref.size_bytes <= maximum
            or not isinstance(ref.version_id, str) or not 1 <= len(ref.version_id) <= 1024
            or not ref.version_id.isprintable() or ref.version_id.lower() == "null"
            or ref.key != f"research-results/{scope.workspace_id}/{scope.project_id}/{attempt}/{channel}/{ref.sha256}"):
        raise PermissionError("Object receipt was not the exact scoped immutable output version")


def decode_object_metric_lane(raw, scope):
    """Decode evaluator-only runner evidence without opening predictions or model objects."""
    return ObjectMetricLane(scope, UUID(raw["attempt_id"]), raw["workspace_version_sha256"],
                            raw["environment_sha256"], raw["input_sha256"], raw["runtime_version"],
                            raw["image_digest"], raw["exit_code"], ObjectRef(**raw["predictions"]))


class ObjectResearchExecutions:
    """Use the existing project-authorized control transaction to request one object phase."""

    def __init__(self, connect):
        self._connect = connect

    @staticmethod
    def read(cursor, scope, plan_id):
        cursor.execute("SELECT to_regprocedure('ar.read_object_research(uuid,uuid,uuid)') IS NOT NULL")
        present = cursor.fetchone()
        if not present or not present[0]:
            return None
        cursor.execute("SELECT ar.read_object_research(%s,%s,%s)", (scope.workspace_id, scope.project_id, plan_id))
        return cursor.fetchone()[0]

    @staticmethod
    def runtime_ready(cursor, scope, plan_id, comparison_id):
        cursor.execute("SELECT to_regprocedure('ar.object_runtime_ready(uuid,uuid,uuid,uuid)') IS NOT NULL")
        present = cursor.fetchone()
        if not present or not present[0]:
            return False
        cursor.execute("SELECT ar.object_runtime_ready(%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan_id, comparison_id))
        return bool(cursor.fetchone()[0])

    @staticmethod
    def _workspace_complete(cursor, scope, plan_id, comparison_id):
        from ..orchestration.objective_completeness import execution_pair_has_complete_structure

        cursor.execute("""
            SELECT r.investigation_evidence, b.baseline_version, b.candidate_version
            FROM ar.research_runs r JOIN ar.restricted_execution_bindings b USING (workspace_id,project_id,plan_id)
            WHERE (r.workspace_id,r.project_id,r.plan_id,b.id)=(%s,%s,%s,%s)
        """, (scope.workspace_id, scope.project_id, plan_id, comparison_id))
        row = cursor.fetchone()
        if row is None:
            return False
        if execution_pair_has_complete_structure(row[0], row[1:]):
            return True
        # Only the immutable, independently reviewed external baseline may skip
        # model-workspace completeness. The exact generated candidate still must pass.
        if not execution_pair_has_complete_structure(row[0], (row[2],), require_receipt=True):
            return False
        cursor.execute("SELECT to_regprocedure('ar.object_uses_external_baseline(uuid,uuid,uuid,uuid)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            return False
        cursor.execute("SELECT ar.object_uses_external_baseline(%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan_id, comparison_id))
        return cursor.fetchone() == (True,)
    def readiness(self, cursor, scope, plan_id, workspace_version_sha256=None):
        """Return only safe exact-plan UI selection metadata (not worker inputs or receipts)."""
        cursor.execute("SELECT to_regprocedure('ar.object_ui_candidate(uuid,uuid,uuid,text)') IS NOT NULL")
        present = cursor.fetchone()
        if not present or not present[0]:
            return None
        cursor.execute("SELECT ar.object_ui_candidate(%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan_id, workspace_version_sha256))
        candidate = cursor.fetchone()[0]
        if candidate is None:
            return None
        safe = {key: candidate[key] for key in ("status", "reason", "workspace_version_sha256", "comparison_id")
                if key in candidate}
        if safe["status"] == "eligible" and not self._workspace_complete(cursor, scope, plan_id, safe["comparison_id"]):
            safe.update(status="blocked", reason="objective_workspace_incomplete")
        return safe
    def admit_next_approved(self, cursor, scope) -> bool:
        """Consume one independently reviewed automatic opt-in inside the scoped control transaction."""
        cursor.execute("SELECT to_regprocedure('ar.next_reviewed_object_admission(uuid,uuid)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            return False
        cursor.execute("SELECT * FROM ar.next_reviewed_object_admission(%s,%s)",
                       (scope.workspace_id, scope.project_id))
        selected = cursor.fetchone()
        if selected is None:
            return False
        plan, comparison, actor, max_seconds, deadline = selected
        try:
            return self.admit(cursor, scope, plan, comparison, actor_id=actor,
                              execution_seconds=max_seconds, runtime_ready=True, approval_deadline=deadline) is not None
        except RestrictedAdmissionError as error:
            if error.code not in {"object_runtime_not_ready", "object_binding_missing", "objective_workspace_incomplete"}:
                raise
            return False

    def admit(self, cursor, scope, plan_id, comparison_id, *, actor_id, execution_seconds, runtime_ready=False,
              approval_deadline=None):
        if type(execution_seconds) is not int or not 10 <= execution_seconds <= 600:
            raise RestrictedAdmissionError("invalid_execution_budget")
        identity = (scope.workspace_id, scope.project_id, plan_id)
        cursor.execute("SELECT to_regprocedure('ar.object_admission_pins(uuid,uuid,uuid,uuid)') IS NOT NULL")
        present = cursor.fetchone()
        if not present or not present[0]:
            raise RestrictedAdmissionError("object_admission_not_migrated")
        cursor.execute("SELECT 1 FROM ar.research_runs WHERE (workspace_id,project_id,plan_id)=(%s,%s,%s)"
                       " FOR UPDATE", identity)
        if cursor.fetchone() is None:
            raise RestrictedAdmissionError("objective_run_missing")
        existing = self.read(cursor, scope, plan_id)
        if existing is not None:
            if str(existing["comparison_id"]) != str(comparison_id):
                raise RestrictedAdmissionError("different_candidate_already_admitted")
            return existing
        if runtime_ready is not True or not self.runtime_ready(cursor, scope, plan_id, comparison_id):
            raise RestrictedAdmissionError("object_runtime_not_ready")
        cursor.execute("SELECT 1 FROM ar.restricted_execution_phases WHERE (workspace_id,project_id,plan_id)=(%s,%s,%s)",
                       identity)
        if cursor.fetchone() is not None:
            raise RestrictedAdmissionError("different_candidate_already_admitted")
        cursor.execute("SELECT ar.object_admission_pins(%s,%s,%s,%s)", (*identity, comparison_id))
        pins = cursor.fetchone()[0]
        if pins is None:
            raise RestrictedAdmissionError("object_binding_missing")
        if not self._workspace_complete(cursor, scope, plan_id, comparison_id):
            raise RestrictedAdmissionError("objective_workspace_incomplete")
        seconds = min(execution_seconds, pins["max_seconds"])
        queue = PostgresJobs(self._connect, scope)
        job = queue._enqueue(cursor, f"research:{plan_id}:restricted:{comparison_id}", JOB_KIND,
                             {"comparison_id": str(comparison_id)}, max_attempts=1)
        cursor.execute("""
            WITH timer AS (SELECT clock_timestamp() AS started)
            INSERT INTO ar.restricted_execution_phases
               (workspace_id,project_id,plan_id,comparison_id,approved_by,execution_job_id,created_at,deadline)
            SELECT %s,%s,%s,%s,%s,%s,started,least(started+make_interval(secs=>%s),%s::timestamptz) FROM timer
        """, (*identity, comparison_id, actor_id, job.id, seconds, approval_deadline))
        return self.read(cursor, scope, plan_id)


class ObjectResultTransport(RestrictedTransport):
    """Use existing scoped native/evaluator leases and keep MinIO credentials in their services."""

    def __init__(self, connect, scope, *, expected_image_ref=None, approved_environment=None, require_image_claim=False):
        super().__init__(connect, scope)
        if (expected_image_ref is None) != (approved_environment is None):
            raise ValueError("A catalog-backed transport needs both image and environment approval")
        self._expected_image_ref = expected_image_ref
        self._approved_environment = approved_environment
        if type(require_image_claim) is not bool or (require_image_claim and expected_image_ref is None):
            raise ValueError("Image-filtered object claims require an exact pinned runtime")
        self._require_image_claim = require_image_claim

    @property
    def has_pinned_runtime_policy(self):
        return self._expected_image_ref is not None and callable(self._approved_environment)

    @property
    def expected_image_ref(self):
        return self._expected_image_ref

    def workspace_check_queue(self):
        from .workspace_guest_checks import WorkspaceGuestChecks

        return WorkspaceGuestChecks(self._connect, self.scope)

    def record_object_readiness(self, *, evaluating, ready, runtime_version, image_digest):
        """Register a short-lived v2 capability signal, never a v1 heartbeat."""
        if (type(evaluating) is not bool or type(ready) is not bool
                or not isinstance(runtime_version, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}", runtime_version)
                or not isinstance(image_digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest)):
            raise ValueError("A role-bound boolean readiness and exact runtime/image pins are required")
        with self._transaction(evaluating=evaluating) as cursor:
            cursor.execute("SELECT to_regprocedure('ar.record_object_readiness(uuid,uuid,boolean,boolean,text,text)') IS NOT NULL")
            present = cursor.fetchone()
            if not present or not present[0]:
                return False
            cursor.execute("SELECT ar.record_object_readiness(%s,%s,%s,%s,%s,%s)",
                           (*self._scope, evaluating, ready, runtime_version, image_digest))
            return bool(cursor.fetchone()[0])
    def bind_reviewed_comparison(
        self, plan_id, comparison_id, *, plan_sha256, proposal, review,
        baseline_profile, candidate_profile, baseline, candidate, environment,
        feature_object, protected_cohort_sha256, external_baseline=False,
    ):
        """Bind an exact draft with evaluator-resolved review pins; never trust draft values."""
        from ..evaluation.python_contract_proposal import require_reviewed_python_contract

        spec = require_reviewed_python_contract(
            proposal, review, scope=self.scope, plan_id=plan_id, plan_sha256=plan_sha256,
        )
        return self.bind_authorization(
            plan_id, comparison_id, baseline_profile=baseline_profile, candidate_profile=candidate_profile,
            baseline=baseline, candidate=candidate, environment=environment, feature_object=feature_object,
            spec=spec, protected_cohort_sha256=protected_cohort_sha256, review=review, proposal=proposal,
            external_baseline=external_baseline,
        )

    def bind_authorization(self, plan_id, comparison_id, *, baseline_profile, candidate_profile, baseline, candidate,
                           environment, feature_object, spec, protected_cohort_sha256, review=None, proposal=None,
                           external_baseline=False):
        if type(external_baseline) is not bool or (
            external_baseline and (review is None or proposal is None or not self.has_pinned_runtime_policy)
        ):
            raise PermissionError("External baselines require an independent review and a pinned runtime policy")
        if (type(environment) is not ResearchEnvironment or environment.profile != RESOURCE_PROFILE
                or len(environment.datasets) != 1 or environment.datasets[0].purpose != "development_features"
                or environment.resources.max_artifacts > 1 or not isinstance(spec, ResearchMetricSpec)
                or not isinstance(protected_cohort_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", protected_cohort_sha256)
                or (environment.workspace_id, environment.project_id) != self._scope):
            raise ValueError("A scoped, separately approved object-backed environment and development metric are required")
        if (type(feature_object) is not ObjectRef or not isinstance(feature_object.version_id, str)
                or not 1 <= len(feature_object.version_id) <= 1024 or not feature_object.version_id.isprintable()
                or feature_object.version_id.lower() == "null"):
            raise ValueError("An exact immutable MinIO feature object version is required")
        verify_dataset_object(environment, environment.datasets[0], feature_object)
        if review is not None:
            dataset = environment.datasets[0]
            if ((dataset.dataset_id, dataset.version_id, environment.environment_sha256,
                 baseline.get("version_sha256")) !=
                    (review.dataset_id, review.dataset_version_id, review.environment_sha256,
                     review.baseline_version_sha256)):
                raise PermissionError("Feature, environment, or baseline changed after independent review")
        if baseline.get("version_sha256") == candidate.get("version_sha256"):
            raise ValueError("Two distinct immutable workspaces are required")
        pins = {"metric": spec.metric, "k": spec.k, "feature_object": asdict(feature_object),
                "protected_cohort_sha256": protected_cohort_sha256, "input_sha256": object_input_sha256(environment)}
        if external_baseline:
            pins["external_baseline"] = True
        payload = environment.provenance()
        payload.pop("environment_sha256")
        with self._transaction(evaluating=True) as cursor:
            if external_baseline:
                cursor.execute("SELECT to_regprocedure('ar.object_uses_external_baseline(uuid,uuid,uuid,uuid)') IS NOT NULL")
                if cursor.fetchone() != (True,):
                    return False
            if review is not None:
                from .python_plan_review import allows_baseline

                if not allows_baseline(cursor, self.scope, plan_id, review.plan_sha256, baseline_profile):
                    return False
                cursor.execute("SELECT to_regprocedure("
                               "'ar.bind_reviewed_object_research(uuid,uuid,uuid,uuid,jsonb,bytea,bytea,bytea,bytea,bytea)'"
                               ") IS NOT NULL")
                if cursor.fetchone() != (True,):
                    return False
            if self._approved_environment is not None and (
                environment.image_ref != self._expected_image_ref
                or self._approved_environment(cursor, self.scope, environment) is not True
            ):
                return False
            request = getattr(proposal, "runtime_request", None)
            if request is not None:
                from .runtime_catalog import RuntimeCatalog

                if not self.has_pinned_runtime_policy or RuntimeCatalog.match_environment(
                    cursor, self.scope, environment, request=request,
                ) is not True:
                    return False
            for name, manifest, (slug, revision, digest) in (
                ("baseline", baseline, baseline_profile), ("candidate", candidate, candidate_profile),
            ):
                ExperimentalWorkspace.verify_manifest(manifest, expected_version=manifest["version_sha256"])
                registered = ExecutionProfiles.resolve(cursor, self.scope, slug, revision)
                if (not registered or registered["contract_sha256"] != digest
                        or registered["evaluator_adapter"] != "numeric-metrics"
                        or (registered["dataset_id"], registered["dataset_version_id"]) != (
                            str(environment.datasets[0].dataset_id), str(environment.datasets[0].version_id))):
                    return False
                if review is not None and (registered.get("development_split_id"),
                                           registered.get("output_schema_sha256")) != (
                                               str(review.development_split_id), review.output_schema_sha256):
                    raise PermissionError("Independent development partition or output contract changed")
                _lane_profile(registered, manifest, environment, registered["runtime_version"])
                pins.update({f"{name}_profile": slug, f"{name}_revision": revision, f"{name}_contract_sha256": digest})
            params = (*self._scope, plan_id, comparison_id, Jsonb(pins), _canonical(baseline),
                      _canonical(candidate), _canonical(payload))
            if review is None:
                cursor.execute("SELECT ar.bind_object_research(%s,%s,%s,%s,%s::jsonb,%s,%s,%s)", params)
            else:
                if proposal is None:
                    raise PermissionError("An independently reviewed Python proposal is required")
                cursor.execute("SELECT ar.bind_reviewed_object_research(%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s)",
                               (*params, _canonical(proposal.model_dump(mode="json")),
                                _canonical(review.model_dump(mode="json"))))
            return bool(cursor.fetchone()[0])

    @staticmethod
    def _image_claim_present(cursor):
        cursor.execute("SELECT to_regprocedure('ar.claim_object_research_for_image(uuid,uuid,text,integer,boolean,text)') IS NOT NULL")
        return cursor.fetchone() == (True,)

    def supports_image_claim(self, *, evaluating):
        if not self.has_pinned_runtime_policy:
            return False
        with self._transaction(evaluating=evaluating) as cursor:
            return self._image_claim_present(cursor)

    def _claim(self, owner, lease_seconds, *, evaluating):
        with self._transaction(evaluating=evaluating) as cursor:
            image_claim = self._require_image_claim and self._image_claim_present(cursor)
            if self._require_image_claim and not image_claim:
                return None
            if not image_claim:
                cursor.execute("SELECT to_regprocedure('ar.claim_object_research(uuid,uuid,text,integer,boolean)') IS NOT NULL")
                if cursor.fetchone() != (True,):
                    return None
            if not evaluating and self._native_busy(cursor, lock=True):
                return None
            params = (*self._scope, owner, lease_seconds, evaluating)
            if image_claim:
                cursor.execute("SELECT ar.claim_object_research_for_image(%s,%s,%s,%s,%s,%s)",
                               (*params, self._expected_image_ref))
            else:
                cursor.execute("SELECT ar.claim_object_research(%s,%s,%s,%s,%s)", params)
            claim = cursor.fetchone()[0]
            if claim is None:
                return None
            if claim.get("execution_profile") != OBJECT_EXECUTION_PROFILE:
                raise PermissionError("Unexpected v2 execution profile")
            if not evaluating and set(claim) & _EVALUATOR_FIELDS:
                raise PermissionError("A native worker cannot access evaluator cohort references")
            environment = _scoped_environment(claim, self.scope)
            if self._approved_environment is not None and (
                environment.image_ref != self._expected_image_ref
                or self._approved_environment(cursor, self.scope, environment) is not True
            ):
                raise PermissionError("The claimed workspace environment is not currently approved")
            verify_dataset_object(environment, environment.datasets[0], ObjectRef(**claim["feature_object"]))
            for lane in _LANES:
                manifest = claim[lane]
                profile = claim[f"{lane}_profile"]
                ExperimentalWorkspace.verify_manifest(manifest, expected_version=claim[f"{lane}_version"])
                _lane_profile(profile, manifest, environment, claim["runtime_version"])
                attempt = _expected_attempt(self.scope, claim["plan_id"], claim["comparison_id"], lane)
                if str(attempt) != claim[f"{lane}_attempt_id"]:
                    raise PermissionError("Attempt identity did not match the deterministic cleanup namespace")
            if evaluating:
                self._verify_evaluator_claim(claim, environment)
            return claim

    def _verify_evaluator_claim(self, claim, environment):
        case = ObjectRef(**claim["case_object"])
        split_id = UUID(claim["development_split_id"])
        if (case.bucket != "ar-benchmarks" or not split_id.int or not case.key
                or not isinstance(case.size_bytes, int) or not 1 <= case.size_bytes <= environment.resources.max_evaluation_bytes
                or not isinstance(case.version_id, str) or not 1 <= len(case.version_id) <= 1024
                or not case.version_id.isprintable() or case.version_id.lower() == "null"
                or not isinstance(case.sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", case.sha256)):
            raise PermissionError("Protected development object reference is not authorized")
        for lane in _LANES:
            value = decode_object_metric_lane(claim["pair"][lane], self.scope)
            _verify_object_ref(value.predictions, scope=self.scope, attempt=value.attempt_id, channel="predictions",
                               maximum=environment.resources.max_prediction_bytes)
            if (value.receipt_sha256 != claim[f"{lane}_receipt_sha256"]
                    or str(value.attempt_id) != claim[f"{lane}_attempt_id"]):
                raise ValueError("Stored object receipt did not match the independent digest")

    def _active(self, job_id, owner, fence, *, evaluating):
        with self._transaction(evaluating=evaluating) as cursor:
            cursor.execute("SELECT ar.object_research_active(%s,%s,%s,%s,%s,%s)",
                           (*self._scope, job_id, owner, fence, evaluating))
            return bool(cursor.fetchone()[0])

    def _settle(self, cursor, job_id, owner, fence, result, error, *, evaluating):
        if (result is None) == (error is None):
            raise ValueError("Settle with exactly one of result or error")
        cursor.execute("SELECT ar.finish_object_research(%s,%s,%s,%s,%s,%s,%s::jsonb,%s)",
                       (*self._scope, job_id, owner, fence, evaluating,
                        json.dumps(result, allow_nan=False) if result is not None else None, error))
        return bool(cursor.fetchone()[0])

    def handoff_results(self, job_id, owner, fence, *, results=None, error=None):
        """Publish exact sealed MinIO refs and queue scoring, without a second object upload."""
        if (results is None) == (error is None):
            raise ValueError("Settle with either two successful sealed outputs or a failure code")
        with self._transaction(evaluating=False) as cursor:
            payload = None
            if results is not None:
                cursor.execute("SELECT ar.object_handoff_lease(%s,%s,%s,%s,%s)", (*self._scope, job_id, owner, fence))
                lease = cursor.fetchone()[0]
                if lease is None:
                    return False
                payload = self._receipt_pair(lease, results)
            return self._settle(cursor, job_id, owner, fence, payload, error, evaluating=False)

    def finish_execution(self, job_id, owner, fence, *, receipts=None, error=None):
        return self.handoff_results(job_id, owner, fence, results=receipts, error=error)

    def _receipt_pair(self, lease, results):
        if not isinstance(results, dict) or set(results) != set(_LANES):
            raise ValueError("Both distinct sealed guest outputs are required")
        environment = _scoped_environment(lease, self.scope)
        budget = environment.resources
        bundle = {"pair": {}}
        for lane in _LANES:
            result = results[lane]
            if (type(result) is not ObjectGuestResult or
                    (result.workspace_version_sha256, result.environment_sha256, result.input_sha256)
                    != (lease[f"{lane}_version"], lease["environment_sha256"], lease["input_sha256"])
                    or type(result.command_wall_ns) is not int or not 1 <= result.command_wall_ns <= budget.wall_seconds * 10**9
                    or type(result.console_size_bytes) is not int or not 0 <= result.console_size_bytes <= budget.max_log_bytes
                    or not isinstance(result.console_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", result.console_sha256)):
                raise ValueError("Guest outcome did not match the independently approved exact lease")
            attempt = _expected_attempt(self.scope, lease["plan_id"], lease["comparison_id"], lane)
            if str(attempt) != lease[f"{lane}_attempt_id"]:
                raise PermissionError("Guest result attempt is not the authorized cleanup identity")
            _verify_object_ref(result.prediction_ref, scope=self.scope, attempt=attempt, channel="predictions",
                               maximum=budget.max_prediction_bytes)
            if result.model_ref:
                if budget.max_artifacts != 1:
                    raise PermissionError("No model artifact was approved")
                _verify_object_ref(result.model_ref, scope=self.scope, attempt=attempt, channel="models",
                                   maximum=budget.max_artifact_bytes)
            telemetry = result.sdk_stats
            if (not isinstance(telemetry, dict) or telemetry.keys() - {"vcpu_time_ns", "memory_bytes", "upper_used_bytes"}
                    or any(type(value) is not int or not 1 <= value < 2**63 for value in telemetry.values())):
                raise ValueError("Unexpected nonnumeric telemetry in runner receipt")
            raw = {"attempt_id": str(attempt), "workspace_version_sha256": result.workspace_version_sha256,
                   "environment_sha256": result.environment_sha256, "input_sha256": result.input_sha256,
                   "runtime_version": lease["runtime_version"], "image_digest": lease["image_digest"], "exit_code": 0,
                   "predictions": asdict(result.prediction_ref), "model": asdict(result.model_ref) if result.model_ref else None,
                   "command_wall_ns": result.command_wall_ns, "console_size_bytes": result.console_size_bytes,
                   "console_sha256": result.console_sha256, "sdk_stats": telemetry}
            bundle["pair"][lane] = raw
            bundle[f"{lane}_receipt_sha256"] = decode_object_metric_lane(raw, self.scope).receipt_sha256
        return bundle

    def finish_evaluation(self, job_id, owner, fence, *, scores=None, error=None):
        if scores is not None:
            if type(scores) is not ResearchMetricResult:
                raise TypeError("An independently computed ResearchMetricResult is required")
            all_scores = asdict(scores)
            fields = {"metric", "k", "samples", "baseline_score", "candidate_score",
                      "baseline_receipt_sha256", "candidate_receipt_sha256"}
            scores = {key: all_scores[key] for key in fields}
        with self._transaction(evaluating=True) as cursor:
            return self._settle(cursor, job_id, owner, fence, scores, error, evaluating=True)





