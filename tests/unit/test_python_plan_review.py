"""The owner request and evaluator outcome use separate scoped interfaces."""
from contextlib import nullcontext
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.kernel import Problem, Scope
from research.persistence.python_plan_review import PythonPlanReviewRequest, PythonPlanReviews, decide_review


class PythonPlanReviewTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan, self.actor = uuid4(), uuid4()
        self.digest = "a" * 64
        self.cursor = Mock()
        self.access = Mock(return_value=nullcontext((self.cursor, self.actor)))
        self.reviews = PythonPlanReviews(self.access)
        self.input = PythonPlanReviewRequest(plan_sha256=self.digest, revision=1)

    def test_request_records_only_exact_pins_and_leaves_execution_unqueued(self):
        self.cursor.fetchone.side_effect = [
            (True,), (self.digest, 1, "true", "owner", {}), None, (True,), None, None, (True,),
            ("pending", None, datetime.now(timezone.utc), None),
        ]
        actual = self.reviews.request(self.scope, Mock(), self.plan, self.input)
        self.assertEqual(actual.status, "pending")
        writes = [call.args for call in self.cursor.execute.call_args_list if "INSERT" in call.args[0]]
        self.assertEqual(len(writes), 1)
        sql, args = writes[0]
        self.assertIn("ar.python_plan_review_requests", sql)
        self.assertEqual(args, (self.scope.workspace_id, self.scope.project_id, self.plan, self.digest, self.actor))

    def test_stale_revision_and_nonowner_are_denied_before_insert(self):
        for row, status in [((self.digest, 2, "true", "owner", {}), 409),
                            ((self.digest, 1, "true", "developer", {}), 403)]:
            self.cursor.reset_mock()
            self.cursor.fetchone.side_effect = [(True,), row]
            with self.assertRaises(Problem) as raised:
                self.reviews.request(self.scope, Mock(), self.plan, self.input)
            self.assertEqual(raised.exception.status, status)
            self.assertTrue(all("INSERT" not in call.args[0] for call in self.cursor.execute.call_args_list))

    def test_evaluator_decision_requires_policy_or_explicit_decline(self):
        transport = Mock(scope=self.scope)
        transport._transaction.return_value = nullcontext(self.cursor)
        self.cursor.fetchone.side_effect = [(True,), (True,)]
        with self.assertRaises(ValueError):
            decide_review(transport, self.plan, self.digest)
        self.assertTrue(decide_review(transport, self.plan, self.digest, profile=("rated-baseline", 2, "b"*64)))
        transport._transaction.assert_called_once_with(evaluating=True)
        self.assertEqual(self.cursor.execute.call_args.args[1],
            (self.scope.workspace_id, self.scope.project_id, self.plan, self.digest, "approved", "rated-baseline", 2, "b"*64, None))

    def test_preattached_ready_version_cannot_bypass_signed_grouping(self):
        version = uuid4()
        plan = {"development_dataset": {"version_id": str(version)},
                "objective_understanding": {"interpretation": {"dataset_group_features": ["left", "angle"]}}}
        for indices in ([0, 1, 2], [0, 1]):
            with self.subTest(indices=indices):
                self.cursor.reset_mock()
                self.cursor.fetchone.side_effect = [
                    (True,), (self.digest, 1, "true", "owner", plan), None, (True,), None,
                    ({"policy": "group-hash-v1", "features": ["left", "angle", "rate"], "group_indices": indices},),
                    None, (True,), ("pending", None, datetime.now(timezone.utc), None),
                ]
                if len(indices) == 3:
                    with self.assertRaises(Problem) as caught:
                        self.reviews.request(self.scope, Mock(), self.plan, self.input)
                    self.assertEqual(caught.exception.code, "DATASET_GROUPING_INCOMPATIBLE")
                    self.assertFalse(any("INSERT" in call.args[0] for call in self.cursor.execute.call_args_list))
                else:
                    self.assertEqual(self.reviews.request(self.scope, Mock(), self.plan, self.input).status, "pending")
                selection = next(call.args for call in self.cursor.execute.call_args_list if "development_source->'split'" in call.args[0])
                self.assertEqual(selection[1], (self.scope.workspace_id, self.scope.project_id, version))
