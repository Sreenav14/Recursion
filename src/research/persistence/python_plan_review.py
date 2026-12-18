"""Exact-plan route requests. Application users request; only evaluator credentials decide."""
from datetime import datetime
import re
from typing import Literal
from uuid import UUID

from ..kernel import Problem
from ..kernel.contracts import Contract
from ..kernel.research_contracts import Digest, ObjectiveModelBudget, PlanRevision


class PythonPlanReviewRequest(Contract):
    plan_sha256: Digest
    revision: PlanRevision
    model_budget: ObjectiveModelBudget | None = None
    accept_metered_usage: bool = False
    fetch_public_references: bool = False


def require_development_grouping(cursor, scope, version_id, group_features):
    """Match the signed predictor subset against the exact validated split receipt."""
    if not group_features:
        return
    cursor.execute("""
        SELECT v.development_source->'split'
        FROM ar.dataset_versions v
        WHERE (v.workspace_id,v.project_id,v.id)=(%s,%s,%s)
          AND v.status='frozen' AND v.input_kind='numeric_development'
          AND ar.has_numeric_development_feature_receipt(
              v.workspace_id,v.project_id,v.dataset_id,v.id,v.manifest_sha256::text)
    """, (scope.workspace_id, scope.project_id, version_id))
    row = cursor.fetchone()
    split = row[0] if row else None
    if isinstance(split, dict) and split.get("policy") == "group-hash-v1":
        features, indices = split.get("features"), split.get("group_indices")
        if (type(features) is list and all(type(header) is str for header in features)
                and len(set(features)) == len(features) and type(indices) is list and indices
                and all(type(index) is int and 0 <= index < len(features) for index in indices)
                and len(set(indices)) == len(indices)
                and {features[index] for index in indices} == set(group_features)):
            return
    raise Problem(409, "DATASET_GROUPING_INCOMPATIBLE", "Dataset grouping incompatible",
                  "Use a frozen development dataset split by the exact predictor headers in the reviewed plan.")


def require_reviewed_grouping(cursor, scope, version_id, plan):
    from ..evaluation.catalog_table import grouping_requested

    review = plan.get("objective_understanding") or {}
    interpretation = review.get("interpretation") or {}
    group_features = interpretation.get("dataset_group_features")
    if not group_features and grouping_requested(
        plan.get("objective", ""), *plan.get("constraints", ()), *interpretation.get("declared_constraints", ()),
        *(answer["answer"] for answer in review.get("clarification_answers", ())),
    ):
        raise Problem(409, "DATASET_GROUPING_UNRESOLVED", "Dataset grouping needs review",
                      "Confirm the exact predictor headers required for grouping before requesting independent review.")
    require_development_grouping(cursor, scope, version_id, group_features)


class SetupCheck(Contract):
    key: Literal["dataset", "dataset_source", "feature", "metric", "runtime", "baseline"]
    state: Literal["ready", "blocked", "waiting"]
    detail: str


class DatasetSetupView(Contract):
    import_id: UUID
    status: Literal["queued", "ready", "failed"]
    successor_plan_id: UUID | None = None


class PythonPlanReviewView(Contract):
    dataset_setup: DatasetSetupView | None = None
    setup_checks: list[SetupCheck] | None = None
    status: Literal["pending", "approved", "declined", "approval_stale"]
    reason: Literal["no_approved_dataset", "no_approved_baseline", "policy_mismatch", "out_of_scope"] | None
    requested_at: datetime
    decided_at: datetime | None
    automatic_start: Literal["authorized", "revoked", "expired", "started"] | None = None
    project_has_review_profile: bool | None = None
    evaluation_package_status: Literal[
        "unavailable", "missing_assets", "existing_profile_needs_package", "package_requested"
    ] | None = None
    suggested_evaluation_metric: Literal["mae", "rmse", "recall_at_k", "ndcg_at_k"] | None = None
    suggested_evaluation_k: int | None = None
    suggested_evaluation_metric_reason: Literal["verified_scalar_typical_error"] | None = None
    automatic_setup_blocker: Literal[
        "select_development_dataset", "development_dataset_not_ready", "feature_receipt_unavailable",
        "feature_receipt_missing", "confirm_independent_scoring_rule", "approved_runtime_required",
        "runtime_catalog_needs_review", "approved_baseline_required", "exact_profile_compatibility_unverified",
    ] | None = None


