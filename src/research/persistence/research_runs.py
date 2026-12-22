"""Approve and run registered experiments and static repository reviews."""

from contextlib import nullcontext
import json
import os

from ..evaluation.repository_fixtures import DEFAULT_FIXTURE, FIXTURES
from ..kernel import Problem, fingerprint
from ..knowledge.project_evidence import ProjectEvidenceUnavailable
from ..kernel.research_contracts import (ObjectiveModelBudget, ResearchAgentActivity, ResearchLane, ResearchLaneEvent,
                                         ResearchModelStep, ResearchRun, ResearchWorkLimits, RestrictedExecutionView,
                                         ReviewedObjective)
from ..orchestration.repository_review import follow_up_repository, repository_review_fingerprint, review_repository
from ..orchestration.research_coordinator import experiment_successor, repository_successor, work_stop_reason
from ..orchestration.objective_plan import OBJECTIVE_METHODS
from ..intelligence.gateway_errors import GatewayError, OperationUncertainError, PolicyDeniedError, ProviderDispatchError, ProviderRateLimit, QuotaExhausted, UnknownQuotaLimit
from .jobs import PostgresJobs
from .research_intake import require_current_plan
from .research_memory import research_memory
from .objective_model_calls import ObjectiveModelPaused
from .sandbox_fixtures import read_sandbox_fixtures
from .research_notifications import enqueue_research_initiation
from .restricted_execution import RestrictedAdmissionError, RestrictedExecutions

FIXTURE_LANES = ("investigation", "experiment")
ACTIVE_JOBS = ("queued", "running", "reconciling")
CONTROL_TRANSITIONS = {
    "pause": ({"running"}, "paused"),
    "resume": ({"paused"}, "running"),
    "cancel": ({"running", "paused"}, "cancelled"),
}


class _ObjectiveRuntimeUnavailable(PolicyDeniedError):
    """The claimed objective job has no configured model runtime on this worker."""


def _job_type(lane):
    return f"repository_fixture_{lane}"


def _live_study_limits(saved, budget: ObjectiveModelBudget, *, restricted: bool):
    """Forecast only the default live investigation deadline at first approval."""
    if saved is not None:
        return saved
    # The existing ten-minute window covers planning, three specialists and
    # one revision with one concise retry each at the default minute per call.
    # Additional rounds share the same call ceiling. A forecast never grants
    # additional calls, stages, spending or restricted execution time.
    attempts = 2 * (1 + 3 + budget.max_iterations)
    if budget.max_calls is not None:
        attempts = min(attempts, budget.max_calls)
    seconds = 600 if restricted else max(600, attempts * 60)
    return ResearchWorkLimits(max_stages=3, max_elapsed_seconds=seconds)


_RESTRICTED_REASONS = {
    "object_review_policy_missing": "No independent policy matches this proposal's dataset, reference baseline, metric and resource profile in this project. Ask the independent evaluator to approve a matching development contract.",
    "object_review_runtime_unapproved": "The requested image or resource profile does not match an evaluator-approved runtime. Use a supported runtime request or seek approval for the exact environment.",
    "object_review_baseline_unavailable": "No active independently approved reference baseline matches the proposed evaluation. The evaluator must register or restore an exact baseline.",
    "object_review_candidate_unapproved": "The generated workspace is waiting for independent approval of its exact version. The experiment will queue automatically once it is approved and the scoped workers are ready.",
    "object_review_candidate_ambiguous": "More than one exact candidate comparison meets the policy. An independent reviewer must narrow it to one before execution.",
    "object_review_pins_invalid": "The proposed evaluation pins failed independent validation. Check the retained candidate, baseline and evaluator contract before retrying.",
    "object_review_binding_pending": "The evaluator found compatible approved inputs but could not yet bind the comparison to this active plan. Check the plan deadline and runtime readiness.",
    "object_evaluation_review_required": "An independent reviewer must approve the exact dataset, baseline, metric, and candidate before this run can queue.",
    "object_evaluation_proposal_missing": "This plan did not produce a valid evaluation proposal. Revise the plan before requesting experiment approval.",
    "object_candidate_missing": "No executable candidate was generated. Revise the implementation requirements before requesting experiment approval.",
    "comparison_rejected": "The sandbox comparison did not produce a valid execution receipt. No independent score was recorded.",
    "verification_missing": "Execution ended without independently verified evidence.",
    "object_runtime_not_ready": "The object-backed runner and independent evaluator are not both ready for this approved image.",
    "object_workspace_not_approved": "The exact object-backed workspace comparison is not independently approved for this plan.",
    "object_candidate_ambiguous": "More than one object-backed comparison is approved. Select an exact workspace version.",
    "object_binding_missing": "This object-backed comparison is no longer independently approved.",
    "objective_workspace_incomplete": "No generated candidate passed the pre-sandbox checks. Inspect candidate completeness for missing files, symbols, or approved resource bindings.",
    "restricted_admission_not_migrated": "This database does not have the restricted execution phase installed.",
    "execution_deadline_expired": "The experiment deadline passed without a verified result. The record is retained for reconciliation.",
    "restricted_runtime_not_ready": "The scoped sandbox worker and independent evaluator are not ready for this plan.",
    "evaluator_binding_missing": "No independent evaluator has approved this plan's benchmark and candidate.",
    "comparison_workspaces_missing": "This run has no pinned baseline and candidate pair for restricted execution.",
    "candidate_selection_required": "More than one candidate is registered. An exact comparison must be selected.",
    "pinned_workspace_missing": "The evaluator's pinned workspace version is no longer in this run.",
    "unsupported_candidate_manifest": "The selected workspace does not fit the restricted decision profile.",
    "research_plan_changed": "This plan was superseded. Its experiment cannot be launched from the old plan.",
    "original_research_not_settled": "Wait for the original investigation and criteria review to finish.",
    "original_execution_not_blocked": "This run is not eligible for a separate restricted execution phase.",
    "execution_budget_exceeds_approval": "The requested execution exceeds the evaluator-approved deadline.",
    "different_candidate_already_admitted": "A different candidate already has an execution phase for this plan.",
}


def _execution_message(code):
    return _RESTRICTED_REASONS.get(code, "Restricted experimentation is not ready for this run.")


def _registered_feedback_pending(cursor, scope, plan_id):
    """Read only orchestration metadata so the client keeps polling between verified rounds."""
    cursor.execute("""
        SELECT CASE
            WHEN r.control_state <> 'running' OR r.work_deadline <= clock_timestamp()
              OR investigation.status IN ('failed','cancelled') THEN false
            WHEN final.plan_id IS NOT NULL OR coalesce(first.action, '') IN ('confirmation_needed','retain_baseline') THEN false
            WHEN EXISTS (
                SELECT FROM ar.jobs j
                WHERE (j.workspace_id,j.project_id)=(r.workspace_id,r.project_id)
                  AND j.job_type='restricted_model_revision'
                  AND j.payload->>'plan_id'=r.plan_id::text AND j.status IN ('failed','cancelled')
            ) THEN false
            WHEN phase.iteration=2 THEN phase.status NOT IN ('failed','cancelled')
            WHEN phase.iteration=1 AND phase.status IN ('failed','cancelled') THEN false
            WHEN phase.iteration=1 AND r.stage_limit<4 AND phase.status='succeeded' THEN false
            WHEN phase.iteration IS NULL THEN
                r.investigation_evidence IS NULL OR
                jsonb_array_length(coalesce(r.investigation_evidence->'experimental_workspaces', '[]'::jsonb))>=2
            ELSE true END
        FROM ar.research_runs r
        JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
        JOIN ar.restricted_auto_admissions a
          ON (a.workspace_id,a.project_id,a.plan_id)=(r.workspace_id,r.project_id,r.plan_id)
        LEFT JOIN ar.restricted_feedback first
          ON (first.workspace_id,first.project_id,first.plan_id)=(r.workspace_id,r.project_id,r.plan_id)
        LEFT JOIN ar.restricted_final_feedback final
          ON (final.workspace_id,final.project_id,final.plan_id)=(r.workspace_id,r.project_id,r.plan_id)
        JOIN ar.jobs investigation ON (investigation.workspace_id,investigation.project_id,investigation.id)
                                   =(r.workspace_id,r.project_id,r.investigation_job_id)
        LEFT JOIN LATERAL (
            SELECT phase.iteration, coalesce(score_job.status,exec_job.status) AS status
            FROM ar.restricted_execution_phases phase
            JOIN ar.jobs exec_job ON (exec_job.workspace_id,exec_job.project_id,exec_job.id)
                                 =(phase.workspace_id,phase.project_id,phase.execution_job_id)
            LEFT JOIN ar.restricted_execution_receipts receipt
                ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id)
                   =(phase.workspace_id,phase.project_id,phase.execution_job_id)
            LEFT JOIN ar.jobs score_job
                ON (score_job.workspace_id,score_job.project_id,score_job.id)
                   =(receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)
            WHERE (phase.workspace_id,phase.project_id,phase.plan_id)=(r.workspace_id,r.project_id,r.plan_id)
            ORDER BY phase.iteration DESC LIMIT 1
        ) phase ON true
        WHERE (r.workspace_id,r.project_id,r.plan_id)=(%s,%s,%s)
          AND i.plan->'restricted_contract'->>'id'='synthetic-queue-priority-v1'
          AND i.plan_sha256=r.plan_sha256 AND a.plan_sha256=r.plan_sha256
    """, (*_scope_ids(scope), plan_id))
    row = cursor.fetchone()
    return None if row is None else bool(row[0])


