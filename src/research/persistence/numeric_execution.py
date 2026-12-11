"""Scoped durable admission and transport for independently scored numeric research."""

import json
from math import isfinite
import re
from dataclasses import asdict
from hashlib import sha256
from uuid import UUID

from psycopg.types.json import Jsonb

from ..evaluation.research_metrics import (
    MAX_ABS_NUMERIC_VALUE, MAX_CANDIDATES_PER_SAMPLE, MAX_RELEVANCE, MAX_SAMPLES,
    ResearchMetricResult, ResearchMetricSpec, protected_cohort_sha256,
)
from ..experiments.research_environment import ResearchEnvironment
from ..experiments.research_python import RESEARCH_PYTHON_PROFILE, check_approved_research_launch, research_python_packet
from ..kernel import fingerprint
from .execution_profiles import ExecutionProfiles
from .jobs import PostgresJobs
from .restricted_execution import JOB_KIND, RestrictedAdmissionError, RestrictedExecutions
from .restricted_transport import RestrictedTransport


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")



def _validate_cohort(spec, samples, targets, candidates):
    if (not 1 <= len(samples) <= MAX_SAMPLES or len(targets) != len(samples)
            or any(not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,79}", item)
                   for item in samples)
            or len(set(samples)) != len(samples)):
        raise ValueError("Invalid protected sample sequence")
    if spec.k is None:
        if candidates is not None or any(type(value) not in (float, int)
                or not -MAX_ABS_NUMERIC_VALUE <= value <= MAX_ABS_NUMERIC_VALUE or not isfinite(value)
                for value in targets):
            raise ValueError("Regression requires bounded numeric targets only")
        return
    if candidates is None or len(candidates) != len(samples):
        raise ValueError("Ranking needs one public ID universe per sample")
    for universe, grades in zip(candidates, targets, strict=True):
        if (not 1 <= len(universe) <= MAX_CANDIDATES_PER_SAMPLE
                or any(not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,79}", item)
                       for item in universe)
                or len(set(universe)) != len(universe)
                or not isinstance(grades, dict) or not grades or not grades.keys() <= set(universe)
                or any(type(value) is not int or not 0 <= value <= MAX_RELEVANCE for value in grades.values())
                or not any(grades.values())):
            raise ValueError("Invalid bounded protected ranking grades")
def _check_workspaces(claim, scope):
    environment = ResearchEnvironment.verify_provenance(
        claim["environment"], expected_sha256=claim["environment_sha256"],
        workspace_id=scope.workspace_id, project_id=scope.project_id,
    )
    data = claim["public_input"]
    if sha256(data).hexdigest() != claim["input_sha256"]:
        raise ValueError("Numeric public input does not match the approved hash")
    for lane in ("baseline", "candidate"):
        manifest, profile = claim[lane], claim[f"{lane}_profile"]
        check_approved_research_launch(profile, manifest=manifest, environment=environment,
                                       runtime_version=claim["runtime_version"])
        research_python_packet(
            manifest, expected_version=claim[f"{lane}_version"], environment=environment,
            approved_environment_sha256=claim["environment_sha256"], input_bytes=data,
            dataset_id=UUID(claim["dataset_id"]), version_id=UUID(claim["dataset_version_id"]),
            schema_sha256=claim["input_schema_sha256"],
        )
    return environment


