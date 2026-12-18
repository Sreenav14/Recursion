from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.kernel import Problem, Scope
from research.kernel.research_contracts import ResearchRunCommand
from research.persistence.research_runs import PostgresResearchRuns


class RegisteredCancellationTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan, self.comparison, self.actor = uuid4(), uuid4(), uuid4()
        self.digest, self.revision = "a" * 64, 2
        self.cursor = Mock()
        self.service = PostgresResearchRuns(
            Mock(return_value=nullcontext((self.cursor, self.actor))), None)
        self.run = Mock()
        self.service._view = Mock(return_value=self.run)
        self.body = ResearchRunCommand(action="cancel_registered_experiment", control_revision=self.revision,
                                       plan_sha256=self.digest, comparison_id=self.comparison)

    def test_exact_command_delegates_once_without_legacy_cancel_and_replays(self):
        who = Mock()
        for outcome in ("accepted", "replayed"):
            self.cursor.reset_mock()
            self.cursor.fetchone.side_effect = [(True,), (outcome,)]
            self.assertIs(self.service.command(self.scope, who, self.plan, self.body), self.run)
            self.service._project.assert_called_with(self.scope, who)
            self.assertEqual(self.cursor.execute.call_count, 2)
            query, ids = self.cursor.execute.call_args.args
            self.assertIn("ar.cancel_registered_python_phase", query)
            self.assertEqual(ids, (self.scope.workspace_id, self.scope.project_id, self.plan, self.digest,
                                   self.comparison, self.revision, self.actor))

    def test_inactive_schema_or_failed_database_authorization_does_not_fall_back(self):
        for rows, code in (
            ([(False,)], "REGISTERED_CANCELLATION_UNAVAILABLE"),
            ([(True,), ("unavailable",)], "REGISTERED_CANCELLATION_UNAVAILABLE"),
            ([(True,), ("forbidden",)], "REGISTERED_CANCELLATION_OWNER_REQUIRED"),
            ([(True,), ("changed",)], "RESEARCH_RUN_CHANGED"),
        ):
            self.cursor.fetchone.side_effect = rows
            with self.assertRaises(Problem) as raised:
                self.service.command(self.scope, Mock(), self.plan, self.body)
            self.assertEqual(raised.exception.code, code)
        self.service._view.assert_not_called()

    def test_legacy_command_has_no_target_and_registered_command_requires_both_pins(self):
        self.assertEqual(ResearchRunCommand(action="cancel", control_revision=0).model_dump(),
                         {"action": "cancel", "control_revision": 0})
        for action, data in (("cancel", {"comparison_id": self.comparison}),
                             ("cancel_registered_experiment", {"plan_sha256": self.digest}),
                             ("cancel_registered_experiment", {"comparison_id": self.comparison})):
            with self.assertRaises(ValueError):
                ResearchRunCommand(action=action, control_revision=0, **data)

    def test_read_side_eligibility_is_exact_and_absent_for_old_schema_or_denied_scope(self):
        read = self.service._can_cancel_registered_experiment
        identity = (self.scope.workspace_id, self.scope.project_id, self.plan)
        self.run.control_state, self.run.control_revision, self.run.plan_sha256 = "running", self.revision, self.digest
        self.assertFalse(read(self.cursor, identity, self.run, None, self.actor))
        self.cursor.execute.assert_not_called()
        for rows, allowed in (([(False,)], False), ([(True,), (False,)], False), ([(True,), (True,)], True)):
            with self.subTest(allowed=allowed, rows=rows):
                self.cursor.reset_mock()
                self.cursor.fetchone.side_effect = rows
                self.assertEqual(read(self.cursor, identity, self.run, self.comparison, self.actor), allowed)
                self.assertEqual(self.cursor.execute.call_count, len(rows))
                if len(rows) == 2:
                    self.assertEqual(self.cursor.execute.call_args.args[1],
                                     (*identity, self.digest, self.comparison, self.revision, self.actor))
        self.cursor.reset_mock()
        self.run.control_state = "cancelled"
        self.assertFalse(read(self.cursor, identity, self.run, self.comparison, self.actor))
        self.cursor.execute.assert_not_called()

    def test_cleanup_hint_is_independent_of_phase_display_and_deadline(self):
        read = self.service._registered_experiment_cleanup_pending
        identity = (self.scope.workspace_id, self.scope.project_id, self.plan)
        self.run.control_state, self.run.plan_sha256 = "cancelled", self.digest
        self.run.work_deadline = None
        for rows, pending in (([(False,)], False), ([(True,), (False,)], False), ([(True,), (True,)], True)):
            with self.subTest(rows=rows):
                self.cursor.reset_mock()
                self.cursor.fetchone.side_effect = rows
                self.assertIs(read(self.cursor, identity, self.run), pending)
                if len(rows) == 2:
                    self.assertEqual(self.cursor.execute.call_args.args[1], (*identity, self.digest))
        self.cursor.reset_mock()
        self.run.control_state = "running"
        self.assertFalse(read(self.cursor, identity, self.run))
        self.cursor.execute.assert_not_called()
