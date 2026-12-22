"""Offline probes for the object-v2 successor boundary; no provider or PostgreSQL calls."""
import json
from contextlib import nullcontext
from dataclasses import asdict, replace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.evaluation.research_metrics import ResearchMetricResult
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope
from research.persistence.object_model_feedback import _child_admissible, _prepare, _summarize_diagnostics, bind_reviewed_successor


class ObjectModelFeedbackTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan = uuid4()
        self.manifest = ExperimentalWorkspace.model_validate({
            "entrypoint": "main.py",
            "files": [{"path": "main.py", "kind": "source", "content": "print(1)"},
                      {"path": "protected.csv", "kind": "development_data", "content": "not-part-of-the-request"}],
            "metric": "MAE", "baseline": "frozen", "acceptance_criterion": "smaller",
            "representative_inputs": "scoped numeric events",
        }).manifest()
        self.result = ResearchMetricResult("mae", None, "minimize", 12, 1., 2., 1., -1., "a" * 64, "b" * 64)
        self.context = {
            "plan_id": str(self.plan), "comparison_id": str(uuid4()), "evaluation_job_id": str(uuid4()),
            "parent": self.manifest, "prior_version": self.manifest["version_sha256"], "editable_paths": ["main.py"],
            "minimum_improvement": 0.1, "result": asdict(self.result),
            "baseline_receipt_sha256": self.result.baseline_receipt_sha256,
            "candidate_receipt_sha256": self.result.candidate_receipt_sha256,
        }

    def test_failed_job_correlation_is_stable_and_does_not_expose_job_id(self):
        from hashlib import sha256
        from research.persistence.object_model_feedback import _diagnostic_correlation

        job_id = uuid4()
        expected = sha256(b"recursion:object-model-feedback-job:v1\x00" + job_id.bytes).hexdigest()[:24]
        self.assertEqual(_diagnostic_correlation(job_id, 7), (expected, 7))
        self.assertEqual(_diagnostic_correlation(job_id, 9), (expected, 9))
        self.assertNotIn(job_id.hex, expected)
        self.assertNotEqual(_diagnostic_correlation(uuid4(), 7)[0], expected)
        for invalid in (0, -1, True, "private identifier", 2**63):
            self.assertEqual(_diagnostic_correlation(job_id, invalid), (expected, "-"))
        self.assertEqual(_diagnostic_correlation(str(job_id), 7), ("-", 7))

    def test_lock_query_cancelled_logs_safe_stage_and_does_not_allocate_provider_call(self):
        from psycopg.errors import QueryCanceled
        from research.persistence.object_model_feedback import work_object_model_feedback

        cursor, queue, runtime, checkpoint = Mock(), Mock(), Mock(), Mock()
        queue._transaction.return_value = nullcontext(cursor)
        cursor.fetchone.return_value = (True,)
        cursor.execute.side_effect = [None, None, QueryCanceled("sensitive SQL and parameters")]
        job = Mock(id=uuid4(), fencing_token=7, payload={"plan_id": str(self.plan)})
        queue._claim.return_value = job
        module = "research.persistence.object_model_feedback"
        with (patch(module + ".PostgresJobs", return_value=queue),
              patch(module + "._context", return_value=None),
              patch(module + ".ObjectiveModelCalls") as calls, self.assertLogs(module, level="WARNING") as logs):
            with self.assertRaises(QueryCanceled):
                work_object_model_feedback(Mock(), self.scope, "test-owner", checkpoint,
                                           objective_runtime=runtime)
        self.assertIn("stage=lock_revision exception=QueryCanceled sqlstate=57014", logs.output[0])
        self.assertNotIn("sensitive SQL", logs.output[0])
        from research.persistence.object_model_feedback import _diagnostic_correlation
        job_ref, fence = _diagnostic_correlation(job.id, job.fencing_token)
        self.assertIn(f"job_ref={job_ref} fence={fence}", logs.output[0])
        self.assertNotIn(str(job.id), logs.output[0])
        self.assertNotIn(job.id.hex, logs.output[0])
        calls.assert_not_called()
        checkpoint.assert_not_called()
        queue.finish.assert_called_once_with(job.id, "test-owner", 7, "failed",
                                             error_code="object_revision_incomplete")

    def test_lost_authorization_cancels_claim_before_checkpoint_or_dispatch(self):
        from research.persistence.object_model_feedback import work_object_model_feedback

        runtime, checkpoint, queue, cursor = Mock(), Mock(), Mock(), Mock()
        queue._transaction.side_effect = lambda: nullcontext(cursor)
        job = Mock(id=uuid4(), fencing_token=7, payload={"plan_id": str(self.plan)})
        queue._claim.return_value = job
        cursor.fetchone.side_effect = [(True,), (None,), (None,)]
        module = "research.persistence.object_model_feedback"
        with (patch(module + ".PostgresJobs", return_value=queue), patch(module + ".ObjectiveModelCalls") as calls):
            self.assertTrue(work_object_model_feedback(Mock(), self.scope, "test-owner", checkpoint, objective_runtime=runtime))
        queue.finish.assert_called_once_with(job.id, "test-owner", 7, "cancelled",
                                             error_code="object_revision_binding_unavailable")
        calls.assert_not_called()
        checkpoint.assert_not_called()

    def test_late_same_version_diagnostic_cancels_claim_before_checkpoint_or_dispatch(self):
        # A diagnostic can arrive after the revision request was pinned.
        # The current worker cannot represent that wait without changing its digest.
        from research.persistence.object_model_feedback import work_object_model_feedback

        runtime, checkpoint, queue, cursor = Mock(plan_route_id="existing-route"), Mock(), Mock(), Mock()
        runtime.gateway.operation_digest.return_value = "c" * 64
        _, comparison, evaluation, operation, digest, _ = _prepare(self.scope, self.context, runtime)
        runtime.gateway.operation_digest.reset_mock()
        job = Mock(id=uuid4(), fencing_token=7, payload={"plan_id": str(self.plan)}, operation_key=operation)
        queue._transaction.side_effect = lambda: nullcontext(cursor)
        queue._claim.return_value = job
        cursor.fetchone.side_effect = [(True,), (self.context,), ({"request_sha256": digest},), (self.context,)]

        queue.finish.return_value = True
        pending = {"version_sha256": self.context["prior_version"], "operation": "python_syntax", "status": "queued"}
        module = "research.persistence.object_model_feedback"
        with (patch(module + ".PostgresJobs", return_value=queue),
              patch(module + ".WorkspaceGuestChecks.read", side_effect=[[], [pending]]) as checks,
              self.assertLogs(module, "WARNING") as logs,
              patch(module + ".ObjectiveModelCalls") as calls):
            self.assertTrue(work_object_model_feedback(Mock(), self.scope, "test-owner", checkpoint, objective_runtime=runtime))

        queued = [call.args for call in cursor.execute.call_args_list if "queue_object_model_revision(" in call.args[0]]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0][1], (self.scope.workspace_id, self.scope.project_id, self.plan,
                                        comparison, evaluation, operation, digest))
        self.assertEqual(checks.call_count, 2)
        runtime.gateway.operation_digest.assert_called_once()
        queue.finish.assert_called_once_with(job.id, "test-owner", 7, "cancelled",
                                             error_code="object_revision_late_diagnostics")
        self.assertRegex(logs.records[0].getMessage(),
                         r"^Object model feedback cancelled before dispatch: reason=object_revision_late_diagnostics job_ref=[a-f0-9]{24} fence=7$")
        self.assertEqual(len(logs.records), 1)
        calls.assert_not_called()
        checkpoint.assert_not_called()
        queue.maintain_lease.assert_not_called()

    def test_settled_late_diagnostic_changes_pin_and_cancels_before_dispatch(self):
        from hashlib import sha256

        from research.persistence.object_model_feedback import work_object_model_feedback

        runtime, checkpoint, queue, cursor = Mock(plan_route_id="existing-route"), Mock(), Mock(), Mock()
        runtime.gateway.operation_digest.side_effect = lambda route, request: sha256(
            request.structured_input.encode("utf-8")
        ).hexdigest()
        _, _, _, operation, original_digest, _ = _prepare(self.scope, self.context, runtime)
        runtime.gateway.operation_digest.reset_mock()
        job = Mock(id=uuid4(), fencing_token=7, payload={"plan_id": str(self.plan)}, operation_key=operation)
        queue._transaction.side_effect = lambda: nullcontext(cursor)
        queue._claim.return_value = job
        cursor.fetchone.side_effect = [(True,), (self.context,), ({"request_sha256": original_digest},), (self.context,)]
        queue.finish.return_value = False
        settled = {"version_sha256": self.context["prior_version"], "operation": "python_syntax",
                   "status": "succeeded", "receipt": {"status": "passed"}}
        module = "research.persistence.object_model_feedback"
        with (patch(module + ".PostgresJobs", return_value=queue),
              patch(module + ".WorkspaceGuestChecks.read", side_effect=[[], [settled]]),
              self.assertNoLogs(module, "WARNING"),
              patch(module + ".ObjectiveModelCalls") as calls):
            self.assertTrue(work_object_model_feedback(Mock(), self.scope, "test-owner", checkpoint,
                                                       objective_runtime=runtime))
        before, after = runtime.gateway.operation_digest.call_args_list
        self.assertNotEqual(before.args[1].structured_input, after.args[1].structured_input)
        queue.finish.assert_called_once_with(job.id, "test-owner", 7, "cancelled",
                                             error_code="object_revision_request_changed")
        calls.assert_not_called()
        checkpoint.assert_not_called()
        queue.maintain_lease.assert_not_called()

    def test_real_worker_graph_and_local_admission_ledger_reach_synthetic_transport(self):
        self._exercise_real_graph()

    def test_pre_allocation_faults_keep_fence_and_report_exact_safe_stage(self):
        for stage in ("revision_lease_renew", "revision_lease_lock", "revision_provider_preflight",
                      "revision_durable_admission"):
            with self.subTest(stage=stage):
                self._exercise_real_graph(failure_stage=stage)

    def test_revoked_node_lease_and_exhausted_budget_do_not_allocate_model_call(self):
        for boundary in ("cancelled_lease", "exhausted_budget"):
            with self.subTest(boundary=boundary):
                self._exercise_real_graph(safe_stop=boundary)

    def test_higher_fence_recovery_checks_the_durable_ledger_before_gateway(self):
        for replay in ("settled", "unknown", "mismatched_digest", "stale_fence"):
            with self.subTest(replay=replay):
                self._exercise_real_graph(replay=replay)

    def _exercise_real_graph(self, *, failure_stage=None, safe_stop=None, replay=None):
        from psycopg.errors import QueryCanceled
        from research.intelligence.gateway_errors import OperationMismatchError
        from research.intelligence.model_runtime import build_local_objective_runtime
        from research.kernel import fingerprint
        from research.orchestration.checkpoints import new_checkpointer
        from research.orchestration.object_research_revision import OBJECT_REVISION_JOB_TYPE
        from research.persistence.object_model_feedback import work_object_model_feedback

        response = {"action": "revise", "edits": [{
            "path": "main.py", "parent_file_sha256": self.manifest["files"][0]["sha256"],
            "content": "print(2)",
        }]}
        transport = Mock(return_value={"model": "exact-model", "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            "choices": [{"message": {"content": json.dumps(response)}}]})
        runtime = build_local_objective_runtime({"OPENAI_API_KEY": "synthetic-key", **{
            f"RECURSION_{role}_MODEL": "openai/exact-model" for role in ("PLANNER", "RESEARCH", "REASONING")
        }}, completion_fn=transport)
        context = self.context | {
            "baseline_version": "d" * 64, "environment_sha256": "e" * 64,
            "approval_sha256": "f" * 64, "baseline_workspace_sha256": "1" * 64,
        }
        _, comparison, evaluation, operation, digest, _ = _prepare(self.scope, context, runtime)
        investigation_payload = {
            "model_execution": "local_development", "automatic_restricted_execution": True,
            "python_evaluation_draft": True,
            "model_budget": {"max_calls": 6, "max_tokens": 24000, "max_iterations": 1},
            "model_runtime_sha256": fingerprint(runtime.config.model_dump(mode="json")),
        }
        binding = {"request_sha256": digest, "comparison_id": str(comparison), "evaluation_job_id": str(evaluation),
                   "iteration": 1, "investigation_payload": investigation_payload}
        fence = 9 if replay else 7
        owner = "replacement-owner" if replay else "test-owner"
        job = Mock(id=uuid4(), fencing_token=fence, payload={"plan_id": str(self.plan)}, operation_key=operation,
                   job_type=OBJECT_REVISION_JOB_TYPE, attempt_count=2 if replay else 1, max_attempts=3)
        cursor, queue = Mock(rowcount=1), Mock()
        queue._transaction.side_effect = lambda: nullcontext(cursor)
        queue._claim.return_value = job
        renewals = 0

        def renew():
            nonlocal renewals
            renewals += 1
            if safe_stop == "cancelled_lease" and renewals == 2:
                return False
            if failure_stage == "revision_lease_renew":
                raise QueryCanceled("private heartbeat information")
            return True

        queue.maintain_lease.return_value = nullcontext(renew)
        checks = []
        ledger_lookups = []
        locks = 0

        def execute(sql, params=None):
            nonlocal locks
            checks.append(sql)
            if sql.startswith("SELECT ar.lock_object_model_revision"):
                locks += 1
                if locks == 2 and failure_stage == "revision_lease_lock":
                    raise QueryCanceled("private lock information")
                if replay:
                    self.assertEqual(params, (self.scope.workspace_id, self.scope.project_id,
                                              self.plan, job.id, owner, fence))
                cursor.fetchone.return_value = (None if replay == "stale_fence" and locks == 4 else binding,)
            elif "SELECT request_sha256, result" in sql:
                ledger_lookups.append(params)
                if failure_stage == "revision_provider_preflight":
                    raise QueryCanceled("private ledger replay information")
                cursor.fetchone.return_value = {
                    "settled": (digest, response), "unknown": (digest, None),
                    "mismatched_digest": ("0" * 64, response),
                }.get(replay)
            elif "SELECT count(*), coalesce(sum" in sql:
                if failure_stage == "revision_durable_admission":
                    raise QueryCanceled("private aggregate information")
                cursor.fetchone.return_value = (2, 24000 if safe_stop == "exhausted_budget" else 13643, 0)
            else:
                cursor.fetchone.return_value = (True,)

        cursor.execute.side_effect = execute
        module = "research.persistence.object_model_feedback"
        with (patch(module + ".PostgresJobs", return_value=queue),
              patch(module + "._context", return_value=context)):
            def run():
                return work_object_model_feedback(Mock(), self.scope, owner,
                    lambda: nullcontext(new_checkpointer()), objective_runtime=runtime, metered_enabled=False)

            if safe_stop == "cancelled_lease":
                with (self.assertLogs(module, level="WARNING") as logs,
                      self.assertRaisesRegex(RuntimeError, "lease is no longer active")):
                    run()
                self.assertIn("stage=revision_lease_renew", logs.output[0])
                transport.assert_not_called()
                self.assertFalse(any("INSERT INTO ar.objective_model_calls" in sql for sql in checks))
                queue.finish.assert_called_once_with(job.id, "test-owner", 7, "failed",
                                                     error_code="object_revision_incomplete")
                return
            if failure_stage is not None:
                with self.assertLogs(module, level="WARNING") as logs, self.assertRaises(QueryCanceled):
                    run()
                self.assertIn(f"stage={failure_stage} exception=QueryCanceled sqlstate=57014", logs.output[0])
                self.assertNotIn("private", logs.output[0])
                transport.assert_not_called()
                self.assertFalse(any("INSERT INTO ar.objective_model_calls" in sql for sql in checks))
                queue.finish.assert_called_once_with(job.id, "test-owner", 7, "failed",
                                                     error_code="object_revision_incomplete")
                return
            if replay == "mismatched_digest":
                with (self.assertLogs(module, level="WARNING"),
                      self.assertRaisesRegex(OperationMismatchError, "pinned objective model request changed")):
                    run()
            else:
                self.assertTrue(run())
        if replay:
            transport.assert_not_called()
            self.assertFalse(any("INSERT INTO ar.objective_model_calls" in sql for sql in checks))
            if replay == "stale_fence":
                self.assertEqual(ledger_lookups, [])
                queue.finish.assert_called_once_with(job.id, owner, fence, "cancelled")
                return
            self.assertEqual(ledger_lookups, [(self.scope.workspace_id, self.scope.project_id, self.plan, operation)])
            if replay == "unknown":
                queue.finish.assert_called_once_with(job.id, owner, fence, "failed",
                                                     error_code="object_revision_provider_uncertain")
                return
            if replay == "mismatched_digest":
                queue.finish.assert_called_once_with(job.id, owner, fence, "failed",
                                                     error_code="object_revision_incomplete")
                return
            settled_sql, settled_args = cursor.execute.call_args.args
            self.assertIn("finish_object_model_revision", settled_sql)
            self.assertEqual(settled_args[:6], (self.scope.workspace_id, self.scope.project_id,
                                                self.plan, job.id, owner, fence))
            self.assertEqual(settled_args[-3].obj["parent_sha256"], self.manifest["version_sha256"])
            self.assertIsNone(settled_args[-1])
            queue.finish.assert_not_called()
            return
        if safe_stop == "exhausted_budget":
            transport.assert_not_called()
            self.assertFalse(any("INSERT INTO ar.objective_model_calls" in sql for sql in checks))
            self.assertIn("finish_object_model_revision", cursor.execute.call_args.args[0])
            self.assertEqual(cursor.execute.call_args.args[1][-3:], (None, None, "model_budget_reached"))
            queue.finish.assert_not_called()
            return
        transport.assert_called_once()
        self.assertNotIn("not-part-of-the-request", str(transport.call_args))
        self.assertEqual(sum("INSERT INTO ar.objective_model_calls" in sql for sql in checks), 1)
        sql, args = cursor.execute.call_args.args
        self.assertIn("finish_object_model_revision", sql)
        self.assertEqual(args[:6], (self.scope.workspace_id, self.scope.project_id, self.plan, job.id, "test-owner", 7))
        self.assertEqual(args[-3].obj["parent_sha256"], self.manifest["version_sha256"])
        self.assertIsNone(args[-1])
        queue.finish.assert_not_called()

    def test_queue_request_is_pinned_to_exact_verified_aggregate_and_curated_source(self):
        runtime = Mock(plan_route_id="existing-route")
        runtime.gateway.operation_digest.return_value = "c" * 64
        prepared = _prepare(self.scope, self.context, runtime)
        self.assertEqual(prepared[0], self.plan)
        self.assertTrue(prepared[3].startswith("object-research-v2-revision:"))
        self.assertEqual(prepared[4], "c" * 64)
        route, request = runtime.gateway.operation_digest.call_args.args
        self.assertEqual(route, "existing-route")
        self.assertNotIn("not-part-of-the-request", request.structured_input)
        self.assertNotIn(self.result.baseline_receipt_sha256, request.structured_input)
        self.assertEqual(json.loads(request.structured_input)["aggregate"]["samples"], 12)
        bad_result = asdict(replace(self.result, candidate_receipt_sha256="e" * 64))
        with self.assertRaisesRegex(ValueError, "receipt pair"):
            _prepare(self.scope, self.context | {"result": bad_result}, runtime)
        runtime.gateway.operation_digest.assert_called_once()

    def test_sandbox_feedback_is_exact_version_stable_and_excludes_guest_data(self):
        version = self.context["prior_version"]
        check = {"version_sha256": version, "operation": "python_syntax"}
        self.assertIsNone(_summarize_diagnostics([check | {"status": "queued"}], version))
        result = _summarize_diagnostics([
            check | {"status": "succeeded", "receipt": {"status": "passed", "console": "do not forward"},
                     "error": "also private"},
            check | {"version_sha256": "e" * 64, "status": "running"},
        ], version)
        self.assertEqual(result, ({"operation": "python_syntax", "outcome": "passed"},))
        runtime = Mock(plan_route_id="existing-route")
        _prepare(self.scope, self.context | {"workspace_diagnostics": result}, runtime)
        body = runtime.gateway.operation_digest.call_args.args[1]
        self.assertEqual(json.loads(body.structured_input)["workspace_diagnostics"], list(result))
        self.assertNotIn("do not forward", body.structured_input)
        self.assertNotIn("also private", body.structured_input)
        from research.orchestration.object_research_revision import verify_object_revision_request
        verify_object_revision_request(body)
        with self.assertRaisesRegex(ValueError, "diagnostic"):
            _prepare(self.scope, self.context | {"workspace_diagnostics":
                     ({"operation": "python_syntax", "outcome": "passed", "log": "private"},)}, runtime)

    def test_child_validator_cannot_change_private_or_undeclared_inputs(self):
        original = ExperimentalWorkspace.verify_manifest(self.manifest, expected_version=self.manifest["version_sha256"])
        child = original.model_dump()
        child["files"][0]["content"] = "print(2)"
        candidate = ExperimentalWorkspace.model_validate(child).manifest(parent_sha256=self.manifest["version_sha256"])
        self.assertTrue(_child_admissible(self.manifest, candidate, ("main.py",)))
        child["files"][1]["content"] = "wrong"
        disallowed = ExperimentalWorkspace.model_validate(child).manifest(parent_sha256=self.manifest["version_sha256"])
        self.assertFalse(_child_admissible(self.manifest, disallowed, ("main.py",)))

    def test_evaluator_sends_only_immutable_candidate_to_separate_binder(self):
        evaluator = Mock(scope=self.scope)
        cursor = Mock()
        evaluator._transaction.return_value = nullcontext(cursor)
        cursor.fetchone.side_effect = [({"manifest": self.manifest},), (True,)]
        self.assertTrue(bind_reviewed_successor(
            evaluator, self.plan, profile_slug="reviewed-revision", revision=3, contract_sha256="d" * 64,
        ))
        sql, params = cursor.execute.call_args.args
        self.assertIn("ar.bind_object_successor", sql)
        self.assertEqual(params[:6], (self.scope.workspace_id, self.scope.project_id, self.plan,
                                     "reviewed-revision", 3, "d" * 64))
        self.assertEqual(json.loads(params[6]), self.manifest)
        evaluator._transaction.assert_called_once_with(evaluating=True)