def _python_candidate_blocker(evidence, proposal):
    if not isinstance(proposal, dict):
        return "object_evaluation_proposal_missing"
    manifests = evidence.get("experimental_workspaces")
    if not manifests:
        return "object_candidate_missing"
    from ..orchestration.objective_completeness import execution_pair_has_complete_structure

    if "objective_completeness" in evidence and not any(
        isinstance(manifest, dict) and isinstance(manifest.get("version_sha256"), str)
        and execution_pair_has_complete_structure(evidence, (manifest["version_sha256"],), require_receipt=True)
        for manifest in manifests
    ):
        return "objective_workspace_incomplete"
    return "object_evaluation_review_required"


def _restricted_execution_view(row, *, object_scores=False):
    """Project queue state without claiming an evaluator result from worker success."""
    status = row["status"]
    score = row.get("result")
    if status == "succeeded":
        status = "completed" if score is not None else "scoring"
    elif status == "reconciling":
        status = "running"
    reason = row.get("reason")
    numeric_result = None
    if object_scores and status == "completed" and score is not None:
        keys = ("metric", "k", "samples", "direction", "baseline_score", "candidate_score",
                "candidate_minus_baseline", "baseline_receipt_sha256", "candidate_receipt_sha256")
        numeric_result = {key: score[key] for key in keys}
    return RestrictedExecutionView(
        status=status,
        reason=_execution_message(reason) if reason else None,
        reason_code=reason if reason in _RESTRICTED_REASONS else None,
        workspace_version_sha256=row.get("workspace_version_sha256"),
        comparison_id=row.get("comparison_id"),
        result=score if status == "completed" and not object_scores else None,
        numeric_result=numeric_result,
    )


def _object_progress_pending(run, history, admitted_object):
    """Use exact iteration evidence; control_state alone is not run progress."""
    if history is None or not history.iterations:
        return None
    latest = history.iterations[-1]
    # A numeric aggregate from the exact round establishes the object lane even
    # if the older summary reader is missing or points at a different round.
    if not admitted_object and not any(item.numeric_result is not None for item in history.iterations):
        return None
    if run.control_state != "running" or run.stop_reason or latest.stopping_reason is not None:
        return False
    # A first score without a stopping decision can still be awaiting revision.
    # A scored successor cannot start a third iteration.
    if latest.status == "completed":
        return latest.iteration == 1
    return latest.status in {"queued", "running", "scoring", "reconciling"}


def _verified_input_schema(cursor, scope, dataset):
    """Project column metadata only from the exact frozen, plan-bound version."""
    if not dataset:
        return None
    cursor.execute("""
        SELECT development_source->'split'->'features', development_source->'split'->'target',
               development_source->'split'->'units', development_source->'split'->'group_indices'
        FROM ar.dataset_versions
        WHERE (workspace_id,project_id,dataset_id,id,manifest_sha256)=(%s,%s,%s,%s,%s)
          AND status='frozen' AND corpus_version_id IS NULL
          AND development_source->'split'->>'policy'='group-hash-v1'
    """, (*_scope_ids(scope), dataset["dataset_id"], dataset["version_id"], dataset["manifest_sha256"]))
    row = cursor.fetchone()
    if not row:
        return None
    features, target, units, groups = row
    if (type(features) is not list or not features or type(units) is not list or len(units) != len(features)+1
            or any(type(v) is not str or not v.isprintable() for v in [*features, target])
            or any(type(v) is not str or (v != "" and not v.isprintable()) for v in units)
            or not all(v.strip() for v in [*features, target]) or len(set([*features, target])) != len(features)+1
            or type(groups) is not list or not groups
            or any(type(i) is not int or not 0 <= i < len(features) for i in groups) or groups != sorted(set(groups))):
        return None
    return {"features": features, "target": target, "units": units, "group_indices": groups}


def _scope_ids(scope):
    return scope.workspace_id, scope.project_id


