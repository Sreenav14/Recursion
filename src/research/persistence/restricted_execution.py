"""Durable, scoped admission for the closed integer-decision comparison lane."""

from dataclasses import dataclass
import re

from ..orchestration.restricted_admission import restricted_workspace_versions
from .jobs import PostgresJobs
from .restricted_transport import RestrictedTransport

JOB_KIND = "restricted_candidate_execute"
MAX_EXECUTION_SECONDS = 600
MIN_EXECUTION_SECONDS = 10


@dataclass(frozen=True)
class RestrictedAdmissionError(ValueError):
    reason: str

    @property
    def code(self):
        return self.reason


class RestrictedExecutions:
    """The caller supplies an already authorized and workspace-scoped database transaction."""

    def __init__(self, connect):
        self._connect = connect

    @staticmethod
    def _schema_ready(cursor):
        cursor.execute("SELECT to_regclass('ar.restricted_cohorts') IS NOT NULL")
        row = cursor.fetchone()
        return bool(row and row[0])

    @staticmethod
    def runtime_ready(cursor, scope):
        cursor.execute("SELECT to_regprocedure('ar.restricted_runtime_ready(uuid,uuid)') IS NOT NULL")
        row = cursor.fetchone()
        if not row or not row[0]:
            return False
        cursor.execute("SELECT ar.restricted_runtime_ready(%s,%s)", (scope.workspace_id, scope.project_id))
        return bool(cursor.fetchone()[0])

    @staticmethod
    def read(cursor, scope, plan_id, *, comparison_id=None):
        cursor.execute("""
            SELECT phase.comparison_id, b.candidate_version, phase.execution_job_id,
                   CASE WHEN j.status = 'succeeded' AND scoring.status IN ('queued', 'running') THEN 'scoring'
                        WHEN j.status = 'succeeded' THEN coalesce(scoring.status, 'reconciling')
                        ELSE j.status END,
                   phase.deadline, coalesce(scoring.last_error_code, j.last_error_code),
                   phase.deadline <= clock_timestamp()
            FROM ar.restricted_execution_phases phase
            JOIN ar.restricted_execution_bindings b
              ON (phase.workspace_id, phase.project_id, phase.plan_id, phase.comparison_id)
                 = (b.workspace_id, b.project_id, b.plan_id, b.id)
            JOIN ar.jobs j ON (phase.workspace_id, phase.project_id, phase.execution_job_id)
                 = (j.workspace_id, j.project_id, j.id)
            LEFT JOIN ar.restricted_execution_receipts receipt
                ON (receipt.workspace_id, receipt.project_id, receipt.execution_job_id)
                    = (phase.workspace_id, phase.project_id, phase.execution_job_id)
            LEFT JOIN ar.jobs scoring ON (scoring.workspace_id, scoring.project_id, scoring.id)
                = (receipt.workspace_id, receipt.project_id, receipt.evaluation_job_id)
            WHERE (phase.workspace_id, phase.project_id, phase.plan_id) = (%s, %s, %s)
            AND (%s::uuid IS NULL OR phase.comparison_id=%s)
            ORDER BY phase.created_at DESC,phase.comparison_id LIMIT 1
        """, (scope.workspace_id, scope.project_id, plan_id, comparison_id, comparison_id))
        row = cursor.fetchone()
        if row is None:
            return None
        view = dict(zip(("comparison_id", "workspace_version_sha256", "job_id", "status", "deadline",
                         "reason"), row[:-1], strict=True))
        if row[-1] and view["status"] in ("queued", "running", "scoring", "reconciling"):
            view.update(status="blocked", reason="execution_deadline_expired")
        if view["status"] == "succeeded":
            scores = RestrictedTransport.read_scores_for_comparison(cursor, scope, plan_id, view["comparison_id"])
            if scores is None:
                view.update(status="reconciling", reason="verification_missing")
            else:
                view["result"] = scores
        return view

    @staticmethod
    def _pin(cursor, scope, plan_id, version=None, *, lock=False):
        sql = """
            SELECT r.plan_sha256, i.plan_sha256, r.objective_review, r.control_state,
                   r.investigation_evidence, investigation.status, experiment.status,
                   EXISTS (SELECT FROM ar.research_intakes successor
                       WHERE (successor.workspace_id, successor.project_id, successor.supersedes_plan_id)
                             = (r.workspace_id, r.project_id, r.plan_id))
            FROM ar.research_runs r
            JOIN ar.research_intakes i ON (r.workspace_id, r.project_id, r.plan_id)
                 = (i.workspace_id, i.project_id, i.id)
            JOIN ar.jobs investigation ON (r.workspace_id, r.project_id, r.investigation_job_id)
                 = (investigation.workspace_id, investigation.project_id, investigation.id)
            JOIN ar.jobs experiment ON (r.workspace_id, r.project_id, r.experiment_job_id)
                 = (experiment.workspace_id, experiment.project_id, experiment.id)
            WHERE (r.workspace_id, r.project_id, r.plan_id) = (%s, %s, %s)
        """
        identity = (scope.workspace_id, scope.project_id, plan_id)
        cursor.execute(sql + (" FOR UPDATE OF r" if lock else ""), identity)
        run = cursor.fetchone()
        if run is None:
            raise RestrictedAdmissionError("objective_run_missing")
        pin, current, objective, control, evidence, investigation, experiment, superseded = run
        if superseded or pin != current:
            raise RestrictedAdmissionError("research_plan_changed")
        if not objective or control != "running" or investigation != "succeeded" or experiment != "succeeded":
            raise RestrictedAdmissionError("original_research_not_settled")
        if not isinstance(evidence, dict) or evidence.get("execution_status") != "blocked":
            raise RestrictedAdmissionError("original_execution_not_blocked")
        manifests = evidence.get("experimental_workspaces")
        if not isinstance(manifests, list) or len(manifests) < 2 or not all(isinstance(m, dict) for m in manifests):
            raise RestrictedAdmissionError("comparison_workspaces_missing")
        cursor.execute("""
            SELECT id, baseline_version, candidate_version, max_seconds, feature_names,
                   coalesce(to_jsonb(binding)->>'execution_profile','integer-decision-v1')
            FROM ar.restricted_execution_bindings binding
            WHERE EXISTS (SELECT 1 FROM ar.restricted_cohorts cohort
                WHERE (cohort.workspace_id,cohort.project_id,cohort.plan_id,cohort.comparison_id)
                    = (binding.workspace_id,binding.project_id,binding.plan_id,binding.id))
                AND (workspace_id, project_id, plan_id, plan_sha256) = (%s, %s, %s, %s)
                AND (%s::text IS NULL OR candidate_version = %s)
            ORDER BY id LIMIT 2
        """, (*identity, pin, version, version))
        bindings = cursor.fetchall()
        if len(bindings) != 1:
            raise RestrictedAdmissionError("evaluator_binding_missing" if not bindings else "candidate_selection_required")
        comparison_id, baseline_version, candidate_version, max_seconds, feature_names, *profiles = bindings[0]
        from ..orchestration.objective_completeness import execution_pair_has_complete_structure

        if not execution_pair_has_complete_structure(evidence, (baseline_version, candidate_version)):
            raise RestrictedAdmissionError("objective_workspace_incomplete")
        profile = profiles[0] if profiles else "integer-decision-v1"
        if profile == "integer-decision-v1":
            eligible = restricted_workspace_versions(evidence, tuple(feature_names))
        elif profile == "python-decision-v1":
            from ..orchestration.python_admission import python_workspace_versions

            eligible = python_workspace_versions(evidence)
        else:
            raise RestrictedAdmissionError("unsupported_execution_profile")
        if baseline_version not in eligible or candidate_version not in eligible:
            raise RestrictedAdmissionError("unsupported_candidate_manifest")
        return comparison_id, candidate_version, max_seconds

    def readiness(self, cursor, scope, plan_id, *, runtime_ready=False):
        if not self._schema_ready(cursor):
            return {"status": "blocked", "reason": "restricted_admission_not_migrated"}
        existing = self.read(cursor, scope, plan_id)
        if existing is not None:
            return existing
        try:
            _, version, max_seconds = self._pin(cursor, scope, plan_id)
        except RestrictedAdmissionError as exc:
            return {"status": "blocked", "reason": exc.reason}
        if runtime_ready is not True:
            return {"status": "blocked", "reason": "restricted_runtime_not_ready", "workspace_version_sha256": version}
        return {"status": "eligible", "workspace_version_sha256": version, "max_execution_seconds": max_seconds}

    @staticmethod
    def _automatic_schema_ready(cursor):
        cursor.execute("SELECT to_regclass('ar.restricted_auto_admissions') IS NOT NULL")
        row = cursor.fetchone()
        return bool(row and row[0])

    def arm_automatic(self, cursor, scope, plan_id, *, actor_id, execution_seconds):
        """Persist explicit opt-in in the transaction that creates the original run."""
        if (type(execution_seconds) is not int
                or not MIN_EXECUTION_SECONDS <= execution_seconds <= MAX_EXECUTION_SECONDS):
            raise RestrictedAdmissionError("invalid_execution_budget")
        if not self._automatic_schema_ready(cursor):
            raise RestrictedAdmissionError("automatic_admission_not_migrated")
        cursor.execute("""
            INSERT INTO ar.restricted_auto_admissions
                (workspace_id,project_id,plan_id,plan_sha256,approved_by,max_execution_seconds,deadline)
            SELECT workspace_id,project_id,plan_id,plan_sha256,approved_by,%s,work_deadline
            FROM ar.research_runs
            WHERE (workspace_id,project_id,plan_id,approved_by)=(%s,%s,%s,%s)
                AND approved_at >= transaction_timestamp()
                AND objective_review AND stage_limit >= 3
                AND investigation_evidence IS NULL AND experiment_evidence IS NULL
                AND work_deadline > clock_timestamp() + interval '10 seconds'
            RETURNING plan_id
        """, (execution_seconds, scope.workspace_id, scope.project_id, plan_id, actor_id))
        if cursor.fetchone() is None:
            raise RestrictedAdmissionError("automatic_admission_requires_new_approval")
        return True

    def admit_next_automatic(self, cursor, scope):
        """Admit one eligible, independently bound candidate without re-opening research."""
        if not self._automatic_schema_ready(cursor) or not self.runtime_ready(cursor, scope):
            return None
        cursor.execute("""
            SELECT author.plan_id,author.approved_by,author.max_execution_seconds,author.deadline
            FROM ar.restricted_auto_admissions author
            JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
            JOIN ar.jobs investigation
                ON (r.workspace_id,r.project_id,r.investigation_job_id)
                    =(investigation.workspace_id,investigation.project_id,investigation.id)
            JOIN ar.jobs criteria
                ON (r.workspace_id,r.project_id,r.experiment_job_id)=(criteria.workspace_id,criteria.project_id,criteria.id)
            WHERE (author.workspace_id,author.project_id)=(%s,%s)
                AND author.plan_sha256 = r.plan_sha256 AND author.approved_by = r.approved_by
                AND author.deadline = r.work_deadline AND author.deadline > clock_timestamp() + interval '10 seconds'
                AND r.control_state = 'running' AND r.objective_review
                AND r.investigation_evidence->>'execution_status' = 'blocked'
                AND investigation.status='succeeded' AND criteria.status='succeeded'
                AND NOT EXISTS (SELECT FROM ar.restricted_execution_phases phase
                    WHERE (phase.workspace_id,phase.project_id,phase.plan_id)
                        =(author.workspace_id,author.project_id,author.plan_id))
                AND EXISTS (
                    SELECT FROM ar.restricted_execution_bindings b
                    JOIN ar.restricted_cohorts cohort
                        ON (b.workspace_id,b.project_id,b.plan_id,b.id)
                            =(cohort.workspace_id,cohort.project_id,cohort.plan_id,cohort.comparison_id)
                    WHERE (b.workspace_id,b.project_id,b.plan_id,b.plan_sha256)
                            =(author.workspace_id,author.project_id,author.plan_id,author.plan_sha256)
                )
            ORDER BY author.deadline,author.plan_id LIMIT 8 FOR UPDATE OF r SKIP LOCKED
        """, (scope.workspace_id, scope.project_id))
        for plan_id, actor_id, seconds, deadline in cursor.fetchall():
            try:
                _, version, _ = self._pin(cursor, scope, plan_id)
            except RestrictedAdmissionError:
                continue
            return self.admit(cursor, scope, plan_id, version, actor_id=actor_id, execution_seconds=seconds,
                              runtime_ready=True, clamp_to_binding=True, deadline_cap=deadline)
        return None
    def admit_next_successor(self, cursor, scope):
        """Queue iteration two only after an independent evaluator has bound the exact proposal."""
        cursor.execute("SELECT to_regclass('ar.restricted_successor_bindings') IS NOT NULL")
        present = cursor.fetchone()
        if not present or not present[0] or not self.runtime_ready(cursor, scope):
            return None
        cursor.execute("""
            SELECT sb.plan_id,sb.next_comparison_id,a.approved_by,a.deadline,
                   least(a.max_execution_seconds,b.max_seconds),b.candidate_version
            FROM ar.restricted_successor_bindings sb
            JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
            JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
            JOIN ar.restricted_feedback feedback USING (workspace_id,project_id,plan_id)
            JOIN ar.restricted_execution_bindings b
                ON (b.workspace_id,b.project_id,b.plan_id,b.id) =
                   (sb.workspace_id,sb.project_id,sb.plan_id,sb.next_comparison_id)
            JOIN ar.restricted_cohorts c
                ON (c.workspace_id,c.project_id,c.plan_id,c.comparison_id) =
                   (sb.workspace_id,sb.project_id,sb.plan_id,sb.next_comparison_id)
            JOIN ar.restricted_execution_phases prior
                ON (prior.workspace_id,prior.project_id,prior.plan_id,prior.comparison_id) =
                   (sb.workspace_id,sb.project_id,sb.plan_id,sb.first_comparison_id) AND prior.iteration=1
            WHERE (sb.workspace_id,sb.project_id)=(%s,%s)
                AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
                AND b.plan_sha256=r.plan_sha256 AND r.stage_limit>=4 AND r.control_state='running'
                AND feedback.action='revision_proposed' AND feedback.comparison_id=sb.first_comparison_id
                AND feedback.proposal->>'version_sha256'=b.candidate_version
                AND a.deadline>clock_timestamp() + interval '10 seconds'
                AND NOT EXISTS (SELECT FROM ar.restricted_execution_phases latest
                    WHERE (latest.workspace_id,latest.project_id,latest.plan_id,latest.iteration)
                        =(sb.workspace_id,sb.project_id,sb.plan_id,2))
                AND NOT EXISTS (SELECT FROM ar.research_intakes successor
                    WHERE (successor.workspace_id,successor.project_id,successor.supersedes_plan_id)
                        =(sb.workspace_id,sb.project_id,sb.plan_id))
            ORDER BY a.deadline,sb.plan_id LIMIT 1 FOR UPDATE OF r SKIP LOCKED
        """, (scope.workspace_id, scope.project_id))
        successor = cursor.fetchone()
        if not successor:
            return None
        plan, comparison, actor_id, deadline, seconds, version = successor
        queue = PostgresJobs(self._connect, scope)
        job = queue._enqueue(cursor, f"research:{plan}:restricted:{comparison}", JOB_KIND,
                             {"comparison_id": str(comparison)}, max_attempts=1)
        cursor.execute("""
            WITH timer AS (SELECT clock_timestamp() AS started)
            INSERT INTO ar.restricted_execution_phases
                (workspace_id,project_id,plan_id,iteration,comparison_id,approved_by,execution_job_id,created_at,deadline)
            SELECT %s,%s,%s,2,%s,%s,%s,started,least(started+make_interval(secs=>%s),%s) FROM timer
        """, (scope.workspace_id, scope.project_id, plan, comparison, actor_id, job.id, seconds, deadline))
        return self.read(cursor, scope, plan)
    def admit(self, cursor, scope, plan_id, workspace_version_sha256, *, actor_id, execution_seconds,
              runtime_ready=False, clamp_to_binding=False, deadline_cap=None):
        """Admit one phase, or return its previous result on retries without requeueing."""
        if not isinstance(workspace_version_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", workspace_version_sha256):
            raise RestrictedAdmissionError("invalid_workspace_pin")
        if (type(execution_seconds) is not int
                or not MIN_EXECUTION_SECONDS <= execution_seconds <= MAX_EXECUTION_SECONDS):
            raise RestrictedAdmissionError("invalid_execution_budget")
        if not self._schema_ready(cursor):
            raise RestrictedAdmissionError("restricted_admission_not_migrated")
        current, _, maximum = self._pin(cursor, scope, plan_id, workspace_version_sha256, lock=True)
        existing = self.read(cursor, scope, plan_id)
        if existing is not None:
            if existing["comparison_id"] != current:
                prior = self.read(cursor, scope, plan_id, comparison_id=current)
                if prior is None:
                    raise RestrictedAdmissionError("different_candidate_already_admitted")
                return prior
            return existing
        if runtime_ready is not True:
            raise RestrictedAdmissionError("restricted_runtime_not_ready")
        if execution_seconds > maximum:
            if clamp_to_binding is not True:
                raise RestrictedAdmissionError("execution_budget_exceeds_approval")
            execution_seconds = maximum
        queue = PostgresJobs(self._connect, scope)
        job = queue._enqueue(cursor, f"research:{plan_id}:restricted:{current}", JOB_KIND,
                             {"comparison_id": str(current)}, max_attempts=1)
        identity = (scope.workspace_id, scope.project_id, plan_id, current, actor_id, job.id, execution_seconds)
        if deadline_cap is None:
            cursor.execute("""
                WITH timer AS (SELECT clock_timestamp() AS started)
                INSERT INTO ar.restricted_execution_phases
                   (workspace_id, project_id, plan_id, comparison_id, approved_by, execution_job_id, created_at, deadline)
                SELECT %s, %s, %s, %s, %s, %s, started, started + make_interval(secs => %s) FROM timer
            """, identity)
        else:
            # Intentionally let the transaction roll back the new job if the original run
            # clock passes during admission; the phase CHECK rejects a past deadline.
            cursor.execute("""
                WITH timer AS (SELECT clock_timestamp() AS started)
                INSERT INTO ar.restricted_execution_phases
                   (workspace_id, project_id, plan_id, comparison_id, approved_by, execution_job_id, created_at, deadline)
                SELECT %s, %s, %s, %s, %s, %s, started, least(started + make_interval(secs => %s), %s) FROM timer
            """, (*identity, deadline_cap))
        return self.read(cursor, scope, plan_id)