def _available(cursor):
    cursor.execute("SELECT to_regprocedure('ar.python_plan_review_view(uuid,uuid,uuid,text)') IS NOT NULL")
    return cursor.fetchone() == (True,)


def authorization_available(cursor):
    cursor.execute("SELECT to_regprocedure('ar.next_authorized_python_plan(uuid,uuid,text)') IS NOT NULL")
    return cursor.fetchone() == (True,)


def public_consent_available(cursor):
    cursor.execute("""SELECT EXISTS(SELECT 1 FROM pg_attribute
           WHERE attrelid=to_regclass('ar.python_plan_authorizations')
             AND attname='public_hosts_sha256' AND NOT attisdropped)""")
    return cursor.fetchone() == (True,)


def read_authorization(cursor, identity, digest):
    if not authorization_available(cursor):
        return None
    cursor.execute("""
        SELECT a.model_runtime_sha256,a.model_budget,a.authorized_by,
            CASE WHEN r.plan_id IS NOT NULL THEN 'started' WHEN v.plan_id IS NOT NULL THEN 'revoked'
                 WHEN a.expires_at<=clock_timestamp() THEN 'expired' ELSE 'authorized' END, to_jsonb(a)->>'public_hosts_sha256'
        FROM ar.python_plan_authorizations a
        LEFT JOIN ar.python_plan_authorization_revocations v USING(workspace_id,project_id,plan_id,plan_sha256)
        LEFT JOIN ar.research_runs r USING(workspace_id,project_id,plan_id,plan_sha256)
        WHERE (a.workspace_id,a.project_id,a.plan_id,a.plan_sha256)=(%s,%s,%s,%s)
    """, (*identity, digest))
    return cursor.fetchone()


def validate_automatic_budget(budget, *, metered_consent=False):
    if (budget.local_aggregate_opt_out and (not metered_consent or budget.specialist_budget is not None)
            or budget.max_spend_micros != 0 or budget.max_calls is None or not 4 <= budget.max_calls <= 6
            or budget.max_tokens > 24_000 or budget.max_iterations > 1):
        raise Problem(422, "PYTHON_AUTO_BUDGET_INVALID", "Validation Failed",
                      "Authorize local research with 4–6 calls, at most 24,000 tokens and one follow-up.")


def read_review(cursor, identity, digest, *, include_authorization=False):
    if not _available(cursor):
        return None
    cursor.execute("SELECT * FROM ar.python_plan_review_view(%s,%s,%s,%s)", (*identity, digest))
    row = cursor.fetchone()
    if row is None:
        return None
    consent = read_authorization(cursor, identity, digest) if include_authorization else None
    has_review_profile = None
    if include_authorization and row[0] == "pending":
        cursor.execute("SELECT to_regprocedure('ar.python_project_has_review_profile(uuid,uuid)') IS NOT NULL")
        if cursor.fetchone() == (True,):
            cursor.execute("SELECT ar.python_project_has_review_profile(%s,%s)", identity[:2])
            has_review_profile = cursor.fetchone() == (True,)
    return PythonPlanReviewView(status=row[0], reason=row[1], requested_at=row[2], decided_at=row[3],
                                automatic_start=consent[3] if consent else None,
                                project_has_review_profile=has_review_profile)


