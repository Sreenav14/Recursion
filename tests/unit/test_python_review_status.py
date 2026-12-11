"""The scoped review diagnostic channel conveys no raw evaluator data or approval."""
from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.kernel import Scope
from research.persistence.python_review_status import note_status, read_status


class PythonReviewStatusTest(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan = uuid4()
        self.digest = "f" * 64
        self.cursor = Mock()
        self.transport = Mock(scope=self.scope)
        self.transport._transaction.return_value = nullcontext(self.cursor)

    def test_old_schema_is_missing_status_not_an_approval(self):
        self.cursor.fetchone.return_value = (False,)
        self.assertIsNone(read_status(self.cursor, self.scope, self.plan, self.digest))
        self.assertFalse(note_status(self.transport, self.plan, self.digest, "object_review_policy_missing"))
        self.assertEqual(self.cursor.execute.call_count, 2)

    def test_only_exact_plan_and_diagnostic_code_cross_the_wire(self):
        self.cursor.fetchone.side_effect = [(True,), (True,), (True,), ("object_review_candidate_unapproved",)]
        reason = "object_review_candidate_unapproved"
        self.assertTrue(note_status(self.transport, self.plan, self.digest, reason))
        self.assertEqual(read_status(self.cursor, self.scope, self.plan, self.digest), reason)
        self.transport._transaction.assert_called_once_with(evaluating=True)
        pins = (self.scope.workspace_id, self.scope.project_id, self.plan, self.digest)
        observed = self.cursor.execute.call_args_list[1].args
        projected = self.cursor.execute.call_args_list[3].args
        self.assertEqual(observed[1], (*pins, reason))
        self.assertEqual(projected[1], pins)
