from contextlib import nullcontext
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from research.kernel import Problem, Scope
from research.orchestration.dataset_setup import attach_ready_import, bind_ready_setup, continue_setup, resume_attached_review


class DatasetSetupTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.catalog = Mock()
        self.plan = SimpleNamespace(id=uuid4(), plan_sha256="a"*64, objective="Estimate demand",
                                    superseded_by_id=None, development_dataset=None,
                                    python_evaluation_draft=True, objective_review_pending=False)
        self.imported = SimpleNamespace(id=uuid4(), dataset_id=uuid4(), status="ready")
        self.catalog.content.dataset_imports.return_value = [self.imported]
        self.version = SimpleNamespace(id=self.imported.id, dataset_id=self.imported.dataset_id,
                                       verification_status="development_only", corpus_version_id=None)
        self.catalog.content.datasets.return_value = [self.version]
        self.revision = SimpleNamespace(
            id=uuid4(), supersedes_plan_id=self.plan.id, revision=2, plan_sha256="b"*64,
            superseded_by_id=None,
            development_dataset=SimpleNamespace(dataset_id=self.imported.dataset_id, version_id=self.version.id))
        self.catalog.research.read.side_effect = lambda scope, actor, plan_id: (
            self.plan if plan_id == self.plan.id else self.revision)
        self.catalog.research.revise.return_value = self.revision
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

    async def test_expired_revoked_or_unrelated_review_cannot_attach(self):
        with self.assertLogs(level="WARNING"):
            for state in ("expired", "revoked"):
                self.review.automatic_start = state
                await continue_setup(*self.args)
            self.review.automatic_start = "authorized"
            self.plan.superseded_by_id = uuid4()
            await continue_setup(*self.args)
        # Only the superseded request tries the exact attachment key. A
        # mismatched successor is rejected even if replay returned a revision.
        self.catalog.research.revise.assert_called_once()
        self.catalog.python_plan_reviews.request.assert_not_called()

    def test_named_reuse_and_automatic_attachment_reject_incompatible_frozen_groups(self):
        self.plan.objective_understanding = True
        self.plan.model_dump = Mock(return_value={"objective_understanding": {"interpretation": {
            "dataset_group_features": ["sweep configuration"],
        }}})
        cursor = Mock()
        cursor.fetchone.return_value = ({"policy": "group-hash-v1", "features": ["sweep configuration", "rate"],
                                          "group_indices": [0, 1]},)
        self.catalog.research._project.return_value = nullcontext((cursor, uuid4()))
        args = self.catalog, Scope.parse(uuid4(), uuid4()), Mock(), self.plan, self.imported
        for handler in (bind_ready_setup, attach_ready_import):
            with self.subTest(handler=handler):
                with self.assertRaises(Problem) as caught:
                    handler(*args)
                self.assertEqual(caught.exception.code, "DATASET_GROUPING_INCOMPATIBLE")
        self.assertFalse(any("INSERT" in call.args[0] for call in cursor.execute.call_args_list))
        self.catalog.research.revise.assert_not_called()
        self.catalog.python_plan_reviews.request.assert_not_called()
        split = ({"policy": "group-hash-v1", "features": ["sweep configuration", "rate"],
                  "group_indices": [0]},)
        cursor.fetchone.side_effect = [split, (self.imported.id,), split]
        bind_ready_setup(*args)
        self.assertEqual(attach_ready_import(*args), "review_requested")
        self.catalog.research.revise.assert_called_once()
        self.catalog.python_plan_reviews.request.assert_called_once()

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

    async def test_review_failure_replays_same_attachment_with_no_start_authorization(self):
        def save_attachment(*args, **kwargs):
            self.plan.superseded_by_id = self.revision.id
            return self.revision

        self.catalog.research.revise.side_effect = save_attachment
        self.catalog.python_plan_reviews.request.side_effect = [OSError("review request interrupted"), None]
        with self.assertLogs(level="WARNING"):
            await continue_setup(*self.args)
        result = resume_attached_review(*self.args[:-1], self.plan.plan_sha256)
        self.assertEqual(result, self.imported)
        first, retry = self.catalog.research.revise.call_args_list
        self.assertEqual(first, retry)
        self.assertEqual(retry.args[-1], f"attach-{self.plan.id}-{self.version.id}")
        requests = self.catalog.python_plan_reviews.request.call_args_list
        self.assertEqual(requests[0], requests[1])
        self.assertEqual(requests[1].args[2], self.revision.id)
        self.assertIsNone(requests[1].args[3].model_budget)
        self.catalog.content.discover_development_inputs.assert_not_called()
        self.catalog.research_runs.approve.assert_not_called()

    async def test_recovery_does_not_review_an_unrelated_successor_with_same_dataset(self):
        self.plan.superseded_by_id = self.revision.id
        self.catalog.research.revise.side_effect = Problem(
            409, "RESEARCH_PLAN_SUPERSEDED", "Conflict", "No original attachment receipt.")
        with self.assertRaises(Problem) as rejected:
            resume_attached_review(*self.args[:-1], self.plan.plan_sha256)
        self.assertEqual(rejected.exception.code, "RESEARCH_PLAN_SUPERSEDED")
        self.catalog.research.revise.assert_called_once()
        self.catalog.python_plan_reviews.request.assert_not_called()
        self.catalog.content.discover_development_inputs.assert_not_called()

    async def test_restart_recovers_ready_import_and_interrupted_review_without_browser(self):
        from research.orchestration.dataset_setup import reconcile_dataset_setup
        _, scope, actor, plan, imported = self.args
        def attach(*args, **kwargs):
            plan.superseded_by_id = self.revision.id
            return self.revision

        self.catalog.research.revise.side_effect = attach
        self.catalog.python_plan_reviews.request.side_effect = [OSError("interrupted"), None]
        with patch("research.orchestration.dataset_setup._ready_setups",
                   side_effect=[[(actor, plan.id, imported.id)], [(actor, plan.id, imported.id)], []]):
            with self.assertLogs(level="WARNING"):
                self.assertFalse(reconcile_dataset_setup(self.catalog, scope))
            self.assertTrue(reconcile_dataset_setup(self.catalog, scope))
            self.assertFalse(reconcile_dataset_setup(self.catalog, scope))
        first, retry = self.catalog.research.revise.call_args_list
        self.assertEqual(first, retry)
        requests = self.catalog.python_plan_reviews.request.call_args_list
        self.assertEqual(requests[0], requests[1])
        self.assertIsNone(requests[1].args[-1].model_budget)
        self.catalog.research_runs.approve.assert_not_called()

    async def test_recovery_denies_changed_version_and_expired_consent(self):
        from research.orchestration.dataset_setup import reconcile_dataset_setup
        _, scope, actor, plan, imported = self.args
        self.review.automatic_start = "expired"
        with patch("research.orchestration.dataset_setup._ready_setups",
                   return_value=[(actor, plan.id, uuid4()), (actor, plan.id, imported.id)]):
            with self.assertLogs(level="WARNING"):
                self.assertFalse(reconcile_dataset_setup(self.catalog, scope))
        self.catalog.research.revise.assert_not_called()
        self.catalog.python_plan_reviews.request.assert_not_called()

    async def test_only_frozen_schema_not_protected_split_or_labels_is_projected(self):
        from research.persistence.research_runs import _verified_input_schema
        cursor, scope = Mock(), Mock()
        dataset = {"dataset_id": str(uuid4()), "version_id": str(uuid4()), "manifest_sha256": "a"*64}
        cursor.fetchone.return_value = (["a", "b"], "y", ["kg", "", "m"], [0])
        self.assertEqual(_verified_input_schema(cursor, scope, dataset),
                         {"features": ["a","b"], "target": "y", "units": ["kg", "", "m"], "group_indices": [0]})
        query, bindings = cursor.execute.call_args.args
        self.assertEqual(bindings, (scope.workspace_id, scope.project_id, *dataset.values()))
        self.assertIn("status='frozen'", query)
        self.assertNotIn("final_sha256", query)
        cursor.fetchone.return_value = (["a"], "a", ["",""], [0])
        self.assertIsNone(_verified_input_schema(cursor, scope, dataset))
        cursor.fetchone.return_value = (["a"], "y", ["", "\n"], [0])
        self.assertIsNone(_verified_input_schema(cursor, scope, dataset))