class PostgresResearchRuns:
    def __init__(self, project_access, connect, *, initiation_outbox=False):
        from .object_result_transport import ObjectResearchExecutions

        self._project = project_access
        self._connect = connect
        self._initiation_outbox = initiation_outbox
        self._restricted = RestrictedExecutions(connect)
        self._objects = ObjectResearchExecutions(connect)

    def check_ready(self):
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_control")
            self.check_schema_ready(cursor)

    @staticmethod
    def check_schema_ready(cursor):
        """Check the research schema in the caller's ar_control transaction."""
        cursor.execute("""
            SELECT control_state, control_revision, confirmation_job_id, analysis_sha256, work_deadline, objective_review FROM ar.research_runs LIMIT 0;
            SELECT id FROM ar.research_lane_history LIMIT 0;
            SELECT reserved_micros, accounted_micros, usage_source FROM ar.objective_model_calls LIMIT 0;
        """)

    def resume_authorized_python(self, cursor, scope, *, model_runtime_sha256, authorization_sha256=None, public_policy=None):
        """Resume one owner's still-authorized plan using the same run transaction."""
        from ..kernel.research_contracts import ResearchApproval
        from .python_plan_review import authorization_available, read_authorization, validate_automatic_budget

        if os.getenv("RECURSION_ENABLE_PHASE1_PYTHON") != "1" or not model_runtime_sha256:
            return False
        if not authorization_available(cursor):
            return False
        cursor.execute("""SELECT status FROM ar.projects
                          WHERE (workspace_id,id)=(%s,%s) FOR UPDATE""", _scope_ids(scope))
        if cursor.fetchone() != ("active",):
            return False
        authorization_sha256 = authorization_sha256 or model_runtime_sha256
        cursor.execute("SELECT * FROM ar.next_authorized_python_plan(%s,%s,%s)",
                       (*_scope_ids(scope), authorization_sha256))
        row = cursor.fetchone()
        if row is None:
            return False
        plan, digest, revision, actor, budget_data = row
        budget = ObjectiveModelBudget.model_validate(budget_data)
        metered_pin = fingerprint({"type": "python-plan-metered-consent-v1",
                                   "runtime_sha256": model_runtime_sha256})
        validate_automatic_budget(budget, metered_consent=authorization_sha256 == metered_pin)
        grant = read_authorization(cursor, (*_scope_ids(scope), plan), digest) if public_policy else None
        fetch_public = bool(grant and grant[3] == "authorized" and grant[4] == public_policy)
        approval = ResearchApproval(plan_sha256=digest, revision=revision, model_execution="local_development",
                                    model_budget=budget, automatic_restricted_execution=True,
                                    fetch_public_references=fetch_public)
        try:
            # Savepoint prevents a partially-enqueued run if normal approval rejects
            # after making any changes; the project lock remains with outer transaction.
            with cursor.connection.transaction():
                self.approve(scope, None, plan, approval, model_runtime_sha256=model_runtime_sha256,
                             local_development=True, _automatic_context=(cursor, actor),
                             _automatic_authorization_sha256=authorization_sha256,
                             _automatic_public_policy=public_policy)
        except Problem:
            return False
        return True

    def approve(self, scope, who, plan_id, approval, *, model_runtime_sha256=None, local_development=False,
                _automatic_context=None, _automatic_authorization_sha256=None, _automatic_public_policy=None,
                _local_investigation_pin=None):
        identity = (*_scope_ids(scope), plan_id)
        live = approval.model_execution != "offline"
        if approval.save_public_references and not approval.fetch_public_references:
            raise Problem(422, "PUBLIC_READ_REQUIRED", "Validation Failed", "Saving requires authorized public reads.")
        if (approval.model_execution == "local_development") and not (local_development and model_runtime_sha256):
            raise Problem(403, "OBJECTIVE_LOCAL_MODE_DISABLED", "Forbidden", "Local development model execution is disabled.")
        limits_policy = approval.model_budget or ObjectiveModelBudget()
        metered_pin = fingerprint({"type": "python-plan-metered-consent-v1",
                                  "runtime_sha256": model_runtime_sha256})
        automatic_opt_out = (
            _automatic_context is not None and approval.automatic_restricted_execution
            and _automatic_authorization_sha256 == metered_pin
        )
        ordinary_opt_out = (approval.accept_local_metered_usage is True
                            and _local_investigation_pin == metered_pin and _automatic_context is None
                            and not approval.automatic_restricted_execution)
        if approval.accept_local_metered_usage is True or limits_policy.local_aggregate_opt_out:
            if (not local_development or approval.model_execution != "local_development"
                    or not limits_policy.local_aggregate_opt_out or limits_policy.max_calls is None
                    or not 4 <= limits_policy.max_calls <= 6 or limits_policy.max_tokens > 24_000
                    or limits_policy.specialist_budget is not None
                    or not (automatic_opt_out or ordinary_opt_out)):
                raise Problem(422, "LOCAL_AGGREGATE_CAP_CONSENT_REQUIRED", "Validation Failed",
                              "Approve this option through an exact commissioned local research plan.")
        if (approval.model_execution == "approved_budget") != (limits_policy.max_spend_micros > 0) or (
            not live and (approval.model_budget is not None or approval.fetch_public_references)
        ):
            raise Problem(422, "OBJECTIVE_BUDGET_INVALID", "Validation Failed",
                          "Paid research requires an explicit positive USD cap. Free research requires a zero-dollar cap.")
        transaction = self._project(scope, who, write=True) if _automatic_context is None else nullcontext(_automatic_context)
        with transaction as (cursor, actor):
            cursor.execute("""
                SELECT plan_sha256, snapshot_id, plan->>'fixture_sha256', plan->>'fixture', (plan->>'revision')::bigint,
                    plan->'work_limits', plan->>'domain', coalesce(plan->'generate_workspace', 'false'::jsonb),
                    plan->'experimental_execution_scope'->>'mode'
                FROM ar.research_intakes
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, identity)
            plan = cursor.fetchone()
            if plan is None:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Research plan not found.")
            digest, snapshot, fixture_sha, fixture_id, revision, saved_limits, method, generate_workspace, experiment_mode = plan
            objective_review = snapshot is None and fixture_sha is None and method in OBJECTIVE_METHODS
            if digest != approval.plan_sha256 or revision != approval.revision:
                raise Problem(409, "PLAN_CHANGED", "Conflict", "Review the current plan before approving it.")
            if ordinary_opt_out:
                cursor.execute("""
                    SELECT m.role, jsonb_typeof(i.plan->'objective_understanding') = 'object'
                    FROM ar.research_intakes i JOIN ar.memberships m ON (m.workspace_id,m.user_id)=(i.workspace_id,%s)
                    WHERE (i.workspace_id,i.project_id,i.id)=(%s,%s,%s)
                """, (actor, *identity))
                if (experiment_mode != "investigation_only" or generate_workspace
                        or cursor.fetchone() != ("owner", True)):
                    raise Problem(403, "LOCAL_INVESTIGATION_CONSENT_UNAVAILABLE", "Forbidden",
                                  "An owner must approve the exact interpreted plan without experiments or code generation.")
            if experiment_mode == "unsupported":
                raise Problem(409, "EXPERIMENT_SCOPE_REQUIRED", "Conflict",
                              "This objective requires an experiment. Select a supported independent evaluation route before approval.")
            if experiment_mode in ("reviewed_python", "registered_development") and not approval.automatic_restricted_execution:
                raise Problem(422, "EXPERIMENT_SCOPE_APPROVAL_REQUIRED", "Validation Failed",
                              "Approve the proposed experimental scope; investigation alone does not satisfy this plan.")
            if experiment_mode == "investigation_only" and approval.automatic_restricted_execution:
                raise Problem(422, "EXPERIMENT_SCOPE_NOT_PROPOSED", "Validation Failed",
                              "This plan proposes investigation only. Review a new plan with an explicit experimental scope.")
            if live and not objective_review:
                raise Problem(422, "MODEL_EXECUTION_UNSUPPORTED", "Validation Failed", "This method has a separate execution policy.")
            if approval.automatic_restricted_execution and not (objective_review and generate_workspace and live):
                raise Problem(422, "RESTRICTED_AUTOMATIC_UNSUPPORTED", "Validation Failed",
                              "Automatic restricted experimentation requires a new objective that generates a workspace.")
            python_intent = False
            if approval.automatic_restricted_execution and os.getenv("RECURSION_ENABLE_PHASE1_PYTHON") == "1":
                cursor.execute("""
                    SELECT i.plan->>'python_evaluation_draft', m.role
                    FROM ar.research_intakes i LEFT JOIN ar.memberships m
                       ON (m.workspace_id,m.user_id)=(i.workspace_id,%s)
                    WHERE (i.workspace_id,i.project_id,i.id)=(%s,%s,%s)
                """, (actor,*identity))
                draft_owner = cursor.fetchone()
                python_intent = bool(draft_owner and draft_owner[0] == "true")
                if python_intent and draft_owner[1] != "owner":
                    raise Problem(403, "PYTHON_PHASE1_OWNER_REQUIRED", "Forbidden",
                                  "A workspace owner must approve an automatic Python experiment.")
            if generate_workspace and not live:
                raise Problem(422, "EXPERIMENTAL_WORKSPACE_REQUIRES_MODEL", "Validation Failed",
                              "Enable model research to generate experimental code for this plan.")
            if live:
                cursor.execute("""
                    SELECT coalesce(sum(length(constraint_text)), 0)
                    FROM ar.research_intakes i CROSS JOIN LATERAL
                        jsonb_array_elements_text(coalesce(i.plan->'constraints', '[]'::jsonb)) AS constraints(constraint_text)
                    WHERE (i.workspace_id, i.project_id, i.id) = (%s, %s, %s)
                """, identity)
                if cursor.fetchone()[0] > 2500:
                    raise Problem(422, "OBJECTIVE_CONSTRAINT_LIMIT", "Validation Failed",
                                  "Keep the constraints within 2,500 characters to start model research.")
            if approval.model_execution == "approved_budget":
                cursor.execute("SELECT role FROM ar.memberships WHERE (workspace_id, user_id) = (%s, %s)",
                               (scope.workspace_id, actor))
                if cursor.fetchone() != ("owner",) or not model_runtime_sha256:
                    raise Problem(403, "OBJECTIVE_PAYMENT_FORBIDDEN", "Forbidden",
                                  "An owner must approve the budget against the configured model routes.")
            if not objective_review and (snapshot is None) == (fixture_sha is None):
                raise Problem(409, "RESEARCH_EXECUTION_BLOCKED", "Conflict",
                              "Select a bundled experiment or attach a repository snapshot for static review.")
            if (previous := self._view(cursor, identity)) is not None:
                if objective_review:
                    cursor.execute("""
                        SELECT payload FROM ar.jobs
                        WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                    """, (*identity[:2], previous.investigation.job_id))
                    stored = cursor.fetchone()
                    pinned = stored[0] if stored else {}
                    changes = []
                    if pinned.get("model_execution", "offline") != approval.model_execution:
                        changes.append("execution mode")
                    elif live:
                        if approval.model_budget is not None:
                            original = ObjectiveModelBudget.from_job(pinned)
                            for field, label in (
                                ("max_tokens", "token limit"), ("max_calls", "model call limit"),
                                ("max_iterations", "follow-up limit"), ("max_spend_micros", "spending limit"),
                                ("specialist_budget", "specialist limits"),
                            ):
                                if getattr(original, field) != getattr(limits_policy, field):
                                    changes.append(label)
                            if original != limits_policy and not changes:
                                changes.append("model budget")
                        for field, label in (
                            ("fetch_public_references", "public source access"),
                            ("save_public_references", "source storage"),
                            ("automatic_restricted_execution", "automatic execution"),
                        ):
                            if pinned.get(field, False) != getattr(approval, field):
                                changes.append(label)
                        if pinned.get("local_investigation_metered_pin") != _local_investigation_pin:
                            changes.append("local investigation consent")
                        if pinned.get("model_runtime_sha256") not in (None, model_runtime_sha256):
                            changes.append("model configuration")
                    if changes:
                        raise Problem(409, "MODEL_EXECUTION_CHANGED", "This plan already has a run",
                                      f"The new request differs from the approved settings ({', '.join(changes)}). "
                                      "The original run is unchanged. Use a new plan revision to change settings.")
                return previous
            require_current_plan(cursor, identity)
            if limits_policy.local_aggregate_opt_out and not ordinary_opt_out and experiment_mode != "reviewed_python":
                raise Problem(422, "PYTHON_LOCAL_AGGREGATE_CAP_CONSENT_REQUIRED", "Validation Failed",
                              "This option applies only to reviewed local Python experiments.")
            if experiment_mode == "reviewed_python":
                from .python_plan_review import read_authorization, read_review

                review = read_review(cursor, identity, digest)
                authorization = read_authorization(cursor, identity, digest)
                if authorization is not None and _automatic_context is None:
                    raise Problem(409, "PYTHON_AUTO_START_PENDING", "Conflict",
                                  "This plan already has an automatic start authorization. Review its saved status.")
                if _automatic_context is not None and (not authorization or authorization[:4] != (
                    _automatic_authorization_sha256 or model_runtime_sha256,
                    limits_policy.model_dump(mode="json"), actor, "authorized"
                ) or approval.fetch_public_references != bool(_automatic_public_policy
                                                             and authorization[4] == _automatic_public_policy)):
                    raise Problem(409, "PYTHON_AUTO_AUTHORIZATION_CHANGED", "Conflict",
                                  "The saved owner authorization is no longer active or does not match the exact model budget.")
                cursor.execute("""SELECT plan->>'python_plan_review_required' FROM ar.research_intakes
                                  WHERE (workspace_id,project_id,id)=(%s,%s,%s)""", identity)
                required = cursor.fetchone() == ("true",)
                if (required or review is not None or _automatic_context is not None) and (
                    review is None or review.status != "approved"
                ):
                    raise Problem(409, "PYTHON_PLAN_REVIEW_REQUIRED", "Conflict",
                                  "This exact plan is awaiting an active independent route decision.")
            payload, analysis_sha, confirmation_required = {}, None, False
            if snapshot is not None:
                cursor.execute("""
                    SELECT s.analysis FROM ar.research_intakes i JOIN ar.repository_snapshots s
                      ON (s.workspace_id, s.project_id, s.id) = (i.workspace_id, i.project_id, i.snapshot_id)
                    WHERE (i.workspace_id, i.project_id, i.id) = (%s, %s, %s) AND i.plan->>'domain' = 'repository'
                """, identity)
                pinned = cursor.fetchone()
                if pinned is None or fixture_id is not None:
                    raise Problem(409, "RESEARCH_EXECUTION_BLOCKED", "Conflict", "A scoped repository snapshot is required.")
                analysis_sha = fingerprint(pinned[0])
                payload = {"review_policy_sha256": repository_review_fingerprint()}
            elif not objective_review:
                fixture = FIXTURES.get(fixture_id or DEFAULT_FIXTURE)
                if fixture is None or fixture_sha != fixture.fingerprint():
                    raise Problem(409, "FIXTURE_CHANGED", "Conflict", "Prepare a fresh plan for the current fixture.")
                confirmation_required = fixture.confirm is not None
            cursor.execute("""
                SELECT 1 FROM ar.research_runs r
                JOIN ar.jobs j ON (j.workspace_id, j.project_id) = (r.workspace_id, r.project_id)
                    AND j.id IN (r.investigation_job_id, r.experiment_job_id, r.confirmation_job_id, r.specialist_job_id, r.adaptive_job_id)
                WHERE (r.workspace_id, r.project_id) = (%s, %s)
                    AND j.status IN ('queued', 'running', 'reconciling') LIMIT 1
            """, identity[:2])
            if cursor.fetchone() is not None:
                raise Problem(409, "RESEARCH_RUN_BUSY", "Conflict", "This project already has a repository run in progress.")
            queue = PostgresJobs(self._connect, scope)
            limits = ResearchWorkLimits.model_validate(saved_limits) if saved_limits else None
            if objective_review and live:
                payload = {"model_execution": approval.model_execution, "model_budget": limits_policy.model_dump(),
                           "analysis_output_policy": "shared-v1", "study_memory_version": 2, "revision_policy": "evidence-v3",
                           "model_runtime_sha256": model_runtime_sha256, "fetch_public_references": approval.fetch_public_references}
                if ordinary_opt_out:
                    payload["local_investigation_metered_pin"] = _local_investigation_pin
                if approval.fetch_public_references and _automatic_public_policy:
                    payload["public_reference_policy_sha256"] = _automatic_public_policy
                if approval.save_public_references:
                    payload["save_public_references"] = True
                if approval.automatic_restricted_execution:
                    payload["automatic_restricted_execution"] = True
                if python_intent:
                    payload["python_evaluation_draft"] = True
                    payload["reviewed_builder_prompt_version"] = 1
                limits = _live_study_limits(limits, limits_policy, restricted=approval.automatic_restricted_execution)
            investigation, experiment = (
                queue._enqueue(cursor, f"research:{plan_id}:{lane}", _job_type(lane), payload).id
                for lane in FIXTURE_LANES
            )
            cursor.execute("""
                INSERT INTO ar.research_runs
                    (workspace_id, project_id, plan_id, approved_by, plan_sha256, fixture_sha256,
                     investigation_job_id, experiment_job_id, confirmation_required, analysis_sha256, stage_limit, work_deadline,
                     objective_review)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    clock_timestamp() + make_interval(secs => %s), %s)
            """, (*identity, actor, digest, fixture_sha, investigation, experiment, confirmation_required, analysis_sha,
                  limits.max_stages if limits else None, limits.max_elapsed_seconds if limits else None, objective_review))
            if approval.automatic_restricted_execution:
                try:
                    self._restricted.arm_automatic(
                        cursor, scope, plan_id, actor_id=actor,
                        execution_seconds=min(limits.max_elapsed_seconds, 120),
                    )
                except RestrictedAdmissionError as exc:
                    raise Problem(409, "RESTRICTED_EXECUTION_NOT_READY", "Conflict", _execution_message(exc.code)) from exc
            if self._initiation_outbox:
                enqueue_research_initiation(cursor, identity, revision)
            run = self._view(cursor, identity)
            if run is None:
                raise RuntimeError("The newly approved research run is not visible in its project.")
            return run

    def read(self, scope, who, plan_id):
        with self._project(scope, who) as (cursor, actor):
            identity = (*_scope_ids(scope), plan_id)
            run = self._view(cursor, identity)
            if run is not None:
                run = run.model_copy(update={"sandbox_attempts": read_sandbox_fixtures(cursor, identity)})
            if run and run.fixture == "controlled_dedup_v1":
                from .computation_reports import report_object

                return run.model_copy(update={"computation_report_ready": report_object(cursor, scope, plan_id) is not None})
            if run and run.mode == "objective_review":
                cursor.execute("""
                    SELECT operation, settled_at IS NOT NULL,
                        CASE WHEN result ? 'assignment' THEN jsonb_typeof(result->'output') = 'object' ELSE result IS NOT NULL END,
                        actual_tokens, reserved_micros, accounted_micros, charged_micros, usage_source, estimated_cost_micros,
                        result->'assignment', result->>'failure_reason'
                    FROM ar.objective_model_calls
                    WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
                    ORDER BY started_at, operation
                """, (*_scope_ids(scope), plan_id))
                steps, agents = [], []
                for operation, settled, has_result, tokens, reserved, accounted, reported, source, estimated, assignment, failure in cursor.fetchall():
                    status = ("succeeded" if has_result else "rejected" if settled else
                              "dispatching" if run.investigation.status == "running" else "unsettled")
                    steps.append(ResearchModelStep(id=operation, tokens=tokens, reserved_micros=reserved,
                        accounted_micros=accounted, charged_micros=reported, usage_source=source,
                        estimated_cost_micros=estimated, status=status))
                    if assignment is not None:
                        agents.append(ResearchAgentActivity.model_validate(assignment | {"status": status, "failure_reason": failure}))
                cursor.execute("""
                    SELECT payload FROM ar.jobs WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                """, (*_scope_ids(scope), run.investigation.job_id))
                pinned = cursor.fetchone()
                limits = (ObjectiveModelBudget.from_job(pinned[0]) if pinned and pinned[0]
                          and pinned[0].get("model_execution", "offline") != "offline" else None)
                updates = {"model_steps": steps, "model_budget": limits, "agent_activity": agents}
                from .experiment_history import read_experiment_history

                history = read_experiment_history(cursor, scope, plan_id)
                if history is not None:
                    updates["experiment_history"] = history
                object_state = None
                admitted_object = False
                evidence = run.investigation.evidence or {}
                proposal = evidence.get("proposal")
                proposal = proposal.get("python_evaluation_proposal") if isinstance(proposal, dict) else None
                python_intent = bool(pinned and pinned[0].get("automatic_restricted_execution") and (
                    pinned[0].get("python_evaluation_draft") or isinstance(proposal, dict)
                ))
                if python_intent:
                    from ..kernel.research_contracts import ResearchWorkspaceCheck
                    from .workspace_guest_checks import WorkspaceGuestChecks

                    checks = WorkspaceGuestChecks.read(cursor, scope, plan_id)
                    if checks:
                        for row in checks:
                            receipt = row.get("receipt")
                            visible = {key: row[key] for key in ("job_id", "version_sha256", "operation", "status")}
                            visible["outcome"] = receipt.get("status") if isinstance(receipt, dict) else None
                            updates.setdefault("workspace_checks", []).append(ResearchWorkspaceCheck.model_validate(visible))
                if evidence.get("experimental_workspaces"):
                    object_state = self._objects.read(cursor, scope, plan_id)
                    admitted_object = object_state is not None
                    if object_state is None and (python_intent or os.getenv("RECURSION_ENABLE_OBJECT_RESEARCH") == "1"):
                        object_state = self._objects.readiness(cursor, scope, plan_id)
                    if object_state is not None:
                        updates["restricted_execution"] = _restricted_execution_view(object_state, object_scores=True)
                    elif not python_intent:
                        readiness = self._restricted.readiness(
                            cursor, scope, plan_id, runtime_ready=self._restricted.runtime_ready(cursor, scope),
                        )
                        updates["restricted_execution"] = _restricted_execution_view(readiness)
                if python_intent and run.investigation.status == "succeeded" and (object_state is None or object_state.get("reason") == "object_workspace_not_approved"):
                    reason = _python_candidate_blocker(evidence, proposal)
                    if reason == "object_evaluation_review_required" and run.experiment.status == "succeeded":
                        from .python_review_status import read_status

                        reason = read_status(cursor, scope, plan_id, run.plan_sha256) or reason
                    updates["restricted_execution"] = _restricted_execution_view({"status": "blocked", "reason": reason})
                if pinned and pinned[0].get("automatic_restricted_execution"):
                    from ..evaluation.registered_decision_contract import LAB_WORKSPACE_ID
                    progress = _object_progress_pending(run, history, admitted_object)
                    if progress is None and str(scope.workspace_id) == LAB_WORKSPACE_ID:
                        progress = _registered_feedback_pending(cursor, scope, plan_id)
                    if progress is not None:
                        updates["registered_experiment_pending"] = progress
                phase = updates.get("restricted_execution")
                if admitted_object and phase is not None and self._can_cancel_registered_experiment(
                    cursor, identity, run, phase.comparison_id, actor,
                ):
                    updates["can_cancel_registered_experiment"] = True
                if self._registered_experiment_cleanup_pending(cursor, identity, run):
                    updates["registered_experiment_cleanup_pending"] = True
                return run.model_copy(update=updates)
            return run

    def start_restricted_execution(self, scope, who, plan_id, workspace_version_sha256):
        """Authorize an execution-only phase without amending the original run."""
        identity = (*_scope_ids(scope), plan_id)
        with self._project(scope, who, write=True) as (cursor, actor):
            run = self._view(cursor, identity)
            if run is None:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Research run not found.")
            if run.mode != "objective_review" or run.control_state != "running" or run.investigation.status != "succeeded":
                raise Problem(409, "RESTRICTED_EXECUTION_NOT_READY", "Conflict",
                              "Execution requires a finished investigation in an active objective run.")
            cursor.execute("""
                SELECT plan->'work_limits',plan->>'python_evaluation_draft' FROM ar.research_intakes
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, identity)
            row = cursor.fetchone()
            if row and len(row)>1 and row[1]=="true":
                raise Problem(409, "PYTHON_REVIEW_REQUIRED", "Conflict",
                              "This plan uses automatic admission after independent Python evaluation approval.")
            limits = ResearchWorkLimits.model_validate(row[0]) if row and row[0] else None
            seconds = min(limits.max_elapsed_seconds, 120) if limits else 120
            try:
                object_phase = self._objects.read(cursor, scope, plan_id)
                if object_phase is not None:
                    # Idempotent retries report the already-admitted comparison even if
                    # the worker's readiness has since expired. Never create a second phase.
                    if object_phase["workspace_version_sha256"] != workspace_version_sha256:
                        raise RestrictedAdmissionError("different_candidate_already_admitted")
                else:
                    object_candidate = (
                        self._objects.readiness(cursor, scope, plan_id, workspace_version_sha256)
                        if os.getenv("RECURSION_ENABLE_OBJECT_RESEARCH") == "1" else None
                    )
                    if object_candidate is not None:
                        if object_candidate["status"] != "eligible":
                            raise RestrictedAdmissionError(object_candidate.get("reason", "object_runtime_not_ready"))
                        self._objects.admit(
                            cursor, scope, plan_id, object_candidate["comparison_id"], actor_id=actor,
                            execution_seconds=min(limits.max_elapsed_seconds, 600) if limits else 600,
                            runtime_ready=True,
                        )
                    else:
                        self._restricted.admit(
                            cursor, scope, plan_id, workspace_version_sha256, actor_id=actor, execution_seconds=seconds,
                            clamp_to_binding=True, runtime_ready=self._restricted.runtime_ready(cursor, scope),
                        )
            except RestrictedAdmissionError as exc:
                raise Problem(409, "RESTRICTED_EXECUTION_NOT_READY", "Conflict", _execution_message(exc.code)) from exc
        return self.read(scope, who, plan_id)

    def computation_report(self, scope, who, plan_id):
        from .computation_reports import report_object

        with self._project(scope, who) as (cursor, _):
            return report_object(cursor, scope, plan_id)

    def sandbox_artifact(self, scope, who, plan_id, attempt_id):
        from ..kernel.research_contracts import RetainedSandboxArtifact

        with self._project(scope, who) as (cursor, _):
            cursor.execute("SELECT to_regclass('ar.sandbox_fixture_attempts') IS NOT NULL")
            if cursor.fetchone() != (True,):
                return None
            cursor.execute("""
                SELECT receipt->'retained_artifact' FROM ar.sandbox_fixture_attempts
                WHERE (workspace_id, project_id, plan_id, id) = (%s, %s, %s, %s) AND status = 'succeeded'
            """, (*_scope_ids(scope), plan_id, attempt_id))
            row = cursor.fetchone()
            return RetainedSandboxArtifact.model_validate(row[0]) if row and row[0] is not None else None

    def objective_worker_ready(self, scope, who, capability="objective_review"):
        with self._project(scope, who) as (cursor, _):
            cursor.execute("""
                SELECT EXISTS (SELECT FROM ar.worker_health WHERE (workspace_id, project_id) = (%s, %s)
                    AND capability = %s AND state = 'ready' AND expires_at > clock_timestamp())
            """, (*_scope_ids(scope), capability))
            return cursor.fetchone() == (True,)

    def objective_model_blocker(self, scope, who, runtime, *, metered_allowed=False):
        from ..intelligence.provider_approval import require_metered_objective_rate, require_verified_zero_rate

        with self._project(scope, who) as (cursor, _):
            for route in runtime.config.routes:
                try:
                    if route.charge_class == "metered":
                        if not metered_allowed or runtime.config.spend_mode == "free_only":
                            return "The configured objective routes include a metered model. Paid execution requires an explicit owner-approved budget."
                        rate = runtime.rate_cards[route.rate_card_version].route(route.route_id)
                        require_metered_objective_rate(cursor, route, rate, route.rate_card_version, lock=False)
                    else:
                        require_verified_zero_rate(cursor, account=route.provider, route=route.route_id, model=route.model,
                            feature=route.feature, pricing_version=route.rate_card_version, expires_at=route.expires_at,
                            data_policy_ref=route.data_policy_ref, eligibility_ref=route.capability_evidence_ref,
                            approved_contract={"objective_research": True}, lock=False)
                except GatewayError:
                    return "No current objective rate and data-sharing approval covers the exact configured model."
                cursor.execute("""
                    SELECT dimension FROM ar.provider_quota_windows WHERE scope_key = %s
                      AND dimension IN ('requests', 'tokens') AND window_start <= clock_timestamp()
                      AND window_end > clock_timestamp() AND limit_units IS NOT NULL
                """, (route.provider,))
                if sorted(row[0] for row in cursor.fetchall()) != ["requests", "tokens"]:
                    return "Configure one active request window and one active token window for the approved account."
        return None

    def activity(self, scope, who, plan_id, *, before, limit):
        with self._project(scope, who) as (cursor, _):
            cursor.execute("""
                SELECT h.id, stage.lane, h.status, h.attempt, h.occurred_at
                FROM ar.research_runs r
                CROSS JOIN LATERAL (VALUES (r.investigation_job_id, 'investigation'),
                    (r.experiment_job_id, 'experiment'), (r.confirmation_job_id, 'confirmation'),
                    (r.specialist_job_id, 'specialist'), (r.adaptive_job_id, 'adaptive')) stage(job_id, lane)
                CROSS JOIN LATERAL (
                    SELECT id, status, attempt, occurred_at
                    FROM ar.research_lane_history
                    WHERE (workspace_id, project_id, job_id) = (r.workspace_id, r.project_id, stage.job_id)
                        AND (%s::bigint IS NULL OR id < %s)
                    ORDER BY id DESC LIMIT %s
                ) h
                WHERE (r.workspace_id, r.project_id, r.plan_id) = (%s, %s, %s)
                ORDER BY h.id DESC LIMIT %s
            """, (before, before, limit, *_scope_ids(scope), plan_id, limit))
            return [ResearchLaneEvent(id=str(sequence), lane=lane, status=status, attempt=attempt, occurred_at=at)
                    for sequence, lane, status, attempt, at in cursor.fetchall()]

    @staticmethod
    def _registered_experiment_cleanup_pending(cursor, identity, run):
        if run.control_state != "cancelled":
            return False
        cursor.execute("""
            SELECT to_regprocedure('ar.registered_python_cancel_cleanup_pending(uuid,uuid,uuid,text)') IS NOT NULL
        """)
        if cursor.fetchone() != (True,):
            return False
        cursor.execute("SELECT ar.registered_python_cancel_cleanup_pending(%s,%s,%s,%s)",
                       (*identity, run.plan_sha256))
        return cursor.fetchone() == (True,)

    @staticmethod
    def _can_cancel_registered_experiment(cursor, identity, run, comparison_id, actor):
        if comparison_id is None or run.control_state not in ("running", "paused"):
            return False
        cursor.execute("""
            SELECT to_regprocedure('ar.cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid)') IS NOT NULL
               AND to_regprocedure('ar.can_cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid)') IS NOT NULL
        """)
        if cursor.fetchone() != (True,):
            return False
        cursor.execute("SELECT ar.can_cancel_registered_python_phase(%s,%s,%s,%s,%s,%s,%s)",
                       (*identity, run.plan_sha256, comparison_id, run.control_revision, actor))
        return cursor.fetchone() == (True,)

    def _cancel_registered_experiment(self, scope, who, plan_id, body):
        identity = (*_scope_ids(scope), plan_id)
        # Do not acquire the standard project write lock before the DB holds
        # the exact job fencing rows; existing worker settlement locks jobs first.
        with self._project(scope, who) as (cursor, actor):
            cursor.execute("SELECT to_regprocedure("
                           "'ar.cancel_registered_python_phase(uuid,uuid,uuid,text,uuid,bigint,uuid)') IS NOT NULL")
            if cursor.fetchone() != (True,):
                raise Problem(409, "REGISTERED_CANCELLATION_UNAVAILABLE", "Conflict",
                              "Registered sandbox cancellation is not enabled on this deployment.")
            cursor.execute("SELECT ar.cancel_registered_python_phase(%s,%s,%s,%s,%s,%s,%s)",
                           (*identity, body.plan_sha256, body.comparison_id, body.control_revision, actor))
            row = cursor.fetchone()
            if row == ("forbidden",):
                raise Problem(403, "REGISTERED_CANCELLATION_OWNER_REQUIRED", "Forbidden",
                              "Only a workspace owner may cancel this registered experiment.")
            if row == ("changed",):
                raise Problem(409, "RESEARCH_RUN_CHANGED", "Conflict",
                              "Review the latest exact run before sending a command.")
            if row not in (("accepted",), ("replayed",)):
                raise Problem(409, "REGISTERED_CANCELLATION_UNAVAILABLE", "Conflict",
                              "The exact registered experiment does not have a cancellable phase.")
            return self._view(cursor, identity)

    def command(self, scope, who, plan_id, body):
        if body.action == "cancel_registered_experiment":
            return self._cancel_registered_experiment(scope, who, plan_id, body)
        identity = (*_scope_ids(scope), plan_id)
        with self._project(scope, who, write=True) as (cursor, _):
            run = self._view(cursor, identity)
            if run is None:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Research run not found.")
            previous, target = CONTROL_TRANSITIONS[body.action]
            if run.control_revision == body.control_revision + 1 and run.control_state == target:
                return run
            if run.control_revision != body.control_revision:
                raise Problem(409, "RESEARCH_RUN_CHANGED", "Conflict", "Review the latest run before sending a command.")
            if run.control_state not in previous or not any(
                lane is not None and lane.status in ACTIVE_JOBS
                for lane in (run.investigation, run.experiment, run.confirmation, run.specialist_followup, run.adaptive_followup)
            ):
                raise Problem(409, "RESEARCH_COMMAND_UNAVAILABLE", "Conflict", "This command is unavailable for the run.")
            cursor.execute("""
                UPDATE ar.research_runs SET control_state = %s, control_revision = control_revision + 1
                WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
            """, (target, *identity))
            if body.action == "cancel":
                cursor.execute("SELECT ar.cancel_repository_fixture_jobs(%s, %s, %s)", identity)
                if run.confirmation_required:
                    cursor.execute("SELECT ar.cancel_repository_confirmation(%s, %s, %s)", identity)
                if run.specialist_followup is not None:
                    cursor.execute("SELECT ar.cancel_repository_specialists(%s, %s, %s)", identity)
                if run.adaptive_followup is not None:
                    cursor.execute("SELECT ar.cancel_repository_adaptive(%s, %s, %s)", identity)
            return self._view(cursor, identity)

    @staticmethod
    def _view(cursor, identity):
        cursor.execute("""
            SELECT r.plan_id, r.plan_sha256,
                i.status, i.attempt_count, r.investigation_evidence, i.last_error_code,
                e.status, e.attempt_count, r.experiment_evidence, e.last_error_code,
                i.id, i.created_at, i.updated_at,
                e.id, e.created_at, e.updated_at, r.control_state, r.control_revision, intake.plan->>'fixture',
                r.confirmation_required, c.status, c.attempt_count, r.confirmation_evidence, c.last_error_code,
                c.id, c.created_at, c.updated_at, r.analysis_sha256 IS NOT NULL,
                f.status, f.attempt_count, r.specialist_evidence, f.last_error_code, f.id, f.created_at, f.updated_at,
                a.status, a.attempt_count, r.adaptive_evidence, a.last_error_code, a.id, a.created_at, a.updated_at,
                r.work_deadline, CASE WHEN 'wall_time_limit' IN (i.last_error_code, e.last_error_code,
                     c.last_error_code, f.last_error_code, a.last_error_code) THEN 'wall_time_limit' ELSE r.admission_stop END,
                r.objective_review
            FROM ar.research_runs r
            JOIN ar.research_intakes intake ON (intake.workspace_id, intake.project_id, intake.id) =
                                              (r.workspace_id, r.project_id, r.plan_id)
            JOIN ar.jobs i ON (i.workspace_id, i.project_id, i.id) =
                              (r.workspace_id, r.project_id, r.investigation_job_id)
            JOIN ar.jobs e ON (e.workspace_id, e.project_id, e.id) =
                              (r.workspace_id, r.project_id, r.experiment_job_id)
            LEFT JOIN ar.jobs c ON (c.workspace_id, c.project_id, c.id) =
                                   (r.workspace_id, r.project_id, r.confirmation_job_id)
            LEFT JOIN ar.jobs f ON (f.workspace_id, f.project_id, f.id) =
                                   (r.workspace_id, r.project_id, r.specialist_job_id)
            LEFT JOIN ar.jobs a ON (a.workspace_id, a.project_id, a.id) =
                                   (r.workspace_id, r.project_id, r.adaptive_job_id)
            WHERE (r.workspace_id, r.project_id, r.plan_id) = (%s, %s, %s)
        """, identity)
        if (row := cursor.fetchone()) is None:
            return None
        return ResearchRun(plan_id=row[0], plan_sha256=row[1],
                           investigation=_lane_view(*row[2:6], *row[10:13]),
                           experiment=_lane_view(*row[6:10], *row[13:16]),
                           control_state=row[16], control_revision=row[17], fixture=row[18],
                           confirmation_required=row[19], confirmation=_lane_view(*row[20:27]) if row[24] else None,
                           mode="objective_review" if row[44] else "static_review" if row[27] else "fixture",
                           specialist_followup=_lane_view(*row[28:35]) if row[32] else None,
                           adaptive_followup=_lane_view(*row[35:42]) if row[39] else None,
                           work_deadline=row[42], stop_reason=row[43])