class NumericExecutions:
    """Use the existing project-authorized control transaction to request one numeric phase."""

    def __init__(self, connect):
        self._connect = connect

    @staticmethod
    def read(cursor, scope, plan_id):
        cursor.execute("SELECT to_regprocedure('ar.read_numeric_research(uuid,uuid,uuid)') IS NOT NULL")
        present = cursor.fetchone()
        if not present or not present[0]:
            return None
        cursor.execute("SELECT ar.read_numeric_research(%s,%s,%s)", (scope.workspace_id, scope.project_id, plan_id))
        return cursor.fetchone()[0]

    def admit(self, cursor, scope, plan_id, comparison_id, *, actor_id, execution_seconds, runtime_ready=False):
        if type(execution_seconds) is not int or not 10 <= execution_seconds <= 600:
            raise RestrictedAdmissionError("invalid_execution_budget")
        identity = (scope.workspace_id, scope.project_id, plan_id)
        cursor.execute("SELECT to_regprocedure('ar.numeric_admission_pins(uuid,uuid,uuid,uuid)') IS NOT NULL")
        present = cursor.fetchone()
        if not present or not present[0]:
            raise RestrictedAdmissionError("numeric_admission_not_migrated")
        cursor.execute("SELECT 1 FROM ar.research_runs WHERE (workspace_id,project_id,plan_id)=(%s,%s,%s)"
                       " FOR UPDATE", identity)
        if cursor.fetchone() is None:
            raise RestrictedAdmissionError("objective_run_missing")
        existing = self.read(cursor, scope, plan_id)
        if existing is not None:
            if str(existing["comparison_id"]) != str(comparison_id):
                raise RestrictedAdmissionError("different_candidate_already_admitted")
            return existing
        if runtime_ready is not True or not RestrictedExecutions.runtime_ready(cursor, scope):
            raise RestrictedAdmissionError("numeric_runtime_not_ready")
        cursor.execute("SELECT 1 FROM ar.restricted_execution_phases WHERE (workspace_id,project_id,plan_id)=(%s,%s,%s)",
                       identity)
        if cursor.fetchone() is not None:
            raise RestrictedAdmissionError("different_candidate_already_admitted")
        cursor.execute("SELECT ar.numeric_admission_pins(%s,%s,%s,%s)", (*identity, comparison_id))
        pins = cursor.fetchone()[0]
        if pins is None:
            raise RestrictedAdmissionError("numeric_binding_missing")
        cursor.execute("""
            SELECT r.investigation_evidence, b.baseline_version, b.candidate_version
            FROM ar.research_runs r JOIN ar.restricted_execution_bindings b USING (workspace_id,project_id,plan_id)
            WHERE (r.workspace_id,r.project_id,r.plan_id,b.id)=(%s,%s,%s,%s)
        """, (*identity, comparison_id))
        row = cursor.fetchone()
        from ..orchestration.objective_completeness import execution_pair_has_complete_structure
        if row is None or not execution_pair_has_complete_structure(row[0], row[1:]):
            raise RestrictedAdmissionError("objective_workspace_incomplete")
        seconds = min(execution_seconds, pins["max_seconds"])
        queue = PostgresJobs(self._connect, scope)
        job = queue._enqueue(cursor, f"research:{plan_id}:restricted:{comparison_id}", JOB_KIND,
                             {"comparison_id": str(comparison_id)}, max_attempts=1)
        cursor.execute("""
            WITH timer AS (SELECT clock_timestamp() AS started)
            INSERT INTO ar.restricted_execution_phases
               (workspace_id,project_id,plan_id,comparison_id,approved_by,execution_job_id,created_at,deadline)
            SELECT %s,%s,%s,%s,%s,%s,started,started+make_interval(secs=>%s) FROM timer
        """, (*identity, comparison_id, actor_id, job.id, seconds))
        return self.read(cursor, scope, plan_id)


_PROTECTED = frozenset({"metric", "k", "protected_cohort_sha256", "sample_ids", "protected_labels",
                       "public_candidate_ids", "pair", "baseline_receipt_sha256", "candidate_receipt_sha256"})


