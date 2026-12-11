"""The existing start route only selects an exact, independently ready v2 comparison."""

import os
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch, sentinel
from uuid import uuid4

import research.api  # Initialize the public API before its persistence dependencies.
from research.kernel import Problem
from research.persistence.object_result_transport import ObjectResearchExecutions, ObjectResultTransport
from research.persistence.research_runs import PostgresResearchRuns


class ObjectUIAdmissionTests(TestCase):
    def setUp(self):
        self.cursor = Mock()
        self.cursor.fetchone.return_value = ({"max_elapsed_seconds": 250, "max_stages": 4},)
        self.actor = uuid4()
        self.scope = SimpleNamespace(workspace_id=uuid4(), project_id=uuid4())
        self.plan = uuid4()
        self.version = "a" * 64
        self.comparison = uuid4()
        self.runs = PostgresResearchRuns(lambda *args, **kwargs: nullcontext((self.cursor, self.actor)), None)
        self.runs._view = Mock(return_value=SimpleNamespace(
            mode="objective_review", control_state="running", investigation=SimpleNamespace(status="succeeded"),
        ))
        self.runs.read = Mock(return_value=sentinel.run)
        self.runs._objects = Mock()
        self.runs._objects.read.return_value = None
        self.runs._restricted = Mock()

    def launch(self):
        return self.runs.start_restricted_execution(self.scope, sentinel.who, self.plan, self.version)

    def test_disabled_object_launch_keeps_existing_v1_start_behavior(self):
        with patch.dict(os.environ, {"RECURSION_ENABLE_OBJECT_RESEARCH": "0"}):
            self.assertEqual(self.launch(), sentinel.run)
        self.runs._objects.readiness.assert_not_called()
        self.runs._objects.admit.assert_not_called()
        self.runs._restricted.admit.assert_called_once()

    def test_ui_start_targets_only_matching_object_compare_and_bounded_budget(self):
        self.runs._objects.readiness.return_value = {"status": "eligible", "comparison_id": self.comparison,
                                                     "workspace_version_sha256": self.version}
        with patch.dict(os.environ, {"RECURSION_ENABLE_OBJECT_RESEARCH": "1"}):
            self.assertEqual(self.launch(), sentinel.run)
        self.runs._objects.readiness.assert_called_once_with(self.cursor, self.scope, self.plan, self.version)
        self.runs._objects.admit.assert_called_once_with(
            self.cursor, self.scope, self.plan, self.comparison, actor_id=self.actor,
            execution_seconds=250, runtime_ready=True,
        )
        self.runs._restricted.admit.assert_not_called()

    def test_unready_object_candidate_does_not_downgrade_to_v1(self):
        self.runs._objects.readiness.return_value = {"status": "blocked", "reason": "object_runtime_not_ready"}
        with patch.dict(os.environ, {"RECURSION_ENABLE_OBJECT_RESEARCH": "1"}), self.assertRaises(Problem) as caught:
            self.launch()
        self.assertEqual(caught.exception.status, 409)
        self.runs._objects.admit.assert_not_called()
        self.runs._restricted.admit.assert_not_called()

    def test_existing_object_phase_is_idempotent_without_fresh_heartbeat(self):
        self.runs._objects.read.return_value = {"status": "queued", "workspace_version_sha256": self.version}
        with patch.dict(os.environ, {"RECURSION_ENABLE_OBJECT_RESEARCH": "0"}):
            self.assertEqual(self.launch(), sentinel.run)
        self.runs._objects.readiness.assert_not_called()
        self.runs._objects.admit.assert_not_called()
        self.runs._restricted.admit.assert_not_called()

    def test_readiness_only_returns_sanitized_selection_fields(self):
        service = ObjectResearchExecutions(None)
        self.cursor.fetchone.side_effect = [(True,), ({"status": "blocked", "reason": "object_runtime_not_ready",
            "comparison_id": self.comparison, "workspace_version_sha256": self.version,
            "case_object": {"key": "private"}, "baseline_profile": "internal"},)]
        self.assertEqual(service.readiness(self.cursor, self.scope, self.plan, self.version), {
            "status": "blocked", "reason": "object_runtime_not_ready", "comparison_id": self.comparison,
            "workspace_version_sha256": self.version,
        })

    def test_object_heartbeat_routes_through_separate_role_and_exact_image(self):
        worker = ObjectResultTransport(None, self.scope)
        self.cursor.fetchone.side_effect = [(True,), (True,)]
        image = "sha256:" + "b" * 64
        with patch.object(worker, "_transaction", return_value=nullcontext(self.cursor)) as transaction:
            self.assertTrue(worker.record_object_readiness(evaluating=True, ready=True, runtime_version="0.8.4",
                                                         image_digest=image))
        transaction.assert_called_once_with(evaluating=True)
        sql, args = self.cursor.execute.call_args.args
        self.assertIn("ar.record_object_readiness", sql)
        self.assertEqual(args, (self.scope.workspace_id, self.scope.project_id, True, True, "0.8.4", image))
