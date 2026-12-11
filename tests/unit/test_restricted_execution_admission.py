import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from research.experiments.workspace import ExperimentalWorkspace
from research.persistence.restricted_execution import RestrictedAdmissionError, RestrictedExecutions


def _workspace(expression, parent=None):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "decision.py",
        "files": [{"path": "decision.py", "kind": "source", "content": expression}],
        "metric": "accuracy", "baseline": "integer threshold",
        "acceptance_criterion": "higher score", "representative_inputs": "bounded integers",
    }).manifest(parent)


class RestrictedAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.cursor = Mock()
        self.service = RestrictedExecutions(None)
        self.scope = SimpleNamespace(workspace_id=uuid4(), project_id=uuid4())
        self.plan = uuid4()

    def test_unmigrated_admission_is_blocked_before_reading_new_tables(self):
        self.cursor.fetchone.return_value = (False,)
        self.assertEqual(self.service.readiness(self.cursor, self.scope, self.plan), {
            "status": "blocked", "reason": "restricted_admission_not_migrated",
        })
        with self.assertRaises(RestrictedAdmissionError) as caught:
            self.service.admit(self.cursor, self.scope, self.plan, "a" * 64, actor_id=uuid4(), execution_seconds=30)
        self.assertEqual(caught.exception.reason, "restricted_admission_not_migrated")
        self.assertTrue(all("to_regclass" in call.args[0] for call in self.cursor.execute.call_args_list))

    def _pin(self, expr):
        baseline = _workspace("x >= 1")
        candidate = _workspace(expr, baseline["version_sha256"])
        run = ("a" * 64, "a" * 64, True, "running", {
            "execution_status": "blocked", "experimental_workspaces": [baseline, candidate],
        }, "succeeded", "succeeded", False)
        self.cursor.fetchone.side_effect = [(True,), None, run]
        self.cursor.fetchall.return_value = [(uuid4(), baseline["version_sha256"], candidate["version_sha256"], 90, ["x"])]
        return candidate["version_sha256"]

    def test_pinned_binding_is_not_worker_readiness(self):
        candidate = self._pin("x >= 2")
        self.assertEqual(self.service.readiness(self.cursor, self.scope, self.plan), {
            "status": "blocked", "reason": "restricted_runtime_not_ready",
            "workspace_version_sha256": candidate,
        })

    def test_general_generated_script_is_not_eligible(self):
        self._pin("import csv")
        self.assertEqual(self.service.readiness(self.cursor, self.scope, self.plan, runtime_ready=True), {
            "status": "blocked", "reason": "unsupported_candidate_manifest",
        })

    def test_admission_queues_only_reference_and_never_labels(self):
        comparison, actor, job = (uuid4() for _ in range(3))
        candidate = "b" * 64
        projected = {"comparison_id": comparison, "status": "queued"}
        with (patch.object(self.service, "_schema_ready", return_value=True),
              patch.object(self.service, "_pin", return_value=(comparison, candidate, 40)),
              patch.object(self.service, "read", side_effect=[None, projected]),
              patch("research.persistence.restricted_execution.PostgresJobs._enqueue",
                    return_value=SimpleNamespace(id=job)) as enqueue):
            self.assertEqual(self.service.admit(
                self.cursor, self.scope, self.plan, candidate, actor_id=actor, execution_seconds=30,
                runtime_ready=True), projected)
        enqueue.assert_called_once_with(self.cursor, f"research:{self.plan}:restricted:{comparison}",
                                        "restricted_candidate_execute", {"comparison_id": str(comparison)},
                                        max_attempts=1)
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         (self.scope.workspace_id, self.scope.project_id, self.plan, comparison, actor, job, 30))

    def test_readiness_check_is_scoped_and_missing_migration_fails_closed(self):
        self.cursor.fetchone.return_value = (False,)
        self.assertFalse(self.service.runtime_ready(self.cursor, self.scope))
        self.cursor.fetchone.side_effect = [(True,), (True,)]
        self.assertTrue(self.service.runtime_ready(self.cursor, self.scope))
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         (self.scope.workspace_id, self.scope.project_id))

    def test_reap_is_not_inferred_from_deadline(self):
        self.cursor.fetchone.return_value = (uuid4(), "a" * 64, uuid4(), "scoring", "deadline", None, True)
        projection = self.service.read(self.cursor, self.scope, self.plan)
        self.assertEqual((projection["status"], projection["reason"]), ("blocked", "execution_deadline_expired"))
        self.assertEqual(self.cursor.execute.call_count, 1)

    def test_only_fresh_original_approval_can_arm_automatic_admission(self):
        self.cursor.fetchone.side_effect = [(True,), None]
        with self.assertRaises(RestrictedAdmissionError) as caught:
            self.service.arm_automatic(self.cursor, self.scope, self.plan, actor_id=uuid4(),
                                       execution_seconds=40)
        self.assertEqual(caught.exception.code, "automatic_admission_requires_new_approval")
        self.assertIn("approved_at >= transaction_timestamp()", self.cursor.execute.call_args.args[0])

    def test_worker_does_not_admit_without_both_scoped_workers(self):
        with (patch.object(self.service, "_automatic_schema_ready", return_value=True),
              patch.object(self.service, "runtime_ready", return_value=False),
              patch.object(self.service, "admit") as admit):
            self.assertIsNone(self.service.admit_next_automatic(self.cursor, self.scope))
            admit.assert_not_called()
            self.cursor.execute.assert_not_called()

    def test_automatic_admission_uses_persisted_actor_evaluator_pin_and_original_deadline(self):
        actor, comparison, other_plan = uuid4(), uuid4(), uuid4()
        version = "c" * 64
        deadline = "original deadline"
        self.cursor.fetchall.return_value = [(other_plan, actor, 90, deadline), (self.plan, actor, 30, deadline)]
        with (patch.object(self.service, "_automatic_schema_ready", return_value=True),
              patch.object(self.service, "runtime_ready", return_value=True),
              patch.object(self.service, "_pin", side_effect=[
                  RestrictedAdmissionError("unsupported_candidate_manifest"), (comparison, version, 30)]),
              patch.object(self.service, "admit", return_value={"status": "queued"}) as admit):
            self.assertEqual(self.service.admit_next_automatic(self.cursor, self.scope), {"status": "queued"})
            admit.assert_called_once_with(self.cursor, self.scope, self.plan, version, actor_id=actor,
                                          execution_seconds=30, runtime_ready=True, clamp_to_binding=True,
                                          deadline_cap=deadline)
        self.assertIn("ar.restricted_auto_admissions", self.cursor.execute.call_args.args[0])

    def test_successor_needs_independent_binding_and_current_runtime(self):
        self.cursor.fetchone.side_effect = [(True,), None]
        with (patch.object(self.service, "runtime_ready", return_value=True),
              patch("research.persistence.restricted_execution.PostgresJobs._enqueue") as enqueue):
            self.assertIsNone(self.service.admit_next_successor(self.cursor, self.scope))
            enqueue.assert_not_called()
        statement = self.cursor.execute.call_args.args[0]
        for required in ("ar.restricted_successor_bindings", "r.stage_limit>=4", "a.deadline>clock_timestamp()",
                         "ar.restricted_cohorts", "latest.iteration"):
            self.assertIn(required, statement)
