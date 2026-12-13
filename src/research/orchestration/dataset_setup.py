"""Continue a scoped, durable development import without a browser polling loop."""
import asyncio
import logging

from ..kernel import Problem
from ..kernel.research_contracts import ResearchRevision
from ..persistence.python_plan_review import PythonPlanReviewRequest


def check_setup(catalog, scope, who, plan, digest):
    if (plan.plan_sha256 != digest or plan.superseded_by_id or plan.development_dataset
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
    check_setup(catalog, scope, who, latest, plan.plan_sha256)
    versions = content.datasets(scope, who, imported.dataset_id, limit=2)
    if (len(versions) != 1 or versions[0].dataset_id != imported.dataset_id
            or versions[0].verification_status != "development_only" or versions[0].corpus_version_id is not None):
        return "ambiguous"
    version = versions[0].id
    revision = catalog.research.revise(scope, who, plan.id, ResearchRevision(
        objective=latest.objective, plan_sha256=latest.plan_sha256, dataset_version_id=version,
    ), f"attach-{plan.id}-{version}")
    if (revision.supersedes_plan_id != plan.id or not revision.development_dataset
            or revision.development_dataset.version_id != version):
        return "changed"
    catalog.python_plan_reviews.request(scope, who, revision.id, PythonPlanReviewRequest(
        plan_sha256=revision.plan_sha256, revision=revision.revision,
    ))
    return "review_requested"


async def continue_setup(catalog, scope, who, plan, imported):
    # The importer owns the durable work. A later explicit retry can reuse its
    # receipt after an API restart. Never loop on failed, stale or uncertain writes.
    try:
        for delay in (0, 1, 2, 4, 8, 10, 10, 10, 10, 10):
            await asyncio.sleep(delay)
            result = await asyncio.to_thread(attach_ready_import, catalog, scope, who, plan, imported)
            if result != "queued":
                return
    except Exception as error:
        logging.warning("Dataset setup paused plan=%s error=%s", plan.id, type(error).__name__)