class PythonPlanReviews:
    def __init__(self, project_access):
        self._project = project_access

    def read(self, scope, who, plan_id):
        identity = (scope.workspace_id, scope.project_id, plan_id)
        with self._project(scope, who) as (cursor, _):
            cursor.execute("""SELECT plan_sha256 FROM ar.research_intakes
                              WHERE (workspace_id,project_id,id)=(%s,%s,%s)""", identity)
            row = cursor.fetchone()
            return read_review(cursor, identity, row[0], include_authorization=True) if row else None

    def automatic_consent_ready(self, scope, who, *, public=False):
        with self._project(scope, who) as (cursor, actor):
            cursor.execute("""SELECT EXISTS (
                SELECT 1 FROM ar.projects p
                JOIN ar.memberships m ON m.workspace_id=p.workspace_id
                WHERE (p.workspace_id,p.id)=(%s,%s) AND p.status='active'
                  AND m.user_id=%s AND m.role='owner')""", (scope.workspace_id, scope.project_id, actor))
            return (cursor.fetchone() == (True,) and _available(cursor)
                    and authorization_available(cursor) and (not public or public_consent_available(cursor)))

    def public_consent_ready(self, scope, who):
        return self.automatic_consent_ready(scope, who, public=True)

    def request(self, scope, who, plan_id, request, *, model_runtime_sha256=None, public_hosts_sha256=None):
        from .research_intake import require_current_plan

        identity = (scope.workspace_id, scope.project_id, plan_id)
        budget = request.model_budget
        if request.fetch_public_references and (budget is None or not public_hosts_sha256):
            raise Problem(409, "PYTHON_PUBLIC_REFERENCES_UNAVAILABLE", "Conflict",
                          "Public references require an exact bounded authorization and configured public destinations.")
        public_hosts_sha256 = public_hosts_sha256 if request.fetch_public_references else None
        if budget is not None:
            validate_automatic_budget(budget, metered_consent=request.accept_metered_usage)
            if not model_runtime_sha256 or not re.fullmatch(r"[a-f0-9]{64}", model_runtime_sha256):
                raise Problem(409, "PYTHON_AUTO_MODEL_UNAVAILABLE", "Conflict",
                              "An approved local model configuration is required for automatic start.")
        with self._project(scope, who, write=True) as (cursor, actor):
            if not _available(cursor):
                raise Problem(409, "PYTHON_PLAN_REVIEW_UNAVAILABLE", "Conflict", "Independent plan review is not available on this deployment.")
            cursor.execute("""
                SELECT i.plan_sha256,(i.plan->>'revision')::bigint,i.plan->>'python_evaluation_draft',m.role,
                       i.plan
                FROM ar.research_intakes i JOIN ar.memberships m ON (m.workspace_id,m.user_id)=(i.workspace_id,%s)
                WHERE (i.workspace_id,i.project_id,i.id)=(%s,%s,%s)
            """, (actor, *identity))
            row = cursor.fetchone()
            if row is None:
                raise Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Research plan not found.")
            digest, revision, draft, role, plan = row
            if role != "owner":
                raise Problem(403, "PYTHON_PLAN_REVIEW_OWNER_REQUIRED", "Forbidden", "A workspace owner must request independent plan review.")
            if (digest, revision) != (request.plan_sha256, request.revision):
                raise Problem(409, "PLAN_CHANGED", "Conflict", "Review the current plan before requesting independent approval.")
            if draft != "true":
                raise Problem(409, "PYTHON_PLAN_REVIEW_NOT_PROPOSED", "Conflict", "Prepare a reviewed Python experiment plan before requesting approval.")
            require_current_plan(cursor, identity)
            first = read_review(cursor, identity, digest)
            if first is not None and budget is None:
                return read_review(cursor, identity, digest, include_authorization=True)
            if version_id := (plan.get("development_dataset") or {}).get("version_id"):
                require_reviewed_grouping(cursor, scope, UUID(version_id), plan)
            if first is not None and first.status in ("declined", "approval_stale"):
                raise Problem(409, "PYTHON_AUTO_REVIEW_REJECTED", "Conflict",
                              "This plan cannot start automatically after its independent review outcome. Revise the plan first.")
            cursor.execute("""SELECT 1 FROM ar.research_runs
                              WHERE (workspace_id,project_id,plan_id)=(%s,%s,%s)""", identity)
            if cursor.fetchone() is not None:
                raise Problem(409, "PYTHON_PLAN_ALREADY_RUNNING", "Conflict", "This plan already has a run; review its exact candidate in the run view.")
            cursor.execute("SELECT set_config('app.user_id', %s, true)", (str(actor),))
            cursor.execute("""
                INSERT INTO ar.python_plan_review_requests
                    (workspace_id,project_id,plan_id,plan_sha256,requested_by)
                VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT (workspace_id,project_id,plan_id) DO NOTHING
            """, (*identity, digest, actor))
            saved = read_review(cursor, identity, digest)
            if saved is None:
                raise Problem(409, "PYTHON_PLAN_REVIEW_UNAVAILABLE", "Conflict", "Independent plan review is not available for this project.")
            if budget is None:
                return saved
            if not authorization_available(cursor):
                raise Problem(409, "PYTHON_AUTO_AUTHORIZATION_UNAVAILABLE", "Conflict",
                              "Automatic start authorization is not available on this deployment.")
            import json

            budget_data = budget.model_dump(mode="json")
            column, placeholder, public_args = "", "", ()
            if public_hosts_sha256:
                if not public_consent_available(cursor):
                    raise Problem(409, "PYTHON_PUBLIC_REFERENCES_UNAVAILABLE", "Conflict",
                                  "Durable public reference consent is unavailable on this database version.")
                column, placeholder, public_args = ",public_hosts_sha256", ",%s", (public_hosts_sha256,)

            cursor.execute(f"""
                INSERT INTO ar.python_plan_authorizations
                    (workspace_id,project_id,plan_id,plan_sha256,model_runtime_sha256,authorized_by,model_budget{column})
                VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb{placeholder})
                ON CONFLICT (workspace_id,project_id,plan_id) DO NOTHING
            """, (*identity, digest, model_runtime_sha256, actor, json.dumps(budget_data), *public_args))
            existing = read_authorization(cursor, identity, digest)
            if existing != (model_runtime_sha256, budget_data, actor, "authorized", public_hosts_sha256):
                raise Problem(409, "PYTHON_AUTO_AUTHORIZATION_CHANGED", "Conflict",
                              "The automatic start authorization is immutable. Open a new plan revision to change it.")
            return saved.model_copy(update={"automatic_start": "authorized"})

    def revoke_authorization(self, scope, who, plan_id, request):
        identity = (scope.workspace_id, scope.project_id, plan_id)
        with self._project(scope, who, write=True) as (cursor, actor):
            cursor.execute("""
                SELECT i.plan_sha256,(i.plan->>'revision')::bigint,m.role
                FROM ar.research_intakes i JOIN ar.memberships m ON (m.workspace_id,m.user_id)=(i.workspace_id,%s)
                WHERE (i.workspace_id,i.project_id,i.id)=(%s,%s,%s)
            """, (actor, *identity))
            row = cursor.fetchone()
            if not row or row[:2] != (request.plan_sha256, request.revision):
                raise Problem(409, "PLAN_CHANGED", "Conflict", "Open the authorized plan before canceling automatic start.")
            if row[2] != "owner":
                raise Problem(403, "PYTHON_PLAN_REVIEW_OWNER_REQUIRED", "Forbidden", "A workspace owner must cancel automatic start.")
            digest = row[0]
            state = read_authorization(cursor, identity, digest)
            if not state or state[3] == "started":
                raise Problem(409, "PYTHON_AUTO_AUTHORIZATION_NOT_PENDING", "Conflict",
                              "Automatic start is not pending. Use the run's cancel action if it already started.")
            cursor.execute("SELECT set_config('app.user_id', %s, true)", (str(actor),))
            cursor.execute("""
                INSERT INTO ar.python_plan_authorization_revocations
                    (workspace_id,project_id,plan_id,plan_sha256,revoked_by)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
            """, (*identity, digest, actor))
            result = read_review(cursor, identity, digest, include_authorization=True)
            if result is None:
                raise RuntimeError("The revoked plan authorization is not visible.")
            return result


