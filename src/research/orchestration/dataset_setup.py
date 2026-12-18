"""Continue a scoped, durable development import without a browser polling loop."""
import asyncio
import logging

from ..kernel import Problem
from ..kernel.research_contracts import ResearchRevision
from ..persistence.python_plan_review import PythonPlanReviewRequest, require_reviewed_grouping


def check_setup(catalog, scope, who, plan, digest, *, allow_replay=False):
    if (plan.plan_sha256 != digest or (plan.superseded_by_id and not allow_replay) or plan.development_dataset
            or not plan.python_evaluation_draft or plan.objective_review_pending):
        raise Problem(409, "DATASET_PLAN_CHANGED", "Plan changed", "Review the current plan before preparing data.")
    catalog.research.objective_preview_actor(scope, who, require_owner=True)
    review = catalog.python_plan_reviews.read(scope, who, plan.id)
    if not review or review.status != "pending" or review.automatic_start not in (None, "authorized"):
        raise Problem(409, "DATASET_SETUP_INACTIVE", "Review inactive", "Request independent review first.")


def attach_ready_import(catalog, scope, who, plan, imported):
    """Revalidate membership, plan and version at the write boundary. Never copy start consent."""
    content = catalog.content
    rows = content.dataset_imports(scope, who, imported.id)
    if len(rows) != 1 or rows[0].dataset_id != imported.dataset_id or rows[0].id != imported.id:
        return "unavailable"
    if rows[0].status != "ready":
        return rows[0].status
    latest = catalog.research.read(scope, who, plan.id)
    check_setup(catalog, scope, who, latest, plan.plan_sha256, allow_replay=True)
    # The numeric import worker uses the import ID as its dataset version ID.
    # A newer or unrelated version of the same dataset cannot satisfy the handoff.
    version = imported.id
    versions = content.datasets(scope, who, imported.dataset_id, version_id=version, limit=2)
    if (len(versions) != 1 or versions[0].id != version or versions[0].dataset_id != imported.dataset_id
            or versions[0].verification_status != "development_only" or versions[0].corpus_version_id is not None):
        return "ambiguous"
    if getattr(latest, "objective_understanding", None):
        with catalog.research._project(scope, who) as (cursor, _):
            require_reviewed_grouping(cursor, scope, version, latest.model_dump(mode="json"))
    # For a superseded plan, revise may only replay the original actor's key
    # and exact payload. Its persistence guard rejects creating a new successor.
    revision = catalog.research.revise(scope, who, plan.id, ResearchRevision(
        objective=latest.objective, plan_sha256=latest.plan_sha256, dataset_version_id=version,
    ), f"attach-{plan.id}-{version}", dataset_setup=True)
    if (revision.supersedes_plan_id != plan.id or not revision.development_dataset
            or (latest.superseded_by_id and revision.id != latest.superseded_by_id)
            or revision.development_dataset.dataset_id != imported.dataset_id
            or revision.development_dataset.version_id != version):
        return "changed"
    catalog.python_plan_reviews.request(scope, who, revision.id, PythonPlanReviewRequest(
        plan_sha256=revision.plan_sha256, revision=revision.revision,
    ))
    return "review_requested"


def resume_attached_review(catalog, scope, who, plan, digest):
    """Resume a saved automatic attachment after a failed review request."""
    check_setup(catalog, scope, who, plan, digest, allow_replay=True)
    if plan.superseded_by_id:
        successor = catalog.research.read(scope, who, plan.superseded_by_id)
        selected = successor.development_dataset
        if selected and successor.supersedes_plan_id == plan.id and not successor.superseded_by_id:
            imports = catalog.content.dataset_imports(scope, who, selected.version_id)
            if (len(imports) == 1 and imports[0].id == selected.version_id
                    and imports[0].dataset_id == selected.dataset_id and imports[0].status == "ready"
                    and attach_ready_import(catalog, scope, who, plan, imports[0]) == "review_requested"):
                return imports[0]
    raise Problem(409, "DATASET_PLAN_CHANGED", "Plan changed", "Open the current plan to request independent review.")


async def continue_setup(catalog, scope, who, plan, imported):
    # Opportunistic fast path only. A committed setup request survives process loss.
    try:
        await asyncio.to_thread(attach_ready_import, catalog, scope, who, plan, imported)
    except Exception as error:
        logging.warning("Dataset setup paused plan=%s error=%s", plan.id, type(error).__name__)


