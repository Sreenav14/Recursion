"""Aggregate-only iteration history from exact admission and evaluation records."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from pydantic import ValidationError

from research.kernel.research_contracts import ResearchExperimentIteration
from research.persistence.experiment_history import read_experiment_history


SCORES = dict(cases=3, baseline_correct=2, candidate_correct=1,
              baseline_receipt_sha256="1"*64, candidate_receipt_sha256="2"*64,
              labels=[True, False, True])
NUMERIC = dict(metric="rmse", k=None, samples=64, direction="minimize",
               baseline_score=1.0, candidate_score=2.0, candidate_minus_baseline=1.0,
               baseline_receipt_sha256="3"*64, candidate_receipt_sha256="4"*64, qrels=["private"])


class Cursor:
    def __init__(self, phases, present=True):
        self.phases, self.present, self.statements = phases, present, []

    def execute(self, sql, params=()):
        self.statements.append((sql, params))

    def fetchone(self):
        return (False if any(marker in self.statements[-1][0] for marker in ("to_regprocedure", "has_column_privilege"))
                else self.present,)

    def fetchall(self):
        return self.phases


def phase(number, comparison_id, *, profile="integer-decision-v1", execution="succeeded", scoring="succeeded",
          expired=False, elapsed=8.0, code=None, action=None, reason=None, next_candidate=None, tokens=None):
    return number, comparison_id, str(number)*64, "a"*64, profile, execution, scoring, expired, elapsed, code, action, reason, next_candidate, tokens


class ExperimentHistoryTests(TestCase):
    def setUp(self):
        self.scope = SimpleNamespace(workspace_id=uuid4(), project_id=uuid4())
        self.plan = uuid4()

    def test_two_iterations_preserve_negative_score_revision_and_terminal_failure(self):
        first, second = uuid4(), uuid4()
        cursor = Cursor([
            phase(1, first, action="revision_proposed", reason="weak_development_result", next_candidate="2"*64),
            phase(2, second, execution="failed", scoring=None, code="resources_unavailable", tokens=300),
        ])
        with patch("research.persistence.experiment_history.RestrictedTransport.read_scores_for_comparison",
                   return_value=SCORES) as read:
            history = read_experiment_history(cursor, self.scope, self.plan)
        read.assert_called_once_with(cursor, self.scope, self.plan, first)
        self.assertEqual(cursor.statements[1][1], (self.scope.workspace_id, self.scope.project_id, self.plan))
        self.assertNotIn("receipt.pair", cursor.statements[1][0])
        one, two = history.iterations
        self.assertEqual(one.result.candidate_correct, 1)
        self.assertNotIn("labels", one.result.model_dump())
        self.assertEqual(one.revision_decision.candidate_version_sha256, two.candidate_version_sha256)
        self.assertEqual((two.status, two.result, two.resource_usage.model_tokens), ("failed", None, 300))
        self.assertIsNone(two.resource_usage.cpu_time_ns)
        self.assertEqual(history.stopping_reason, "resources_unavailable")

    def test_revision_failure_reason_requires_the_exact_fenced_receipts_and_terminal_job(self):
        from research.kernel import Scope
        from research.orchestration.object_research_revision import OBJECT_REVISION_JOB_TYPE, object_revision_operation
        from research.persistence.experiment_history import _specific_revision_failure_reason

        scope = Scope.parse(self.scope.workspace_id, self.scope.project_id)
        comparison, evaluation = uuid4(), uuid4()
        operation = object_revision_operation(scope, self.plan, comparison, evaluation, 1)
        for stored, public in (("object_revision_late_diagnostics", "revision_diagnostics_arrived_after_queue"),
                               ("object_revision_binding_unavailable", "revision_authorization_unavailable"),
                               ("object_revision_request_changed", "revision_request_changed"),
                               ("old_or_unknown", None), (None, None)):
            with self.subTest(stored=stored):
                cursor = Mock()
                cursor.fetchone.return_value = (True,)
                cursor.fetchall.side_effect = [[(evaluation,)], [(stored,)]]
                self.assertEqual(_specific_revision_failure_reason(cursor, scope, self.plan, comparison, NUMERIC), public)
                receipt_query, receipt_pins = cursor.execute.call_args_list[1].args
                self.assertIn("execution.fencing_token-1", receipt_query)
                self.assertIn("evaluation.status='succeeded'", receipt_query)
                self.assertEqual(receipt_pins, (scope.workspace_id, scope.project_id, self.plan, comparison,
                                                NUMERIC["baseline_receipt_sha256"], NUMERIC["candidate_receipt_sha256"]))
                terminal_query, job_scope = cursor.execute.call_args_list[2].args
                self.assertIn("fencing_token>1", terminal_query)
                self.assertIn("lease_owner IS NULL AND lease_until IS NULL", terminal_query)
                self.assertEqual(job_scope[:5], (scope.workspace_id, scope.project_id, operation,
                                                 OBJECT_REVISION_JOB_TYPE, str(self.plan)))
        for receipts in ([], [(evaluation,), (uuid4(),)]):
            cursor = Mock()
            cursor.fetchone.return_value = (True,)
            cursor.fetchall.return_value = receipts
            self.assertIsNone(_specific_revision_failure_reason(cursor, scope, self.plan, comparison, NUMERIC))
            self.assertEqual(cursor.execute.call_count, 2)

    def test_unprivileged_revision_detail_preserves_first_score(self):
        comparison = uuid4()
        cursor = Cursor([phase(1, comparison, profile="research-python-v2")])
        with (patch("research.persistence.experiment_history._object_round_history",
                    return_value={"comparison_id": str(comparison), "candidate_version_sha256": "1"*64,
                                  "result": NUMERIC}),
              patch("research.persistence.experiment_history.object_feedback_history",
                    return_value={"action": "revision_failed", "reason": "revision_request_not_completed"})):
            history = read_experiment_history(cursor, self.scope, self.plan)
        self.assertEqual(history.stopping_reason, "revision_request_not_completed")
        score = history.iterations[0].numeric_result
        self.assertEqual(score.candidate_score, 2)
        self.assertEqual(score.candidate_receipt_sha256, NUMERIC["candidate_receipt_sha256"])
        self.assertTrue(any("has_column_privilege" in sql for sql, _ in cursor.statements))
        self.assertFalse(any("SELECT receipt.evaluation_job_id" in sql for sql, _ in cursor.statements))

    def test_known_revision_failure_preserves_the_scored_round_and_legacy_fallback(self):
        comparison = uuid4()
        feedback = {"action": "revision_failed", "reason": "revision_request_not_completed"}
        with (patch("research.persistence.experiment_history._object_round_history",
                    return_value={"comparison_id": str(comparison), "candidate_version_sha256": "1"*64,
                                  "result": NUMERIC}),
              patch("research.persistence.experiment_history.object_feedback_history", return_value=feedback),
              patch("research.persistence.experiment_history._specific_revision_failure_reason",
                    side_effect=["revision_diagnostics_arrived_after_queue", None])):
            for expected in ("revision_diagnostics_arrived_after_queue", "revision_request_not_completed"):
                cursor = Cursor([phase(1, comparison, profile="research-python-v2")])
                result = read_experiment_history(cursor, self.scope, self.plan)
                self.assertEqual(result.stopping_reason, expected)
                self.assertEqual(result.iterations[0].revision_decision.reason, expected)
                self.assertEqual(result.iterations[0].numeric_result.candidate_score, 2)

    def test_exact_object_score_only(self):
        comparison = uuid4()
        cursor = Cursor([phase(1, comparison, profile="research-python-v2")])
        with patch("research.persistence.experiment_history.ObjectResearchExecutions.read",
                   return_value={"comparison_id": str(uuid4()), "candidate_version_sha256": "1"*64, "result": NUMERIC}) as read:
            row = read_experiment_history(cursor, self.scope, self.plan).iterations[0]
            self.assertEqual((row.status, row.numeric_result), ("reconciling", None))
            read.return_value["comparison_id"] = str(comparison)
            read.return_value["candidate_version_sha256"] = "2" * 64
            wrong_revision = read_experiment_history(cursor, self.scope, self.plan).iterations[0]
            self.assertEqual((wrong_revision.status, wrong_revision.numeric_result), ("reconciling", None))
            read.return_value["candidate_version_sha256"] = "1" * 64
            row = read_experiment_history(cursor, self.scope, self.plan).iterations[0]
            self.assertEqual((row.status, row.numeric_result.candidate_score), ("completed", 2.0))
            self.assertNotIn("qrels", row.numeric_result.model_dump())

    def test_second_object_round_requires_its_own_independent_score_and_binding(self):
        first, second = uuid4(), uuid4()
        cursor = Cursor([phase(1, first, profile="research-python-v2"),
                         phase(2, second, profile="research-python-v2")])
        parent = {"comparison_id": str(first), "candidate_version_sha256": "1"*64, "result": NUMERIC}
        child = {"comparison_id": str(second), "candidate_version_sha256": "2"*64,
                 "result": NUMERIC | {"candidate_score": 0.5, "candidate_minus_baseline": -0.5,
                                      "baseline_receipt_sha256": "5"*64, "candidate_receipt_sha256": "6"*64}}
        outcomes = {first: {"action": "revision_proposed", "reason": "weak_development_result",
                            "candidate_version_sha256": "2"*64},
                    second: {"action": "keep_candidate", "reason": "development_improvement_threshold_met"}}
        with (patch("research.persistence.experiment_history._object_round_history",
                    side_effect=[parent, parent, parent, child]) as read,
              patch("research.persistence.experiment_history.object_feedback_history",
                    side_effect=lambda _cursor, _scope, _plan, comparison: outcomes[comparison]) as feedback):
            stale, verified = (read_experiment_history(cursor, self.scope, self.plan) for _ in range(2))
        self.assertEqual(read.call_args_list,
                         [((cursor, self.scope, self.plan, item), {}) for item in (first, second, first, second)])
        self.assertEqual(feedback.call_args_list,
                         [((cursor, self.scope, self.plan, item), {}) for item in (first, first, second)])
        self.assertEqual(stale.iterations[0].numeric_result.candidate_score, 2.0)
        self.assertEqual(stale.iterations[1].status, "reconciling")
        self.assertIsNone(stale.iterations[1].numeric_result)
        self.assertIsNone(stale.stopping_reason)
        self.assertEqual(verified.iterations[0].revision_decision.candidate_version_sha256,
                         verified.iterations[1].candidate_version_sha256)
        self.assertEqual(verified.iterations[1].numeric_result.candidate_score, 0.5)
        self.assertEqual(verified.iterations[1].numeric_result.candidate_receipt_sha256, "6"*64)
        self.assertEqual(verified.stopping_reason, "development_improvement_threshold_met")

    def test_absent_schema_and_expired_scoring(self):
        cursor = Cursor([], present=False)
        self.assertIsNone(read_experiment_history(cursor, self.scope, self.plan))
        self.assertEqual(len(cursor.statements), 1)
        history = read_experiment_history(Cursor([phase(1, uuid4(), scoring="queued", expired=True)]),
                                          self.scope, self.plan)
        self.assertEqual(history.iterations[0].status, "blocked")
        self.assertIsNone(history.iterations[0].resource_usage)
        self.assertEqual(history.stopping_reason, "execution_deadline_expired")

    def test_object_projection_exposes_only_exact_candidate_telemetry(self):
        comparison = uuid4()
        cursor = Cursor([phase(1, comparison, profile="research-python-v2", scoring="running")])
        with patch("research.persistence.experiment_history._object_round_history", return_value={
            "comparison_id": str(comparison), "candidate_version_sha256": "1"*64,
            "result": NUMERIC, "resource_usage": {"cpu_time_ns": 200, "memory_bytes": 3_000,
                                                  "storage_bytes": False, "case_object": "private"},
        }) as read:
            row = read_experiment_history(cursor, self.scope, self.plan).iterations[0]
            self.assertIsNone(row.numeric_result)
            self.assertEqual(row.resource_usage.cpu_time_ns, 200)
            self.assertEqual(row.resource_usage.memory_bytes, 3_000)
            self.assertIsNone(row.resource_usage.storage_bytes)
            self.assertNotIn("case_object", row.resource_usage.model_dump())
            read.return_value["candidate_version_sha256"] = "2"*64
            row = read_experiment_history(cursor, self.scope, self.plan).iterations[0]
            self.assertIsNone(row.resource_usage)

    def test_scoring_state_matrix(self):
        comparison = uuid4()
        for profile in ("integer-decision-v1", "research-python-v2"):
            for execution in ("queued", "running", "reconciling", "failed", "cancelled", "succeeded"):
                for scoring in (None, "queued", "running", "reconciling", "failed", "cancelled", "succeeded"):
                    for expired in (False, True):
                        with self.subTest(profile=profile, execution=execution, scoring=scoring, expired=expired):
                            cursor = Cursor([phase(1, comparison, profile=profile, execution=execution,
                                                   scoring=scoring, expired=expired, action="retain_baseline",
                                                   reason="candidate_did_not_beat_baseline")])
                            with (
                                patch("research.persistence.experiment_history._object_round_history",
                                      return_value={"comparison_id": str(comparison),
                                                    "candidate_version_sha256": "1"*64, "result": NUMERIC}),
                                patch("research.persistence.experiment_history.object_feedback_history"),
                                patch("research.persistence.experiment_history.RestrictedTransport.read_scores_for_comparison",
                                      return_value=SCORES),
                            ):
                                row = read_experiment_history(cursor, self.scope, self.plan).iterations[0]
                            independently_scored = execution == scoring == "succeeded"
                            self.assertEqual(row.status == "completed", independently_scored)
                            self.assertEqual(row.revision_decision is not None, independently_scored)
                            self.assertEqual(row.result is not None, independently_scored and profile == "integer-decision-v1")
                            self.assertEqual(row.numeric_result is not None, independently_scored and profile == "research-python-v2")
                            if execution in {"failed", "cancelled"}:
                                self.assertEqual(row.status, execution)
                            if expired and execution == "succeeded" and scoring in (None, "queued", "running", "reconciling"):
                                self.assertEqual((row.status, row.stopping_reason), ("blocked", "execution_deadline_expired"))

    def test_unbound_numeric_score_never_completes_iteration(self):
        comparison = uuid4()
        cursor = Cursor([phase(1, comparison, profile="research-python-v2")])
        with patch("research.persistence.experiment_history._object_round_history",
                   return_value={"comparison_id": str(comparison), "result": NUMERIC}) as read:
            history = read_experiment_history(cursor, self.scope, self.plan)
            self.assertEqual(history.iterations[0].status, "reconciling")
            self.assertIsNone(history.iterations[0].numeric_result)
            # The pre-0089 aggregate uses this explicit field instead.
            read.return_value["workspace_version_sha256"] = "1"*64
            self.assertEqual(read_experiment_history(cursor, self.scope, self.plan).iterations[0].status, "completed")

    def test_iteration_schema_rejects_inconsistent_completion_and_feedback(self):
        defaults = {"iteration": 1, "candidate_version_sha256": "1"*64}
        counts = {key: value for key, value in SCORES.items() if key != "labels"}
        numeric = {key: value for key, value in NUMERIC.items() if key != "qrels"}
        for invalid in (
            {"status": "completed"},
            {"status": "completed", "result": counts, "numeric_result": numeric},
            {"status": "failed", "result": counts},
            {"status": "scoring", "numeric_result": numeric},
            {"status": "reconciling", "revision_decision": {"action": "stop"}},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                ResearchExperimentIteration.model_validate({**defaults, **invalid})



class ObjectRunProgressTests(TestCase):
    def test_exact_terminal_and_revision_pending_do_not_change_control_state(self):
        from research.persistence.research_runs import _object_progress_pending

        run = SimpleNamespace(control_state="running", stop_reason=None)

        def round_view(iteration, status="completed", *, scored=True, reason=None):
            return SimpleNamespace(iteration=iteration, status=status,
                                   numeric_result=NUMERIC if scored else None, stopping_reason=reason)

        first = round_view(1)
        cases = [
            ([first], None, True),
            ([round_view(1, reason="development_improvement_threshold_met")], None, False),
            ([first, round_view(2, "running", scored=False)], None, True),
            ([first, round_view(2, "scoring", scored=False)], None, True),
            ([first, round_view(2, "reconciling", scored=False)], None, True),
            ([round_view(1, "scoring", scored=False)], True, True),
            ([first, round_view(2)], None, False),
            ([first, round_view(2, "failed", scored=False, reason="runtime_failure")], None, False),
            ([round_view(1, scored=False)], None, None),
        ]
        for rounds, object_summary, expected in cases:
            with self.subTest(rounds=rounds):
                history = SimpleNamespace(iterations=rounds)
                self.assertIs(_object_progress_pending(run, history, object_summary), expected)
                self.assertEqual(run.control_state, "running")
        run.control_state = "paused"
        self.assertIs(_object_progress_pending(run, SimpleNamespace(iterations=[first]), None), False)
