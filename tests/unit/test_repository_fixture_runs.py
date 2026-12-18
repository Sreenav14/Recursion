from contextlib import contextmanager
from dataclasses import replace
import json
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from research.campaigns.jobs import Job
from research.evaluation.repository_equivalence import fixture_fingerprint
from research.evaluation.repository_confirmation import work_repository_confirmation
from research.evaluation.repository_fixtures import DEFAULT_FIXTURE, FIXTURES
from research.kernel import Problem, Scope
from research.kernel import fingerprint
from research.kernel.research_contracts import ResearchApproval, ResearchMemory, ResearchRunCommand, SourcePath
from research.persistence.research_runs import PostgresResearchRuns, run_fixture_job
from research.orchestration.repository_review import adopt_test_scope, repository_review_fingerprint


class ResearchRunTests(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.plan = uuid4()
        self.who = object()
        self.cursor = Mock(rowcount=1)
        self.store = PostgresResearchRuns(self.access, Mock())
        self.digest = "d" * 64
        self.fixture = fixture_fingerprint()
        self.approval = ResearchApproval(plan_sha256=self.digest, revision=1)

    @contextmanager
    def access(self, scope, who, *, write=False):
        self.assertEqual(scope, self.scope)
        self.assertIs(who, self.who)
        self.assertTrue(write)
        yield self.cursor, uuid4()

    @contextmanager
    def transaction(self):
        yield self.cursor

    def rendered(self, state="running", revision=0, investigation="queued", experiment="queued", fixture=None, static=False):
        return (self.plan, self.digest, investigation, 0, None, None, experiment, 0, None, None,
                uuid4(), None, None, uuid4(), None, None, state, revision, fixture,
                fixture == "feature_flags_v1", None, None, None, None, None, None, None, static, *(None,) * 16, False)

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_approval_enqueues_distinct_lanes_once_in_the_same_transaction(self, queue_type):
        rendered = self.rendered()
        self.cursor.fetchone.side_effect = [(self.digest, None, self.fixture, None, 1, None, "repository", False, None), None, None, None, rendered]
        enqueue = queue_type.return_value._enqueue
        enqueue.side_effect = [Mock(id=uuid4()), Mock(id=uuid4())]
        run = self.store.approve(self.scope, self.who, self.plan, self.approval)
        self.assertEqual((run.investigation.status, run.experiment.status), ("queued", "queued"))
        self.assertEqual([call.args[2] for call in enqueue.call_args_list],
                         ["repository_fixture_investigation", "repository_fixture_experiment"])
        self.assertTrue(all(call.args[0] is self.cursor for call in enqueue.call_args_list))
        self.cursor.fetchone.side_effect = [(self.digest, None, self.fixture, None, 1, None, "repository", False, None), rendered]
        self.assertEqual(self.store.approve(self.scope, self.who, self.plan, self.approval), run)
        self.assertEqual(enqueue.call_count, 2)

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_wrong_digest_and_uploaded_sources_never_enqueue(self, queue_type):
        for row, code in [
            (("a" * 64, None, self.fixture, None, 1), "PLAN_CHANGED"),
            ((self.digest, None, self.fixture, None, 2), "PLAN_CHANGED"),
            ((self.digest, uuid4(), self.fixture, None, 1), "RESEARCH_EXECUTION_BLOCKED"),
            ((self.digest, None, "a" * 64, None, 1), "FIXTURE_CHANGED"),
            ((self.digest, None, self.fixture, "feature_flags_v1", 1), "FIXTURE_CHANGED"),
        ]:
            with self.subTest(code=code), self.assertRaises(Problem) as caught:
                self.cursor.fetchone.side_effect = [(*row, None, "repository", False, None), None, None]
                self.store.approve(self.scope, self.who, self.plan, self.approval)
            self.assertEqual(caught.exception.code, code)
        queue_type.assert_not_called()

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_second_active_plan_does_not_add_jobs(self, queue_type):
        self.cursor.fetchone.side_effect = [(self.digest, None, self.fixture, None, 1, None, "repository", False, None), None, None, (1,)]
        with self.assertRaises(Problem) as caught:
            self.store.approve(self.scope, self.who, self.plan, self.approval)
        self.assertEqual(caught.exception.code, "RESEARCH_RUN_BUSY")
        queue_type.assert_not_called()

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_approved_greenfield_objective_queues_work_without_a_snapshot(self, queue_type):
        enqueue = queue_type.return_value._enqueue
        enqueue.side_effect = [Mock(id=uuid4()), Mock(id=uuid4())]
        rendered = (*self.rendered()[:-1], True)
        self.cursor.fetchone.side_effect = [
            (self.digest, None, None, None, 1, None, "greenfield_engineering", False, None),
            None, None, None, rendered,
        ]
        result = self.store.approve(self.scope, self.who, self.plan, self.approval)
        self.assertEqual(result.mode, "objective_review")
        self.assertEqual(enqueue.call_count, 2)
        self.assertFalse(result.confirmation_required)

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_conflicting_mode_names_the_setting_without_launching_again(self, jobs):
        self.cursor.fetchone.side_effect = [
            (self.digest, None, None, None, 1, None, "greenfield_engineering", False, None),
            (*self.rendered()[:-1], True), ({"model_execution": "local_development"},),
        ]
        with self.assertRaises(Problem) as caught:
            self.store.approve(self.scope, self.who, self.plan, self.approval)
        self.assertEqual(caught.exception.code, "MODEL_EXECUTION_CHANGED")
        self.assertIn("execution mode", caught.exception.detail)
        jobs.assert_not_called()

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_experimental_workspace_requires_model_execution_before_queueing(self, queue_type):
        self.cursor.fetchone.return_value = (self.digest, None, None, None, 1, None, "greenfield_engineering", True, None)
        with self.assertRaises(Problem) as caught:
            self.store.approve(self.scope, self.who, self.plan, self.approval)
        self.assertEqual(caught.exception.code, "EXPERIMENTAL_WORKSPACE_REQUIRES_MODEL")
        queue_type.assert_not_called()

    @patch("research.persistence.research_runs.research_memory")
    @patch("research.persistence.research_runs.PostgresJobs")
    def test_exploratory_worker_publishes_matching_project_evidence_after_fence(self, queue_type, memory):
        matching = ResearchMemory(plan_id=uuid4(), plan_sha256=self.digest, receipt_sha256=self.fixture,
                                  objective="Review accessibility evidence", domain="repository",
                                  outcome="static_review_completed", evidence="static")
        memory.return_value = [matching, matching.model_copy(update={"objective": "Compare array sorting"})]
        queue = queue_type.return_value
        queue._transaction.side_effect = self.transaction
        queue._claim.return_value = Job(uuid4(), self.scope.project_id, "investigate", "repository_fixture_investigation",
                                        {}, fencing_token=5)
        plan = {"domain": "exploratory_research", "objective": "Investigate accessibility evidence"}
        bound = (None, None, self.plan, False, None, plan, None, None, True)
        self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (True,), (None, 2, None)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "investigation"))
        memory.assert_called_once_with(self.cursor, self.scope)
        published = next(call for call in self.cursor.execute.call_args_list if "SET investigation_evidence" in call.args[0])
        self.assertEqual(json.loads(published.args[1][0])["references"], [matching.model_dump(mode="json")])
        queue._enqueue.assert_not_called()

    @patch("research.persistence.research_runs.research_memory", return_value=[])
    @patch("research.persistence.research_runs.PostgresJobs")
    def test_objective_dispatch_failure_publishes_only_safe_lane_code(self, queue_type, _memory):
        from contextlib import nullcontext
        from research.intelligence.gateway_errors import ProviderDispatchError
        from research.intelligence.litellm_adapter import (
            LiteLLMConfigurationError, LiteLLMRequestError, LiteLLMUncertainError,
        )

        for cause, code in (
            (LiteLLMUncertainError, "objective_model_outcome_uncertain"),
            (LiteLLMConfigurationError, "objective_model_provider_configuration_rejected"),
            (LiteLLMRequestError, "objective_model_provider_request_or_response_rejected"),
            (RuntimeError, "objective_model_route_or_provider_failed"),
        ):
            with self.subTest(cause=cause):
                self.cursor.reset_mock()
                queue = queue_type.return_value
                queue._transaction.side_effect = self.transaction
                queue.maintain_lease.return_value = nullcontext(lambda: True)
                queue._claim.return_value = Job(
                    uuid4(), self.scope.project_id, "investigate", "repository_fixture_investigation",
                    {"model_execution": "local_development"}, fencing_token=5,
                )
                plan = {"domain": "exploratory_research", "objective": "Review public literature."}
                bound = (None, None, self.plan, False, None, plan, None, None, True)
                self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (True,)]
                failure = ProviderDispatchError("unpublished transport detail")
                failure.__cause__ = cause("unpublished provider detail")
                with patch("research.orchestration.objective_research.conduct_objective_study", side_effect=failure):
                    self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "investigation", objective_runtime=Mock()))
                finish = next(call for call in self.cursor.execute.call_args_list if "ar.finish_job" in call.args[0])
                self.assertEqual(finish.args[1][-2:], ("failed", code))
                self.assertFalse(any("investigation_evidence =" in call.args[0] for call in self.cursor.execute.call_args_list))
                queue._enqueue.assert_not_called()

    @patch("research.persistence.research_runs.research_memory", return_value=[])
    @patch("research.persistence.research_runs.PostgresJobs")
    def test_checkpoint_evidence_failure_settles_exact_lease_without_receipt_or_successor(self, queue_type, _memory):
        from contextlib import nullcontext
        from research.knowledge.project_evidence import ProjectEvidenceUnavailable

        queue = queue_type.return_value
        queue._transaction.side_effect = self.transaction
        queue.maintain_lease.return_value = nullcontext(lambda: True)
        job_id = uuid4()
        queue._claim.return_value = Job(job_id, self.scope.project_id, "investigate",
                                        "repository_fixture_investigation",
                                        {"model_execution": "local_development"}, fencing_token=5)
        plan = {"domain": "exploratory_research", "objective": "Review scoped documents."}
        bound = (None, None, self.plan, False, None, plan, None, None, True)
        self.cursor.fetchone.side_effect = [("active",), None, bound, (self.digest,), ("active",), (True,)]
        with (patch("research.orchestration.checkpoints.postgres_checkpointer", return_value=nullcontext(Mock())),
              patch("research.orchestration.objective_research.checkpointed_objective_study",
                    side_effect=ProjectEvidenceUnavailable("private diagnostic that must not be published")) as study):
            self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "investigation",
                                            objective_runtime=Mock(), checkpoint_dsn="unused"))
        self.assertEqual(study.call_args.kwargs["plan_sha256"], self.digest)
        finish = next(call.args[1] for call in self.cursor.execute.call_args_list if "ar.finish_job" in call.args[0])
        self.assertEqual(finish, (self.scope.workspace_id, self.scope.project_id, job_id, "worker", 5,
                                  "failed", "objective_project_evidence_unavailable"))
        self.assertFalse(any("investigation_evidence =" in call.args[0] for call in self.cursor.execute.call_args_list))
        queue._enqueue.assert_not_called()

    @patch("research.persistence.research_runs.research_memory", return_value=[])
    @patch("research.persistence.research_runs.PostgresJobs")
    def test_approved_job_with_missing_worker_runtime_fails_before_model_ledger(self, queue_type, _memory):
        queue = queue_type.return_value
        queue._transaction.side_effect = self.transaction
        job_id = uuid4()
        queue._claim.return_value = Job(job_id, self.scope.project_id, "investigate",
                                        "repository_fixture_investigation",
                                        {"model_execution": "local_development"}, fencing_token=5)
        plan = {"domain": "exploratory_research", "objective": "Review scoped documents."}
        bound = (None, None, self.plan, False, None, plan, None, None, True)
        self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (True,)]
        with patch("research.persistence.objective_model_calls.ObjectiveModelCalls") as ledger:
            self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "investigation", objective_runtime=None))
        ledger.assert_not_called()
        queue.maintain_lease.assert_not_called()
        finish = next(call.args[1] for call in self.cursor.execute.call_args_list if "ar.finish_job" in call.args[0])
        self.assertEqual(finish, (self.scope.workspace_id, self.scope.project_id, job_id, "worker", 5,
                                  "failed", "objective_model_runtime_unavailable"))
        self.assertFalse(any("investigation_evidence =" in call.args[0] for call in self.cursor.execute.call_args_list))
        queue._enqueue.assert_not_called()

    def test_controls_reject_stale_commands_and_cancel_in_the_authorized_transaction(self):
        identity = (self.scope.workspace_id, self.scope.project_id, self.plan)
        pause = ResearchRunCommand(action="pause", control_revision=0)
        paused = self.rendered("paused", 1, "running")
        self.cursor.fetchone.side_effect = [self.rendered(), paused]
        self.assertEqual(self.store.command(self.scope, self.who, self.plan, pause).control_state, "paused")
        self.cursor.reset_mock()
        self.cursor.fetchone.side_effect = [paused, paused]
        self.assertEqual(self.store.command(self.scope, self.who, self.plan, pause).control_revision, 1)
        with self.assertRaises(Problem) as stale:
            self.store.command(self.scope, self.who, self.plan, ResearchRunCommand(action="cancel", control_revision=0))
        self.assertEqual(stale.exception.code, "RESEARCH_RUN_CHANGED")
        self.assertTrue(all("UPDATE" not in call.args[0] for call in self.cursor.execute.call_args_list))
        self.cursor.fetchone.side_effect = [paused, self.rendered("cancelled", 2, "cancelled", "cancelled")]
        cancel = ResearchRunCommand(action="cancel", control_revision=1)
        cancelled = self.store.command(self.scope, self.who, self.plan, cancel)
        self.assertEqual((cancelled.investigation.status, cancelled.experiment.status), ("cancelled", "cancelled"))
        self.cursor.execute.assert_any_call("SELECT ar.cancel_repository_fixture_jobs(%s, %s, %s)", identity)

    def test_cancel_can_fence_the_specialist_after_initial_checks_finish(self):
        identity = (self.scope.workspace_id, self.scope.project_id, self.plan)
        specialist_id = uuid4()
        earlier = self.rendered(investigation="succeeded", experiment="succeeded", static=True)
        cancelled = self.rendered("cancelled", 1, "succeeded", "succeeded", static=True)
        self.cursor.fetchone.side_effect = [(*earlier[:28], "running", 1, None, None, specialist_id, None, None, *earlier[35:]),
                                           (*cancelled[:28], "cancelled", 1, None, None, specialist_id, None, None, *cancelled[35:])]
        result = self.store.command(self.scope, self.who, self.plan, ResearchRunCommand(action="cancel", control_revision=0))
        self.assertEqual(result.specialist_followup.status, "cancelled")
        self.cursor.execute.assert_any_call("SELECT ar.cancel_repository_specialists(%s, %s, %s)", identity)

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_paused_run_reconciles_expiry_without_claiming_work(self, queue_type):
        queue = queue_type.return_value
        queue._transaction.side_effect = self.transaction
        self.cursor.fetchone.side_effect = [("active",), (1,)]
        self.assertFalse(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        queue._claim.assert_not_called()
        self.assertTrue(any("requeue_repository_fixture_jobs" in call.args[0]
                            for call in self.cursor.execute.call_args_list))

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_criteria_review_uses_pinned_interpretation_without_legacy_fields(self, queue_type):
        queue = queue_type.return_value
        queue._transaction.side_effect = self.transaction
        job = Job(uuid4(), self.scope.project_id, "criteria", "repository_fixture_experiment", {}, fencing_token=4)
        queue._claim.return_value = job
        plan = {"domain": "exploratory_research", "objective_understanding": {"interpretation": {
            "intent": "Compare memory designs", "problem": "Persistent memory has several designs",
            "expected_outcomes": ["Compare design tradeoffs"], "deliverables": ["A comparison"],
            "explicit_constraint_quotes": [], "inferred_constraints": [], "assumptions": [],
            "success_criteria": ["Compare retention and retrieval behavior"], "unspecified_information": [],
            "clarifying_questions": [], "declared_constraints": [],
        }}}
        bound = (None, None, self.plan, False, None, plan, None, None, True)
        self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (True,), (None, 2, None)]

        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        finish = next(call for call in self.cursor.execute.call_args_list if "ar.finish_job" in call.args[0])
        self.assertEqual(finish.args[1][-2:], ("succeeded", None))
        evidence = next(call for call in self.cursor.execute.call_args_list if "SET experiment_evidence" in call.args[0])
        receipt = json.loads(evidence.args[1][0])
        self.assertEqual(receipt["criteria"], ["Compare retention and retrieval behavior"])
        self.assertEqual(receipt["missing_required_resources"], [])
        self.assertEqual(receipt["unresolved"], [])
        queue._enqueue.assert_not_called()

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_stage_exhaustion_keeps_committed_evidence_without_enqueuing_followup(self, queue_type):
        fixture_id = "controlled_dedup_v1"
        fixture = FIXTURES[fixture_id]
        queue = queue_type.return_value
        queue._transaction.side_effect = self.transaction
        queue._claim.return_value = Job(uuid4(), self.scope.project_id, "experiment", "repository_fixture_experiment",
                                        {}, fencing_token=4)
        bound = (fixture.fingerprint(), fixture_id, self.plan, True, None, None, None, None, False)
        self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (True,), (2, 2, False)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        queue._enqueue.assert_not_called()
        self.assertTrue(any("SET experiment_evidence" in call.args[0] for call in self.cursor.execute.call_args_list))
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         ("stage_limit", self.scope.workspace_id, self.scope.project_id, self.plan))

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_approval_uses_limits_from_the_pinned_plan(self, queue_type):
        enqueue = queue_type.return_value._enqueue
        enqueue.side_effect = [Mock(id=uuid4()), Mock(id=uuid4())]
        self.cursor.fetchone.side_effect = [
            (self.digest, None, self.fixture, None, 1, {"max_stages": 3, "max_elapsed_seconds": 300}, "repository", False, None),
            None, None, None, self.rendered(),
        ]
        self.store.approve(self.scope, self.who, self.plan, self.approval)
        inserted = next(call for call in self.cursor.execute.call_args_list if "INSERT INTO ar.research_runs" in call.args[0])
        self.assertEqual(inserted.args[1][-3:], (3, 300, False))

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_evidence_is_published_only_after_a_current_fence(self, queue_type):
        queue = queue_type.return_value
        queue._transaction.side_effect = self.transaction
        job = Job(uuid4(), self.scope.project_id, "op", "repository_fixture_investigation",
                  {"path": "ignore/this.py"}, fencing_token=4)
        queue._claim.return_value = job
        for current in (False, True):
            self.cursor.reset_mock()
            self.cursor.fetchone.side_effect = [("active",), None, (self.fixture, None, self.plan, False, None, None, None, None, False),
                                               ("active",), (current,), (None, 2, None)]
            self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "investigation"))
            sql = [call.args[0] for call in self.cursor.execute.call_args_list]
            self.assertEqual(any("SET investigation_evidence" in item for item in sql), current)
            finish = next(call for call in self.cursor.execute.call_args_list if "ar.finish_job(" in call.args[0])
            self.assertEqual(finish.args[1][2:6], (job.id, "worker", 4, "succeeded"))

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_worker_rejects_an_unbound_or_stale_fixture_before_running(self, queue_type):
        queue = queue_type.return_value
        queue._transaction.side_effect = self.transaction
        job = Job(uuid4(), self.scope.project_id, "op", "repository_fixture_experiment", {}, fencing_token=4)
        queue._claim.return_value = job
        self.cursor.fetchone.side_effect = [("active",), None, ("a" * 64, None, self.plan, True, None, None, None, None, False), ("active",), (True,)]
        operation = Mock()
        with patch.dict(FIXTURES, {DEFAULT_FIXTURE: replace(FIXTURES[DEFAULT_FIXTURE], experiment=operation)}):
            self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
            operation.assert_not_called()
        finish = next(call for call in self.cursor.execute.call_args_list if "ar.finish_job(" in call.args[0])
        self.assertEqual(finish.args[1][2:], (job.id, "worker", 4, "failed", "fixture_scope_or_version_changed"))

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_archived_project_drains_paused_jobs_without_running_source(self, queue_type):
        queue = queue_type.return_value
        queue._transaction.side_effect = self.transaction
        job = Job(uuid4(), self.scope.project_id, "op", "repository_fixture_experiment", {}, fencing_token=4)
        queue._claim.return_value = job
        self.cursor.fetchone.side_effect = [("archived",), (1,), None, ("archived",), (True,)]
        operation = Mock()
        with patch.dict(FIXTURES, {DEFAULT_FIXTURE: replace(FIXTURES[DEFAULT_FIXTURE], experiment=operation)}):
            self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
            operation.assert_not_called()
        finish = next(call for call in self.cursor.execute.call_args_list if "ar.finish_job(" in call.args[0])
        self.assertEqual(finish.args[1][2:], (job.id, "worker", 4, "failed", "project_unavailable"))

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_feature_flags_run_uses_pinned_fixture_across_admission_and_worker_receipt(self, queue_type):
        fixture_id = "feature_flags_v1"
        digest = FIXTURES[fixture_id].fingerprint()
        queue = queue_type.return_value
        queue._enqueue.side_effect = [Mock(id=uuid4()) for _ in range(4)]
        self.cursor.fetchone.side_effect = [(self.digest, None, digest, fixture_id, 1, None, "repository", False, None), None, None, None,
                                           self.rendered(fixture=fixture_id)]
        admitted = self.store.approve(self.scope, self.who, self.plan, self.approval)
        self.assertEqual(admitted.fixture, fixture_id)
        self.assertTrue(admitted.confirmation_required)
        self.assertIsNone(admitted.confirmation)
        queue._transaction.side_effect = self.transaction
        job = Job(uuid4(), self.scope.project_id, "op", "repository_fixture_experiment", {}, fencing_token=4)
        queue._claim.return_value = job
        self.cursor.fetchone.side_effect = [("active",), None, (digest, fixture_id, self.plan, True, None, None, None, None, False), ("active",), (False,)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        self.assertEqual(queue._enqueue.call_count, 2)
        self.assertFalse(any("SET experiment_evidence" in call.args[0] for call in self.cursor.execute.call_args_list))
        self.cursor.fetchone.side_effect = [("active",), None, (digest, fixture_id, self.plan, True, None, None, None, None, False), ("active",), (True,), (None, 2, None)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        publish = next(call for call in self.cursor.execute.call_args_list if "SET experiment_evidence" in call.args[0])
        receipt = json.loads(publish.args[1][0])
        self.assertEqual(receipt["status"], "awaiting_followup")
        self.assertEqual(receipt["followup_candidate"], "exact_rule_cache")
        self.assertNotIn("selected_candidate", receipt)
        self.assertNotIn("confirmation", receipt)
        self.assertEqual(receipt["candidate_history"][0]["status"], "rejected_changed_output")
        self.assertNotIn("patch", receipt)
        payload = {"initial_experiment_sha256": fingerprint(receipt)}
        self.assertEqual(queue._enqueue.call_args.args,
                         (self.cursor, f"research:{self.plan}:adaptive", "repository_fixture_experiment", payload))
        queue._claim.return_value = Job(uuid4(), self.scope.project_id, "adaptive", "repository_fixture_experiment",
                                        payload, fencing_token=5)
        bound = (digest, fixture_id, self.plan, True, None, None, None, receipt, False)
        self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (False,)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        self.assertEqual(queue._enqueue.call_count, 3)
        self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (True,), (None, 3, None)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        publish = next(call for call in self.cursor.execute.call_args_list if "SET adaptive_evidence" in call.args[0])
        adaptive = json.loads(publish.args[1][0])
        self.assertEqual(adaptive["selected_candidate"], "exact_rule_cache")
        self.assertEqual([item["status"] for item in adaptive["candidate_history"]], ["rejected_changed_output", "eligible"])
        request = queue._enqueue.call_args
        self.assertEqual(request.args, (self.cursor, f"research:{self.plan}:confirmation", "repository_fixture_confirmation", {}))

    @patch("research.persistence.research_runs.PostgresJobs")
    def test_snapshot_review_dispatches_bound_specialists_without_confirmation(self, queue_type):
        snapshot = uuid4()
        manifest = {"manifest_sha256": "a" * 64, "version": 1, "files": [
            {"path": "exports.py", "sha256": "b" * 64,
             "python": {"imports": [[0, "billing", []]], "symbols": [["export", 3]], "unmodeled": True}},
            {"path": "helper.py", "sha256": "e" * 64,
             "python": {"imports": [[0, "exports", []]], "symbols": [], "unmodeled": False}},
            {"path": "tests/test_export.py", "sha256": "f" * 64,
             "python": {"imports": [[0, "helper", []]], "symbols": [], "unmodeled": False}},
            {"path": "pyproject.toml", "sha256": "c" * 64}, {"path": "unrelated/pyproject.toml", "sha256": "d" * 64},
        ]}
        digest = fingerprint(manifest)
        policy = repository_review_fingerprint()
        queue = queue_type.return_value
        queue._enqueue.side_effect = [Mock(id=uuid4()), Mock(id=uuid4()), Mock(id=uuid4())]
        self.cursor.fetchone.side_effect = [(self.digest, snapshot, None, None, 1, None, "repository", False, None), None, None, (manifest,), None,
                                           self.rendered(static=True)]
        self.assertEqual(self.store.approve(self.scope, self.who, self.plan, self.approval).mode, "static_review")
        payload = {"review_policy_sha256": policy}
        self.assertTrue(all(call.args[3] == payload for call in queue._enqueue.call_args_list))
        plan = {"id": str(self.plan), "objective": "Improve export", "scope": [{"path": "exports.py", "line": 3}]}
        queue._transaction.side_effect = self.transaction
        queue._claim.return_value = Job(uuid4(), self.scope.project_id, "op", "repository_fixture_experiment", payload,
                                        fencing_token=4)
        bound = (None, None, self.plan, False, digest, plan, manifest, None, False)
        self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (False,)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        self.assertEqual(queue._enqueue.call_count, 2)
        self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (True,), (None, 2, None)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        publish = next(call for call in self.cursor.execute.call_args_list if "SET experiment_evidence" in call.args[0])
        receipt = json.loads(publish.args[1][0])
        self.assertEqual(receipt["gaps"]["imports"], [{"path": "exports.py", "unresolved": ["billing"], "outside_scope": []}])
        self.assertEqual(receipt["gaps"]["dependency_manifests"], ["pyproject.toml"])
        self.assertEqual({item["role"] for item in receipt["specialists"]},
                         {"Dependency reviewer", "Test coverage reviewer", "Caller impact reviewer"})
        self.assertNotIn("patch", receipt)
        self.assertEqual(queue._enqueue.call_count, 3)
        followup = {"review_policy_sha256": policy, "dependency_review_sha256": fingerprint(receipt)}
        self.assertEqual(queue._enqueue.call_args.args,
                         (self.cursor, f"research:{self.plan}:specialist", "repository_fixture_investigation", followup))

        queue._claim.return_value = Job(uuid4(), self.scope.project_id, "specialist", "repository_fixture_investigation",
                                        followup, fencing_token=4)
        self.cursor.fetchone.side_effect = [("active",), None, (*bound[:7], receipt, False), ("active",), (True,), (None, 3, None)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "investigation"))
        publish = next(call for call in self.cursor.execute.call_args_list if "SET specialist_evidence" in call.args[0])
        specialist_receipt = json.loads(publish.args[1][0])
        results = specialist_receipt["specialists"]
        coverage = next(item for item in results if item["role"] == "Test coverage reviewer")
        invited = next(item for item in receipt["specialists"] if item["role"] == "Test coverage reviewer")
        self.assertEqual(coverage["task_id"], invited["task_id"])
        self.assertEqual(coverage["checks"]["import_traces"], [{"path": "tests/test_export.py",
                         "imports_via": ["helper.py", "exports.py"], "test": True}])
        self.assertEqual({item["path"] for item in coverage["references"]}, {"tests/test_export.py", "helper.py", "exports.py"})
        self.assertEqual(queue._enqueue.call_count, 3)
        original_scope = [SourcePath(path="exports.py", reason="Objective match")]
        self.assertEqual({item.path for item in adopt_test_scope(original_scope, manifest, specialist_receipt)},
                         {"exports.py", "helper.py", "tests/test_export.py"})
        coverage["references"][0]["sha256"] = "wrong"
        with self.assertRaisesRegex(ValueError, "source reference did not match"):
            adopt_test_scope(original_scope, manifest, specialist_receipt)

        self.cursor.reset_mock()
        self.cursor.fetchone.side_effect = [("active",), None, (*bound[:7], receipt | {"scope_count": 99}, False), ("active",), (True,)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "investigation"))
        self.assertFalse(any("SET specialist_evidence" in call.args[0] for call in self.cursor.execute.call_args_list))

        queue._claim.return_value = Job(uuid4(), self.scope.project_id, "op", "repository_fixture_investigation", payload,
                                        fencing_token=4)
        self.cursor.fetchone.side_effect = [("active",), None, bound, ("active",), (True,), (None, 3, None)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "investigation"))
        publish = next(call for call in self.cursor.execute.call_args_list if "SET investigation_evidence" in call.args[0])
        self.assertEqual(json.loads(publish.args[1][0])["proposed_inputs"], [{"path": "exports.py", "sha256": "b" * 64}])

        self.cursor.reset_mock()
        queue._claim.return_value = Job(uuid4(), self.scope.project_id, "op", "repository_fixture_experiment", payload,
                                        fencing_token=4)
        self.cursor.fetchone.side_effect = [("active",), None, (*bound[:4], "a" * 64, *bound[5:]), ("active",), (True,)]
        self.assertTrue(run_fixture_job(Mock(), self.scope, "worker", "experiment"))
        self.assertFalse(any("SET experiment_evidence" in call.args[0] for call in self.cursor.execute.call_args_list))
        finish = next(call for call in self.cursor.execute.call_args_list if "ar.finish_job(" in call.args[0])
        self.assertEqual(finish.args[1][-2:], ("failed", "repository_review_failed"))

    @patch("research.evaluation.repository_confirmation.evaluator_cursor")
    def test_evaluator_uses_only_the_bound_candidate_and_current_fence(self, evaluator_cursor):
        evaluator_cursor.side_effect = lambda connection, scope: self.transaction()
        fixture = FIXTURES["feature_flags_v1"]
        job_id = uuid4()
        connection = Mock()
        identity = (self.scope.workspace_id, self.scope.project_id)
        claim = (job_id, 7, fixture.fingerprint(), "feature_flags_v1", "exact_rule_cache", True)
        self.cursor.fetchone.return_value = claim
        self.assertTrue(work_repository_confirmation(connection, scope=self.scope, worker_id="evaluator"))
        calls = self.cursor.execute.call_args_list
        self.assertIn("expire_research_work", calls[0].args[0])
        self.assertEqual(calls[1].args[1], (*identity, "evaluator"))
        self.assertIn("expire_research_work", calls[2].args[0])
        finish = calls[3].args[1]
        self.assertEqual(finish[:-1], (*identity, job_id, "evaluator", 7, None))
        self.assertEqual(json.loads(finish[-1])["confirmation"],
                         {"accepted": True, "baseline_calls": 6, "selected_calls": 4})

        self.cursor.fetchone.return_value = (*claim[:4], "casefold_cache", True)
        self.assertTrue(work_repository_confirmation(connection, scope=self.scope, worker_id="evaluator"))
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         (*identity, job_id, "evaluator", 7, "fixture_operation_failed", None))

        self.cursor.reset_mock()
        self.cursor.fetchone.side_effect = [(*claim[:4], None, True), ("exact_rule_cache",)]
        self.assertTrue(work_repository_confirmation(connection, scope=self.scope, worker_id="evaluator"))
        calls = self.cursor.execute.call_args_list
        self.assertIn("adaptive_repository_candidate", calls[2].args[0])
        self.assertEqual(calls[2].args[1], (*identity, job_id, "evaluator", 7))
        self.assertTrue(json.loads(calls[-1].args[1][-1])["confirmation"]["accepted"])