def bind_ready_setup(catalog, scope, who, plan, imported):
    """Record the explicit setup intent even when discovery reused a named input."""
    check_setup(catalog, scope, who, plan, plan.plan_sha256)
    with catalog.research._project(scope, who, write=True) as (cursor, actor):
        if getattr(plan, "objective_understanding", None):
            require_reviewed_grouping(cursor, scope, imported.id, plan.model_dump(mode="json"))
        ids = (scope.workspace_id, scope.project_id, actor, f"setup-v1:{plan.id}")
        cursor.execute("""
            INSERT INTO ar.content_requests
                (workspace_id,project_id,actor_id,operation,request_key,request_sha256,result_id)
            SELECT %s,%s,%s,'dataset_import',%s,r.request_sha256,b.id FROM ar.benchmark_imports b
            JOIN ar.content_requests r ON (r.workspace_id,r.project_id,r.result_id)=(b.workspace_id,b.project_id,b.id)
               AND r.operation='dataset_import'
            WHERE (b.workspace_id,b.project_id,b.id,b.dataset_id)=(%s,%s,%s,%s)
              AND b.status='ready' LIMIT 1
            ON CONFLICT DO NOTHING
        """, (*ids, *ids[:2], imported.id, imported.dataset_id))
        cursor.execute("""
            SELECT result_id FROM ar.content_requests
            WHERE (workspace_id,project_id,actor_id,request_key)=(%s,%s,%s,%s) AND operation='dataset_import'
        """, ids)
        if cursor.fetchone() != (imported.id,):
            raise Problem(409, "DATASET_IMPORT_CHANGED", "Dataset changed", "Refresh the current plan before continuing.")


_SETUP = """
    SELECT r.actor_id,i.id,b.id,b.status,s.id
    FROM ar.research_intakes i
    JOIN ar.content_requests r ON (r.workspace_id,r.project_id)=(i.workspace_id,i.project_id)
        AND r.operation='dataset_import' AND r.request_key='setup-v1:' || i.id::text
    JOIN ar.benchmark_imports b ON (b.workspace_id,b.project_id,b.id)=(r.workspace_id,r.project_id,r.result_id)
    JOIN ar.python_plan_review_requests q ON (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256,q.requested_by)
        =(i.workspace_id,i.project_id,i.id,i.plan_sha256,r.actor_id)
    LEFT JOIN ar.research_intakes s ON (s.workspace_id,s.project_id,s.supersedes_plan_id)
        =(i.workspace_id,i.project_id,i.id)
    WHERE (i.workspace_id,i.project_id)=(%s,%s)
"""


def dataset_setup_status(catalog, scope, who, plan_id):
    with catalog.research._project(scope, who) as (cursor, actor):
        cursor.execute(_SETUP + " AND i.id=%s AND r.actor_id=%s",
                       (scope.workspace_id, scope.project_id, plan_id, actor))
        row = cursor.fetchone()
        if row:
            return {"import_id": row[2], "status": row[3], "successor_plan_id": row[4]}
    return None


def _ready_setups(catalog, scope):
    from ..api.auth import Principal

    with catalog._connect() as connection, connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE ar_control")
        cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(scope.workspace_id),))
        cursor.execute(_SETUP + """
            AND b.status='ready' AND (s.id IS NULL OR (
                s.plan->'development_dataset'->>'version_id'=b.id::text AND NOT EXISTS (
                    SELECT FROM ar.python_plan_review_requests n
                    WHERE (n.workspace_id,n.project_id,n.plan_id)=(s.workspace_id,s.project_id,s.id))
                AND NOT EXISTS (SELECT FROM ar.research_intakes n
                    WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(s.workspace_id,s.project_id,s.id))))
            ORDER BY i.id
        """, (scope.workspace_id, scope.project_id))
        rows = cursor.fetchall()
        if not rows:
            return []
        cursor.execute("SET LOCAL ROLE ar_identity")
        cursor.execute("""
            SELECT id,issuer,subject FROM ar.users
            WHERE id=ANY(%s::uuid[]) AND disabled_at IS NULL
        """, ([row[0] for row in rows],))
        actors = {actor: Principal(subject=subject, issuer=issuer) for actor, issuer, subject in cursor.fetchall()}
        return [(actors[actor], plan, version) for actor, plan, version, _, _ in rows if actor in actors]


def reconcile_dataset_setup(catalog, scope):
    """One commissioned project per sweep. Never grant execution or perform acquisition."""
    try:
        pending = _ready_setups(catalog, scope)
    except Exception as error:
        logging.warning("Dataset setup scan failed project=%s error=%s", scope.project_id, type(error).__name__)
        return False
    for who, plan_id, version in pending:
        try:
            plan = catalog.research.read(scope, who, plan_id)
            imports = catalog.content.dataset_imports(scope, who, version)
            if len(imports) == 1 and imports[0].id == version:
                if attach_ready_import(catalog, scope, who, plan, imports[0]) == "review_requested":
                    return True
        except (Problem, OSError, ValueError) as error:
            logging.warning("Dataset setup deferred plan=%s reason=%s", plan_id, getattr(error, "code", type(error).__name__))
        except Exception as error:
            logging.warning("Dataset setup failed plan=%s error=%s", plan_id, type(error).__name__)
    return False
