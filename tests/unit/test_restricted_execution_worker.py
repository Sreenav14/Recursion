"""Tests of the evaluator boundary with reproducible restricted receipts."""

import json
from dataclasses import asdict, replace
from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock, call
from uuid import uuid4

from research.evaluation.decision_rules import DecisionCase
from research.evaluation.restricted_execution_worker import (
    RestrictedEvaluationAssignment, RestrictedEvaluationLease, RestrictedEvaluationPoller,
    evaluate_restricted_assignment, work_restricted_evaluation,
)
from research.experiments.restricted_candidate import RestrictedCandidateApproval, RestrictedCandidateReceipts
from research.experiments.restricted_decision import compile_guest_decision, decision_packet, decision_provenance
from research.experiments.sandbox import ExecutionReceipt, Output
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope, fingerprint


class RestrictedExecutionWorkerTest(TestCase):
    def setUp(self):
        features = ("stock",)
        rows = [{"stock": 2}, {"stock": 4}]
        pin = "a" * 64
        packet = decision_packet(features, rows)
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())

        def lane(source, output):
            manifest = ExperimentalWorkspace.model_validate({
                "entrypoint": "decision.py", "files": [{"path": "decision.py", "kind": "source", "content": source}],
                "metric": "Correct decisions", "baseline": "Threshold",
                "acceptance_criterion": "Improve correctness", "representative_inputs": "Development workload",
            }).manifest()
            artifact = decision_provenance(source, compile_guest_decision(source, features), packet)
            artifact["workspace_version_sha256"] = manifest["version_sha256"]
            receipt = ExecutionReceipt(
                "fixture-runtime", "fixture-image", 0, Output.capture(output), Output.capture(b""),
                Output.capture(json.dumps(artifact).encode()), None, None, None,
            )
            return manifest, receipt

        baseline, baseline_receipt = lane("stock < 5", b"1\n1\n")
        candidate, candidate_receipt = lane("stock < 3", b"1\n0\n")
        approval = RestrictedCandidateApproval(
            scope, uuid4(), uuid4(), baseline["version_sha256"], candidate["version_sha256"], features,
            sha256(packet).hexdigest(), "fixture-runtime", "fixture-image",
        )
        self.lease = RestrictedEvaluationLease(
            scope, approval.plan_id, approval.evaluation_id, uuid4(), "evaluator", 3, pin,
            fingerprint(baseline_receipt.serialize()), fingerprint(candidate_receipt.serialize()),
        )
        self.assignment = RestrictedEvaluationAssignment(
            self.lease, pin, approval, baseline, candidate,
            RestrictedCandidateReceipts(baseline_receipt, candidate_receipt),
            tuple(DecisionCase(features=row, expected=label) for row, label in zip(rows, (True, False), strict=True)),
        )
        self.active = Mock(return_value=True)
        self.complete = Mock(return_value=True)

    def evaluate(self, assignment=None):
        return evaluate_restricted_assignment(
            assignment or self.assignment, is_active=self.active, complete=self.complete,
        )

    def outcome(self):
        self.complete.assert_called_once()
        lease, outcome = self.complete.call_args.args
        self.assertEqual(lease, self.lease)
        return outcome

    def test_only_aggregate_counts_and_receipt_identifiers_are_sent_to_writer(self):
        self.assertTrue(self.evaluate())
        self.active.assert_called_once_with(self.lease)
        outcome = self.outcome()
        self.assertIsNone(outcome.error_code)
        self.assertEqual(asdict(outcome.result), {
            "cases": 2, "baseline_correct": 1, "candidate_correct": 2,
            "baseline_receipt_sha256": self.lease.baseline_receipt_sha256,
            "candidate_receipt_sha256": self.lease.candidate_receipt_sha256,
        })

    def test_lost_or_already_completed_lease_never_claims_success(self):
        self.active.return_value = False
        self.assertFalse(self.evaluate())
        self.complete.assert_not_called()
        self.active.return_value = True
        self.complete.return_value = False
        self.assertFalse(self.evaluate())
        self.outcome()

    def test_foreign_scope_evaluation_or_plan_pin_fails_closed(self):
        approval = self.assignment.approval
        for assignment in (
            replace(self.assignment, approval=replace(approval, plan_id=uuid4())),
            replace(self.assignment, approval=replace(approval, evaluation_id=uuid4())),
            replace(self.assignment, approval=replace(
                approval, scope=Scope(workspace_id=approval.scope.workspace_id, project_id=uuid4()))),
            replace(self.assignment, plan_sha256="b" * 64),
        ):
            with self.subTest(assignment=assignment):
                self.complete.reset_mock()
                self.assertTrue(self.evaluate(assignment))
                self.assertEqual(self.outcome().error_code, "restricted_evaluation_binding_mismatch")

    def test_substituted_receipt_is_rejected_before_scoring(self):
        receipts = self.assignment.receipts
        assignment = replace(self.assignment, receipts=replace(receipts, candidate=receipts.baseline))
        self.assertTrue(self.evaluate(assignment))
        outcome = self.outcome()
        self.assertEqual(outcome.error_code, "restricted_evaluation_receipt_mismatch")
        self.assertIsNone(outcome.result)

    def test_rejected_scoring_inputs_do_not_expose_case_details(self):
        assignment = replace(self.assignment, development_cases=(DecisionCase(features={"stock": 99}, expected=True),))
        self.assertTrue(self.evaluate(assignment))
        outcome = self.outcome()
        self.assertEqual(outcome.error_code, "restricted_evaluation_rejected_inputs")
        self.assertIsNone(outcome.result)


    def transport(self):
        transport = Mock()
        labels = [case.expected for case in self.assignment.development_cases]
        approval = self.assignment.approval
        claim = {
            "id": str(self.lease.job_id), "fence": self.lease.fence,
            "plan_id": str(self.lease.plan_id), "comparison_id": str(self.lease.evaluation_id),
            "plan_sha256": self.lease.plan_sha256, "feature_names": list(approval.feature_names),
            "rows": [case.features for case in self.assignment.development_cases], "labels": labels,
            "input_sha256": approval.input_sha256,
            "evaluation_sha256": fingerprint({
                "feature_names": list(approval.feature_names), "labels": labels, "input_sha256": approval.input_sha256,
            }),
            "runtime_version": approval.runtime_version, "image_digest": approval.image_digest,
            "baseline_version": approval.baseline_version, "candidate_version": approval.candidate_version,
            "baseline": self.assignment.baseline, "candidate": self.assignment.candidate,
            "pair": {
                "baseline": self.assignment.receipts.baseline.serialize(),
                "candidate": self.assignment.receipts.candidate.serialize(),
            },
            "baseline_receipt_sha256": self.lease.baseline_receipt_sha256,
            "candidate_receipt_sha256": self.lease.candidate_receipt_sha256,
        }
        transport.claim_evaluation.return_value = claim
        transport.evaluation_active.return_value = True
        transport.finish_evaluation.return_value = True
        return transport, claim

    def work(self, transport):
        return work_restricted_evaluation(transport, scope=self.lease.scope, worker_id=self.lease.worker_id)

    def test_service_claim_publishes_scores_without_private_cases(self):
        transport, _ = self.transport()
        self.assertTrue(self.work(transport))
        transport.claim_evaluation.assert_called_once_with(self.lease.worker_id)
        lease = (self.lease.job_id, self.lease.worker_id, self.lease.fence)
        transport.evaluation_active.assert_called_once_with(*lease)
        transport.finish_evaluation.assert_called_once_with(*lease, scores={
            "baseline_correct": 1, "candidate_correct": 2,
            "baseline_receipt_sha256": self.lease.baseline_receipt_sha256,
            "candidate_receipt_sha256": self.lease.candidate_receipt_sha256,
        })

    def test_service_rejects_changed_labels_under_same_pinned_inputs(self):
        transport, claim = self.transport()
        claim["labels"] = [False, True]
        self.assertTrue(self.work(transport))
        transport.finish_evaluation.assert_called_once_with(
            self.lease.job_id, self.lease.worker_id, self.lease.fence, error="restricted_evaluation_invalid_assignment",
        )

    def test_service_empty_queue_and_lost_lease_do_not_publish(self):
        transport, claim = self.transport()
        transport.claim_evaluation.return_value = None
        self.assertFalse(self.work(transport))
        transport.claim_evaluation.return_value = claim
        transport.evaluation_active.return_value = False
        self.assertTrue(self.work(transport))
        transport.finish_evaluation.assert_not_called()


    def test_scoped_readiness_follows_successful_poll_and_refreshes_at_bounded_cadence(self):
        transport, _ = self.transport()
        elapsed = [0.0]
        poll = RestrictedEvaluationPoller(
            transport, scope=self.lease.scope, worker_id=self.lease.worker_id, clock=lambda: elapsed[0],
        )
        transport.claim_evaluation.return_value = None
        transport.record_readiness.assert_not_called()
        self.assertFalse(poll())
        elapsed[0] = 9.9
        self.assertFalse(poll())
        self.assertEqual(transport.record_readiness.call_args_list, [call(evaluating=True, ready=True)])
        elapsed[0] = 10.0
        self.assertFalse(poll())
        self.assertEqual(transport.record_readiness.call_args_list, [call(evaluating=True, ready=True)] * 2)

    def test_disconnected_or_failing_poll_revokes_readiness_and_recovers(self):
        transport, _ = self.transport()
        poll = RestrictedEvaluationPoller(transport, scope=self.lease.scope, worker_id=self.lease.worker_id)
        transport.claim_evaluation.return_value = None
        poll()
        transport.claim_evaluation.side_effect = RuntimeError("original poll failure")
        transport.record_readiness.side_effect = OSError("disconnected")
        with self.assertLogs(level="WARNING"):
            with self.assertRaisesRegex(RuntimeError, "original poll failure"):
                poll()
        transport.record_readiness.side_effect = None
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "original poll failure"):
                poll()
        transport.claim_evaluation.side_effect = None
        self.assertFalse(poll())
        self.assertEqual(transport.record_readiness.call_args_list, [
            call(evaluating=True, ready=True), call(evaluating=True, ready=False),
            call(evaluating=True, ready=False), call(evaluating=True, ready=True),
        ])


    def test_poller_admits_at_most_one_successor_after_the_scoped_evaluator_poll(self):
        class TransportWithSuccessor:
            claim_evaluation = Mock(return_value=None)
            approve_next = Mock(return_value=True)
            record_readiness = Mock()

            def approve_next_successor(self):
                self.claim_evaluation.assert_called_once()
                return self.approve_next()

        transport = TransportWithSuccessor()
        poll = RestrictedEvaluationPoller(transport, scope=self.lease.scope, worker_id=self.lease.worker_id)
        self.assertTrue(poll())
        transport.approve_next.assert_called_once_with()
        transport.record_readiness.assert_called_once_with(evaluating=True, ready=True)