def _lane_view(status, attempt, evidence, error, job_id=None, queued_at=None, changed_at=None):
    return ResearchLane(status=status, attempt=attempt, evidence=evidence if status == "succeeded" else None,
                        error=error if status == "failed" else None, job_id=job_id,
                        queued_at=queued_at, changed_at=changed_at)


def run_fixture_job(connect, scope, owner, lane, *, objective_runtime=None, knowledge_index=None, metered_enabled=False,
                    public_hosts=frozenset(), checkpoint_dsn=None):
    if lane not in FIXTURE_LANES:
        raise ValueError("Unknown repository fixture lane")
    queue = PostgresJobs(connect, scope)
    ids = _scope_ids(scope)
    job_type = _job_type(lane)
    with queue._transaction() as cursor:
        cursor.execute("""
            SELECT p.status FROM ar.projects p
            JOIN ar.workspaces w ON w.id = p.workspace_id AND w.status = 'active'
            WHERE (p.workspace_id, p.id) = (%s, %s) FOR SHARE OF w, p
        """, ids)
        project = cursor.fetchone()
        if project not in (("active",), ("archived",)):
            return False
        cursor.execute("SELECT ar.expire_research_work(%s, %s, %s)", (*ids, job_type))
        cursor.execute("SELECT ar.requeue_repository_fixture_jobs(%s, %s, %s)", (*ids, job_type))
        cursor.execute("""
            SELECT 1 FROM ar.research_runs r
            JOIN ar.jobs j ON (j.workspace_id, j.project_id) = (r.workspace_id, r.project_id)
                AND j.id IN (r.investigation_job_id, r.experiment_job_id, r.confirmation_job_id, r.specialist_job_id, r.adaptive_job_id)
            WHERE (r.workspace_id, r.project_id) = (%s, %s) AND r.control_state = 'paused'
                AND j.status IN ('queued', 'running', 'reconciling') LIMIT 1
        """, ids)
        if cursor.fetchone() is not None and project == ("active",):
            return False
        job = queue._claim(cursor, owner, (job_type,), lease_seconds=120 if objective_runtime is not None else 60)
    if job is None:
        return False
    # Claim has committed. This is a database lease receipt, not evidence
    # that Kafka caused the claim or that an experiment ran.
    try:
        print(f"Research worker lease committed: workspace={ids[0]} project={ids[1]} "
              f"job={job.id} attempt={job.attempt_count} fence={job.fencing_token}", flush=True)
    except OSError:
        pass  # An unavailable log sink must not strand a committed lease.
    followup_digest = job.payload.get("dependency_review_sha256") if lane == "investigation" else None
    if followup_digest is not None:
        lane = "specialist"
    initial_digest = job.payload.get("initial_experiment_sha256") if lane == "experiment" else None
    if initial_digest is not None:
        lane = "adaptive"
    job_link = f"{lane}_job_id"
    with queue._transaction() as cursor:
        cursor.execute(f"""
            SELECT r.fixture_sha256, i.plan->>'fixture', r.plan_id, r.confirmation_required,
                   r.analysis_sha256, i.plan, s.analysis, r.experiment_evidence, r.objective_review FROM ar.research_runs r
            JOIN ar.projects p ON (p.workspace_id, p.id) = (r.workspace_id, r.project_id)
            JOIN ar.research_intakes i ON (i.workspace_id, i.project_id, i.id) = (r.workspace_id, r.project_id, r.plan_id)
            LEFT JOIN ar.repository_snapshots s ON (s.workspace_id, s.project_id, s.id) =
                                                   (i.workspace_id, i.project_id, i.snapshot_id)
            WHERE (r.workspace_id, r.project_id, r.{job_link}) = (%s, %s, %s) AND p.status = 'active'
        """, (*ids, job.id))
        bound = cursor.fetchone()
        checkpoint_authority = None
        if bound and bound[8] and lane == "investigation" and checkpoint_dsn:
            cursor.execute("""
                SELECT r.plan_sha256 FROM ar.research_runs r
                JOIN ar.research_intakes i ON (i.workspace_id, i.project_id, i.id, i.plan_sha256)
                    = (r.workspace_id, r.project_id, r.plan_id, r.plan_sha256)
                WHERE (r.workspace_id, r.project_id, r.plan_id, r.investigation_job_id) = (%s, %s, %s, %s)
            """, (*ids, bound[2], job.id))
            checkpoint_authority = cursor.fetchone()
        prior = (research_memory(cursor, scope) if bound and bound[8] and lane == "investigation" else [])
        if bound and bound[8] and lane == "investigation" and bound[5].get("python_evaluation_draft") is True:
            from .python_evaluation_packages import public_approved_selector

            selector = public_approved_selector(cursor, scope, bound[2])
            if selector is not None:
                expanded = {**bound[5], "approved_python_package_selector": selector}
                if schema := _verified_input_schema(cursor, scope, expanded.get("development_dataset")):
                    expanded["verified_input_schema"] = schema
                bound = (*bound[:5], expanded, *bound[6:])

    fixture_sha, fixture_id, plan_id, confirmation_required, analysis_sha, plan, manifest, dependency_review, objective_review = bound or (None,) * 9
    evidence, error, next_lane, next_payload = None, None, None, {}
    deferred = False
    try:
        if objective_review:
            if plan["domain"] not in OBJECTIVE_METHODS or lane not in FIXTURE_LANES:
                raise ValueError("The review is outside the approved objective methodology.")
            if lane == "investigation" and job.payload.get("model_execution") in ("verified_free", "approved_budget", "local_development"):
                if objective_runtime is None:
                    raise _ObjectiveRuntimeUnavailable()
                from .objective_model_calls import ObjectiveModelCalls
                from ..knowledge.project_evidence import project_source_versions_active, search_project_sources, selected_source_excerpts
                from ..knowledge.requirement_evidence import ApprovedReferenceReader
                from ..orchestration.objective_research import checkpointed_objective_study, conduct_objective_study

                runtime_sha = job.payload.get("model_runtime_sha256")
                if runtime_sha and runtime_sha != fingerprint(objective_runtime.config.model_dump(mode="json")):
                    raise PolicyDeniedError("The configured model routes changed after approval.")

                def gather(_index, question):
                    if selected := plan.get("source_version_ids"):
                        return selected_source_excerpts(queue, scope, knowledge_index, question, selected)
                    if knowledge_index is None:
                        return []
                    return [{"id": str(source.chunk_id), "name": source.name, "excerpt": source.excerpt,
                             "version_id": str(source.source_version_id), "excerpt_sha256": source.excerpt_sha256}
                            for source in search_project_sources(queue, scope, knowledge_index, question)]

                calls = ObjectiveModelCalls(queue, scope, plan_id, job, owner, objective_runtime,
                                            metered_enabled=metered_enabled)
                with queue.maintain_lease(job, owner, lease_seconds=120) as active:
                    from ..knowledge.web_search import configured_search, configured_search_provider, public_reference_policy
                    expected_public_policy = job.payload.get("public_reference_policy_sha256")
                    verified_public_policy = (not job.payload.get("python_evaluation_draft") or
                        bool(expected_public_policy and expected_public_policy == public_reference_policy(public_hosts)))
                    public = (ApprovedReferenceReader(plan, frozenset(public_hosts), active, search=configured_search(),
                                                      discovery_provider=configured_search_provider())
                              if job.payload.get("fetch_public_references") and verified_public_policy else None)
                    if "study_memory_version" in job.payload:
                        version = job.payload["study_memory_version"]
                        if type(version) is not int or version not in (1, 2):
                            raise PolicyDeniedError("Unsupported study memory version.")
                    prompt_version = job.payload.get("reviewed_builder_prompt_version")
                    if "reviewed_builder_prompt_version" in job.payload and (
                        type(prompt_version) is not int or prompt_version != 1
                    ):
                        raise PolicyDeniedError("Unsupported reviewed builder prompt version.")
                    revision_policy = job.payload.get("revision_policy")
                    if revision_policy not in (None, "evidence-v1", "evidence-v2", "evidence-v3"):
                        raise PolicyDeniedError("Unsupported research revision policy.")
                    study = dict(plan_id=plan_id, plan=plan, runtime=objective_runtime,
                        analysis_output_policy=job.payload.get("analysis_output_policy"),
                        share_findings=job.payload.get("study_memory_version", 0),
                        evidence_revision=revision_policy in ("evidence-v1", "evidence-v2", "evidence-v3"),
                        select_eligible_durable_followup=revision_policy in ("evidence-v2", "evidence-v3"),
                        rank_distinct_passages=revision_policy == "evidence-v3",
                        call=calls.invoke, gather=gather, collect_public=public,
                        budget=ObjectiveModelBudget.from_job(job.payload), alive=active)
                    def active_sources(excerpts):
                        return project_source_versions_active(
                            queue, scope, [source["version_id"] for source in excerpts])

                    if prompt_version is not None:
                        study["reviewed_builder_prompt_version"] = prompt_version
                    study["validate_memory_sources"] = active_sources
                    if checkpoint_dsn:
                        from ..orchestration.checkpoints import postgres_checkpointer

                        if not checkpoint_authority:
                            raise PolicyDeniedError("The approved objective checkpoint authority is unavailable.")
                        thread_id = f"research-v1:objective:{scope.workspace_id}:{scope.project_id}:{plan_id}"
                        with postgres_checkpointer(checkpoint_dsn) as checkpointer:
                            receipt = checkpointed_objective_study(
                                checkpointer, thread_id, **study, plan_sha256=checkpoint_authority[0],
                                validate_project_evidence=active_sources)
                    else:
                        receipt = conduct_objective_study(**study)
                    if job.payload.get("fetch_public_references") and job.payload.get("save_public_references"):
                        receipt = {**receipt, "save_public_references": True}
            elif lane == "investigation":
                terms = set(plan["objective"].lower().split())
                related = [item.model_dump(mode="json") for item in prior
                           if len(terms.intersection(item.objective.lower().split())) >= 2][:5]
                receipt = {"observation": ("Prior project outcomes matched the objective."
                           if related else "No matching completed project outcomes were found."),
                           "references": related, "review_kind": "project_memory"}
            else:
                missing = [item["label"] for item in plan.get("required_resources", [])
                           if item["required"] and item["status"] != "available"]
                saved_review = plan.get("objective_understanding")
                criteria = (ReviewedObjective.model_validate(saved_review).interpretation.success_criteria
                            if saved_review is not None else plan.get("evaluation_criteria", []))
                receipt = {"observation": ("Criteria reviewed. No candidate was executed or scored."
                                           if criteria and not missing else "The evaluation design needs more input."),
                           "criteria": criteria, "missing_required_resources": missing,
                           "unresolved": plan.get("blockers", []), "review_kind": "criteria_review"}
            evidence = json.dumps(receipt, allow_nan=False)
        elif analysis_sha is not None:
            if manifest is None or fixture_sha is not None or fixture_id is not None or confirmation_required:
                raise ValueError("The static review has no scoped snapshot.")
            policy = job.payload.get("review_policy_sha256")
            if lane == "specialist":
                receipt = follow_up_repository(plan, manifest, analysis_sha, policy, dependency_review, followup_digest)
            else:
                receipt = review_repository(lane, plan, manifest, analysis_sha, policy)
                next_lane, next_payload = repository_successor(lane, receipt, policy)
            evidence = json.dumps(receipt, allow_nan=False)
        elif fixture_sha is None or (fixture := FIXTURES.get(fixture_id or DEFAULT_FIXTURE)) is None or fixture_sha != fixture.fingerprint():
            error = "fixture_scope_or_version_changed"
        else:
            if lane == "adaptive":
                if fixture.followup is None or fingerprint(dependency_review) != initial_digest:
                    raise ValueError("The initial development result changed or the follow-up is unavailable.")
                receipt = fixture.followup(dependency_review) | {"initial_experiment_sha256": initial_digest}
            else:
                operation = fixture.investigation if lane == "investigation" else fixture.experiment
                receipt = operation()
            if lane in ("experiment", "adaptive") and confirmation_required:
                next_lane, next_payload = experiment_successor(lane, receipt, fixture)
            evidence = json.dumps(receipt, allow_nan=False)
    except ObjectiveModelPaused:
        deferred = True
    except ProviderRateLimit:
        error = "objective_model_provider_rate_limited"
    except (QuotaExhausted, UnknownQuotaLimit):
        error = "objective_model_quota_unavailable"
    except OperationUncertainError:
        error = "objective_model_outcome_uncertain"
    except ProjectEvidenceUnavailable:
        error = "objective_project_evidence_unavailable"
    except _ObjectiveRuntimeUnavailable:
        error = "objective_model_runtime_unavailable"
    except PolicyDeniedError:
        error = "objective_model_policy_denied"
    except ProviderDispatchError as failure:
        from ..intelligence.litellm_adapter import LiteLLMConfigurationError, LiteLLMRequestError, LiteLLMUncertainError

        cause = failure.__cause__
        if isinstance(cause, LiteLLMUncertainError):
            error = "objective_model_outcome_uncertain"
        elif isinstance(cause, LiteLLMConfigurationError):
            error = "objective_model_provider_configuration_rejected"
        elif isinstance(cause, LiteLLMRequestError):
            error = "objective_model_provider_request_or_response_rejected"
        else:
            error = "objective_model_route_or_provider_failed"
    except GatewayError:
        error = "objective_model_route_or_provider_failed"
    except Exception:
        error = ("objective_review_failed" if objective_review else "repository_review_failed"
                 if analysis_sha is not None else "fixture_operation_failed")
    with queue._transaction() as cursor:
        cursor.execute("""
            SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s) FOR SHARE
        """, ids)
        if cursor.fetchone() != ("active",):
            error = "project_unavailable"
        cursor.execute("SELECT ar.expire_research_work(%s, %s, %s)", (*ids, job_type))
        cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, %s, %s)", (
            *ids, job.id, owner, job.fencing_token,
            "failed" if error else "reconciling" if deferred else "succeeded", error,
        ))
        if cursor.fetchone()[0] and not error and not deferred:
            cursor.execute(f"""
                UPDATE ar.research_runs SET {lane}_evidence = %s::jsonb
                WHERE (workspace_id, project_id, {job_link}) = (%s, %s, %s)
                  AND {lane}_evidence IS NULL
                RETURNING stage_limit, num_nonnulls(investigation_job_id, experiment_job_id,
                    specialist_job_id, adaptive_job_id, confirmation_job_id), work_deadline <= clock_timestamp()
            """, (evidence, *ids, job.id))
            limits = cursor.fetchone()
            if limits is None:
                raise RuntimeError("The fixture receipt was not attached to its active run.")
            if next_lane is not None:
                limit, used, overdue = limits
                stop = work_stop_reason(used=used, limit=limit, deadline_reached=overdue)
                if stop:
                    cursor.execute("""
                        UPDATE ar.research_runs SET admission_stop = %s
                        WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
                    """, (stop, *ids, plan_id))
                    return True
                queue_lane = {"specialist": "investigation", "adaptive": "experiment"}.get(next_lane, next_lane)
                next_job = queue._enqueue(cursor, f"research:{plan_id}:{next_lane}", _job_type(queue_lane), next_payload)
                next_link = f"{next_lane}_job_id"
                cursor.execute(f"""
                    UPDATE ar.research_runs SET {next_link} = %s
                    WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s) AND {next_link} IS NULL
                """, (next_job.id, *ids, plan_id))
                if cursor.rowcount != 1:
                    raise RuntimeError("The follow-up job was not attached to its active run.")
    return True


