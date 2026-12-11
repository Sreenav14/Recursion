from contextlib import contextmanager
import unittest
from uuid import uuid4

from research.api.durable_reports import PostgresResearchRuns
from research.kernel import Problem
from research.kernel.research_contracts import ExperimentalExecutionScope, ResearchApproval, ResearchIntake


class TestExperimentalExecutionScope(unittest.TestCase):
    def test_scope_is_explicit_and_never_guesses_from_objective_words(self):
        objective = "Run an experiment to compare two forecasting algorithms"
        self.assertEqual(ExperimentalExecutionScope.from_intake(ResearchIntake(objective=objective)).mode,
                         "investigation_only")
        missing = ExperimentalExecutionScope.from_intake(ResearchIntake(objective=objective, experiment_required=True))
        self.assertEqual(missing.mode, "unsupported")
        self.assertTrue(missing.blockers)
        reviewed = ExperimentalExecutionScope.from_intake(ResearchIntake(objective=objective, python_evaluation_draft=True))
        self.assertEqual((reviewed.mode, reviewed.requirement), ("reviewed_python", "required"))
        self.assertIn("before any execution", reviewed.evaluation)

    def test_durable_approval_never_queues_investigation_for_a_required_experiment(self):
        for mode, code in [
            ("unsupported", "EXPERIMENT_SCOPE_REQUIRED"),
            ("reviewed_python", "EXPERIMENT_SCOPE_APPROVAL_REQUIRED"),
            ("registered_development", "EXPERIMENT_SCOPE_APPROVAL_REQUIRED"),
        ]:
            with self.subTest(mode=mode):
                self._assert_refused(mode, code)

    def test_scope_cannot_be_broadened_at_approval(self):
        self._assert_refused("investigation_only", "EXPERIMENT_SCOPE_NOT_PROPOSED", automatic=True)

    def _assert_refused(self, mode, code, *, automatic=False):
        digest = "a" * 64

        class Cursor:
            def execute(self, query, identity):
                assert "FROM ar.research_intakes" in query

            def fetchone(self):
                return digest, None, None, None, 1, None, "greenfield_engineering", True, mode

        class Scope:
            workspace_id = uuid4()
            project_id = uuid4()

        @contextmanager
        def project(*args, **kwargs):
            yield Cursor(), uuid4()

        runs = PostgresResearchRuns(None, None)
        runs._project = project
        with self.assertRaises(Problem) as refused:
            runs.approve(Scope(), None, uuid4(), ResearchApproval(plan_sha256=digest, revision=1,
                                                                 automatic_restricted_execution=automatic))
        self.assertEqual(refused.exception.code, code)