class NumericTransport(RestrictedTransport):
    """Use restricted worker roles and cleanup, but only claim registered numeric comparisons."""

    def bind_comparison(self, plan_id, comparison_id, *, baseline_profile, candidate_profile,
                        baseline, candidate, environment, public_input, spec, sample_ids,
                        protected_labels, public_candidate_ids=None):
        """Pin both exact registered lane profiles, with private data held only by the evaluator."""
        if not isinstance(environment, ResearchEnvironment) or not isinstance(spec, ResearchMetricSpec):
            raise TypeError("Validated environment and metric specification are required")
        if not isinstance(public_input, bytes) or not 1 <= len(public_input) <= 4096:
            raise ValueError("Numeric public input must be bounded canonical JSON bytes")
        if len(environment.datasets) != 1:
            raise ValueError("Exactly one approved development dataset is required")
        dataset = environment.datasets[0]
        if dataset.purpose != "development_features":
            raise PermissionError("Only the approved development features can be sent to the runner")
        input_sha = sha256(public_input).hexdigest()
        candidates = None if public_candidate_ids is None else [sorted(items) for items in public_candidate_ids]
        pins = {"metric": spec.metric, "k": spec.k, "sample_ids": list(sample_ids),
                "protected_labels": list(protected_labels), "public_candidate_ids": candidates}
        _validate_cohort(spec, pins["sample_ids"], pins["protected_labels"], candidates)
        pins["protected_cohort_sha256"] = protected_cohort_sha256(
            spec=spec, input_sha256=input_sha, sample_ids=pins["sample_ids"],
            protected_labels=pins["protected_labels"], public_candidate_ids=candidates,
        )
        check = {"environment": environment.provenance(), "environment_sha256": environment.environment_sha256,
                 "input_sha256": input_sha, "public_input": public_input, "dataset_id": str(dataset.dataset_id),
                 "dataset_version_id": str(dataset.version_id), "input_schema_sha256": dataset.schema_sha256,
                 "baseline": baseline, "candidate": candidate, "baseline_version": baseline["version_sha256"],
                 "candidate_version": candidate["version_sha256"]}
        with self._transaction(evaluating=True) as cursor:
            for lane, (slug, revision, digest) in (("baseline", baseline_profile), ("candidate", candidate_profile)):
                profile = ExecutionProfiles.resolve(cursor, self.scope, slug, revision)
                if (profile is None or profile["contract_sha256"] != digest
                        or profile["evaluator_adapter"] != "numeric-metrics"):
                    return False
                pins.update({f"{lane}_profile": slug, f"{lane}_revision": revision, f"{lane}_contract_sha256": digest})
                check[f"{lane}_profile"] = profile
            check["runtime_version"] = check["baseline_profile"]["runtime_version"]
            _check_workspaces(check, self.scope)
            environment_artifact = environment.provenance()
            environment_artifact.pop("environment_sha256")
            cursor.execute("SELECT ar.bind_numeric_research(%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s)",
                           (*self._scope, plan_id, comparison_id, Jsonb(pins), _canonical(baseline),
                            _canonical(candidate), _canonical(environment_artifact), public_input))
            return bool(cursor.fetchone()[0])

    def _claim(self, owner, lease_seconds, *, evaluating):
        with self._transaction(evaluating=evaluating) as cursor:
            query = "SELECT to_regprocedure('ar.claim_numeric_research(uuid,uuid,text,integer,boolean)') IS NOT NULL"
            cursor.execute(query)
            present = cursor.fetchone()
            if not present or not present[0] or (not evaluating and self._native_busy(cursor, lock=True)):
                return None
            cursor.execute("SELECT ar.claim_numeric_research(%s,%s,%s,%s,%s)",
                           (*self._scope, owner, lease_seconds, evaluating))
            claim = cursor.fetchone()[0]
            if claim is None:
                return None
            if claim.get("execution_profile") != RESEARCH_PYTHON_PROFILE:
                raise PermissionError("Unexpected numeric execution profile")
            if not evaluating and set(claim) & _PROTECTED:
                raise PermissionError("Protected metric inputs must not reach the native runner")
            claim["public_input"] = bytes.fromhex(claim.pop("public_input_hex"))
            _check_workspaces(claim, self.scope)
            if evaluating:
                for lane in ("baseline", "candidate"):
                    key = f"{lane}_profile"
                    pins = claim[key]
                    authorized = ExecutionProfiles.resolve(cursor, self.scope, pins["profile"], pins["revision"])
                    if (not authorized or authorized["contract_sha256"] != pins["contract_sha256"]
                            or authorized["evaluator_adapter"] != "numeric-metrics"):
                        raise PermissionError("Numeric evaluator approval no longer matches")
                    claim[key] = pins | {"evaluator_adapter": authorized["evaluator_adapter"]}
                spec = ResearchMetricSpec(claim["metric"], claim["k"])
                digest = protected_cohort_sha256(
                    spec=spec, input_sha256=claim["input_sha256"], sample_ids=claim["sample_ids"],
                    protected_labels=claim["protected_labels"], public_candidate_ids=claim["public_candidate_ids"],
                )
                if digest != claim["protected_cohort_sha256"]:
                    raise ValueError("Private metric cohort does not match its approved hash")
                for lane in ("baseline", "candidate"):
                    if fingerprint(claim["pair"][lane]) != claim[f"{lane}_receipt_sha256"]:
                        raise ValueError("Numeric receipt did not match its durable digest")
            return claim

    def _active(self, job_id, owner, fence, *, evaluating):
        with self._transaction(evaluating=evaluating) as cursor:
            cursor.execute("SELECT ar.numeric_research_active(%s,%s,%s,%s,%s,%s)",
                           (*self._scope, job_id, owner, fence, evaluating))
            return bool(cursor.fetchone()[0])

    def _finish(self, job_id, owner, fence, result, error, *, evaluating):
        if (result is None) == (error is None):
            raise ValueError("Settle with exactly one of result or error")
        with self._transaction(evaluating=evaluating) as cursor:
            cursor.execute("SELECT ar.finish_numeric_research(%s,%s,%s,%s,%s,%s,%s::jsonb,%s)",
                           (*self._scope, job_id, owner, fence, evaluating,
                            json.dumps(result, allow_nan=False) if result is not None else None, error))
            return bool(cursor.fetchone()[0])

    def finish_evaluation(self, job_id, owner, fence, *, scores=None, error=None):
        if isinstance(scores, ResearchMetricResult):
            scores = asdict(scores)
        if scores is not None:
            fields = {"metric", "k", "samples", "baseline_score", "candidate_score",
                      "baseline_receipt_sha256", "candidate_receipt_sha256"}
            if not isinstance(scores, dict) or fields - scores.keys():
                raise ValueError("Exact aggregate metric and receipt digests are required")
            scores = {key: scores[key] for key in fields}
        return self._finish(job_id, owner, fence, scores, error, evaluating=True)