def pending_reviews(transport, *, limit=8):
    """The request queue is visible only to a separately scoped evaluator credential."""
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Review limit must be between 1 and 20")
    with transport._transaction(evaluating=True) as cursor:
        if not _available(cursor):
            return ()
        cursor.execute("SELECT * FROM ar.pending_python_plan_reviews(%s,%s,%s)",
                       (transport.scope.workspace_id, transport.scope.project_id, limit))
        return tuple(cursor.fetchall())


def decide_review(transport, plan_id: UUID, plan_sha256: Digest, *, profile=None, decline_reason=None):
    """Use one exact, already approved profile or record an explicit independent decline."""
    if (profile is None) == (decline_reason is None):
        raise ValueError("Provide exactly one approved profile or decline reason")
    slug, revision, digest = profile if profile is not None else (None, None, None)
    with transport._transaction(evaluating=True) as cursor:
        if not _available(cursor):
            return False
        cursor.execute("SELECT ar.decide_python_plan_review(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                       (transport.scope.workspace_id, transport.scope.project_id, plan_id, plan_sha256,
                        "approved" if profile is not None else "declined", slug, revision, digest, decline_reason))
        return cursor.fetchone() == (True,)


def allows_baseline(cursor, scope, plan_id, plan_sha256, baseline_profile):
    cursor.execute("SELECT to_regprocedure('ar.python_plan_review_allows_baseline(uuid,uuid,uuid,text,text,integer,text)') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return True  # Before 0099 the pre-run approval gate cannot start.
    if type(plan_sha256) is not str or not re.fullmatch(r"[a-f0-9]{64}", plan_sha256):
        return False
    cursor.execute("SELECT ar.python_plan_review_allows_baseline(%s,%s,%s,%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, plan_id, plan_sha256, *baseline_profile))
    return cursor.fetchone() == (True,)
