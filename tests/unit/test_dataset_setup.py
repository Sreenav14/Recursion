from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from research.orchestration.dataset_setup import continue_setup


class DatasetSetupTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.catalog = Mock()
        self.plan = SimpleNamespace(id=uuid4(), plan_sha256="a"*64, objective="Estimate demand",
                                    superseded_by_id=None, development_dataset=None,
                                    python_evaluation_draft=True, objective_review_pending=False)
        self.imported = SimpleNamespace(id=uuid4(), dataset_id=uuid4(), status="ready")
        self.catalog.content.dataset_imports.return_value = [self.imported]
        self.version = SimpleNamespace(id=uuid4(), dataset_id=self.imported.dataset_id,
                                       verification_status="development_only", corpus_version_id=None)
        self.catalog.content.datasets.return_value = [self.version]
        self.catalog.research.read.return_value = self.plan
        self.catalog.research.revise.return_value = SimpleNamespace(
            id=uuid4(), supersedes_plan_id=self.plan.id, revision=2, plan_sha256="b"*64,
            development_dataset=SimpleNamespace(version_id=self.version.id))
        self.review = SimpleNamespace(status="pending", automatic_start="authorized")
        self.catalog.python_plan_reviews.read.return_value = self.review
        self.args = self.catalog, Mock(), Mock(), self.plan, self.imported

    async def test_slow_import_can_resume_without_repeating_acquisition(self):
        with patch("research.orchestration.dataset_setup.asyncio.sleep", new_callable=AsyncMock):
            self.imported.status = "queued"
            await continue_setup(*self.args)
            self.catalog.research.revise.assert_not_called()
            self.imported.status = "ready"
            await continue_setup(*self.args)
        self.catalog.content.discover_development_inputs.assert_not_called()
        self.catalog.research.revise.assert_called_once()
        self.catalog.python_plan_reviews.request.assert_called_once()
        self.catalog.research_runs.approve.assert_not_called()

    async def test_never_attach_on_expired_revoked_or_superseded_review(self):
        with self.assertLogs(level="WARNING"):
            for state in ("expired", "revoked"):
                self.review.automatic_start = state
                await continue_setup(*self.args)
            self.review.automatic_start = "authorized"
            self.plan.superseded_by_id = uuid4()
            await continue_setup(*self.args)
        self.catalog.research.revise.assert_not_called()
        self.catalog.python_plan_reviews.request.assert_not_called()

    async def test_rejects_failed_or_mismatched_or_ambiguous_datasets(self):
        self.imported.status = "failed"
        await continue_setup(*self.args)
        self.imported.status = "ready"
        self.catalog.content.datasets.return_value = [self.version, self.version]
        await continue_setup(*self.args)
        self.catalog.content.datasets.return_value = [self.version]
        self.version.dataset_id = uuid4()
        await continue_setup(*self.args)
        self.catalog.research.revise.assert_not_called()
        self.catalog.python_plan_reviews.request.assert_not_called()
