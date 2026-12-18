from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.kernel import Problem
from research.kernel.research_contracts import ExperimentalExecutionScope, ResearchPlan, ResearchRevision
from research.persistence.research_intake import PostgresResearchIntake, experiment_setup_refresh_available
from tests.unit.test_reviewed_execution_draft import reviewed


class ExperimentSetupRefreshTest(TestCase):
    def setUp(self):
        review = reviewed([("development_dataset", True), ("evaluation_data", True), ("baseline", True)])
        review = review.model_copy(update={"interpretation": review.interpretation.model_copy(
            update={"intent": "Fit and independently evaluate a numerical model against a baseline."})})
        self.saved = ResearchPlan(
            id=uuid4(), objective="Predict continuous values locally on CPU and evaluate MAE.",
            domain="exploratory_research", requested_domain="auto", next_action="Review",
            state="plan_ready", plan_sha256="a"*64,
            experimental_execution_scope=ExperimentalExecutionScope(
                mode="investigation_only", requirement="not_requested",
                runtime="None", evaluation="Not registered"),
            objective_understanding=review,
        )

    def test_exact_refresh_uses_saved_review_without_authorizing_or_changing_objective(self):
        catalog = Mock()
        catalog.read.return_value = self.saved
        self.assertTrue(experiment_setup_refresh_available(self.saved))
        PostgresResearchIntake.revise(catalog, Mock(), Mock(), self.saved.id,
            ResearchRevision(objective=self.saved.objective, plan_sha256=self.saved.plan_sha256), "refresh")
        body = catalog._save_plan.call_args.args[2]
        self.assertEqual(body.objective_understanding, self.saved.objective_understanding)
        self.assertIsNone(body.budget_authorization)
        self.assertTrue(catalog._save_plan.call_args.kwargs["refresh_setup"])
        self.assertNotIn("can_refresh_experiment_setup", self.saved.model_dump())

    def test_unsafe_or_stale_refresh_is_not_advertised(self):
        for changes in ({"objective_understanding": None}, {"requested_domain": "exploratory_research"},
                        {"linked_campaign_id": uuid4()}, {"superseded_by_id": uuid4()},
                        {"constraints": ["Do not run experiments"]}):
            with self.subTest(changes=changes):
                self.assertFalse(experiment_setup_refresh_available(self.saved.model_copy(update=changes)))
        catalog = Mock()
        catalog.read.return_value = self.saved
        with self.assertRaises(Problem) as raised:
            PostgresResearchIntake.revise(catalog, Mock(), Mock(), self.saved.id,
                ResearchRevision(objective=self.saved.objective, plan_sha256="b"*64), "refresh")
        self.assertEqual(raised.exception.code, "PLAN_CHANGED")
        catalog._save_plan.assert_not_called()

    def test_resource_refresh_is_receipt_sized_and_refuses_active_grants(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from research.persistence.research_intake import ExecutionBudget, ResearchResourceBudget
        from dataclasses import asdict

        native = ExecutionBudget()
        saved = ResearchResourceBudget(
            vcpus=native.vcpus, memory_bytes=native.memory_bytes, overlay_bytes=native.overlay_bytes,
            wall_seconds=native.wall_seconds, command_seconds=native.command_seconds, cpu_seconds=native.cpu_seconds,
            address_space_bytes=native.address_space_bytes, open_files=native.open_files, processes=native.processes,
            max_file_bytes=65536, max_dataset_bytes=4096, max_prediction_bytes=4096,
            max_artifact_bytes=0, max_artifacts=0, artifact_retention_seconds=0, max_log_bytes=4096,
            max_evaluation_samples=215, max_candidates_per_sample=1, max_evaluation_bytes=65536)
        plan = self.saved.model_copy(update={
            "inferred_python_draft": True, "python_scalar_reference": True,
            "development_dataset": SimpleNamespace(model_dump=Mock(return_value={"exact": "dataset"})),
            "python_execution_resources": saved,
        })
        cursor, scope = Mock(), Mock()
        cursor.fetchone.return_value = (True,)
        expected = ResearchResourceBudget(**(asdict(saved) | {
            "max_dataset_bytes": 75869, "max_file_bytes": 75869, "max_prediction_bytes": 6882}))
        with (patch("research.persistence.python_plan_review.read_authorization", return_value=None) as auth,
              patch("research.persistence.research_intake._suggest_reference_setup_resources",
                    return_value=expected) as proposed):
            self.assertEqual(PostgresResearchIntake._refresh_resource_proposal(cursor,scope,plan), expected)
            auth.return_value = (None, None, None, "authorized")
            proposed.reset_mock()
            self.assertIsNone(PostgresResearchIntake._refresh_resource_proposal(cursor,scope,plan))
            proposed.assert_not_called()
            auth.return_value = (None, None, None, "expired")
            self.assertIsNone(PostgresResearchIntake._refresh_resource_proposal(cursor,scope,plan))
