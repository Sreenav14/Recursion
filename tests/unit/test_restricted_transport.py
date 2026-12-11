import unittest
from contextlib import nullcontext
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from research.experiments.restricted_decision import decision_packet
from research.kernel import fingerprint
from research.persistence.restricted_transport import RestrictedTransport, cohort_digest


class RestrictedTransportTests(unittest.TestCase):
    def setUp(self):
        self.scope = SimpleNamespace(workspace_id=uuid4(), project_id=uuid4())
        self.transport = RestrictedTransport(None, self.scope)
        self.cursor = Mock()
        self.transaction = patch.object(self.transport, "_transaction", return_value=nullcontext(self.cursor))
        self.open_transaction = self.transaction.start()
        self.addCleanup(self.transaction.stop)
        self.rows = [{"score": 2}]
        self.names = ["score"]
        self.input_sha256 = sha256(decision_packet(tuple(self.names), self.rows)).hexdigest()

    def claim_record(self):
        return {"rows": self.rows, "feature_names": self.names, "input_sha256": self.input_sha256}

    def test_runner_claim_omits_all_evaluator_fields(self):
        claim = self.claim_record()
        self.cursor.fetchone.return_value = (claim,)
        self.assertEqual(self.transport.claim_execution("native"), claim)
        self.open_transaction.assert_called_once_with(evaluating=False)
        claim["labels"] = [True]
        with self.assertRaises(PermissionError):
            self.transport.claim_execution("native")

    def test_evaluator_claim_verifies_both_receipts_and_private_cohort(self):
        pair = {"baseline": {"exit_code": 0}, "candidate": {"exit_code": 1}}
        claim = self.claim_record() | {
            "pair": pair, "labels": [True],
            "evaluation_sha256": cohort_digest(self.names, self.input_sha256, [True]),
            **{f"{lane}_receipt_sha256": fingerprint(receipt) for lane, receipt in pair.items()},
        }
        self.cursor.fetchone.return_value = (claim,)
        self.assertEqual(self.transport.claim_evaluation("evaluation"), claim)
        self.open_transaction.assert_called_once_with(evaluating=True)
        claim["pair"]["candidate"]["exit_code"] = 4
        with self.assertRaisesRegex(ValueError, "receipt evidence"):
            self.transport.claim_evaluation("evaluation")

    def test_cohort_attachment_checks_private_commitment_before_writing(self):
        self.cursor.fetchone.return_value = (self.names, self.input_sha256,
                                             cohort_digest(self.names, self.input_sha256, [True]))
        with self.assertRaisesRegex(ValueError, "Evaluation labels"):
            self.transport.attach_cohort(uuid4(), uuid4(), self.rows, [False])
        self.assertEqual(self.cursor.execute.call_count, 1)
        self.open_transaction.assert_called_once_with(evaluating=True)

    def test_readiness_writer_is_role_specific_and_absent_schema_fails_closed(self):
        self.cursor.fetchone.return_value = (False,)
        self.assertFalse(self.transport.record_readiness(evaluating=True, ready=True))
        self.open_transaction.assert_called_once_with(evaluating=True)
        self.cursor.fetchone.side_effect = [(True,), (True,)]
        self.assertTrue(self.transport.record_readiness(evaluating=False, ready=False))
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         (self.scope.workspace_id, self.scope.project_id, False, False))

    def test_successor_approval_rejects_unverified_manifest_before_binding(self):
        self.cursor.fetchone.side_effect = [(True,), ({
            "plan_id": str(uuid4()), "proposal": {"parent_sha256": "a"*64, "version_sha256": "b"*64},
            "candidate_version": "a"*64, "feature_names": ["score"], "program_sha256": "c"*64,
            "execution_profile": "integer-decision-v1",
        },)]
        self.assertFalse(self.transport.approve_next_successor())
        self.assertEqual(self.cursor.execute.call_count, 2)
        self.open_transaction.assert_called_once_with(evaluating=True)

    def test_cleanup_claim_has_distinct_role_and_only_deterministic_id_material(self):
        job, plan, comparison = (str(uuid4()) for _ in range(3))
        record = {"id": job, "plan_id": plan, "comparison_id": comparison, "fence": 9,
                  "execution_profile": "integer-decision-v1"}
        self.cursor.fetchone.side_effect = [(True,), (record,)]
        self.assertEqual(self.transport.claim_execution_cleanup("native", lease_seconds=45), record)
        self.open_transaction.assert_called_once_with(evaluating=False)
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         (self.scope.workspace_id, self.scope.project_id, "native", 45))

    def test_unverified_cleanup_settles_only_with_checked_fence(self):
        self.cursor.fetchone.return_value = (True,)
        job = uuid4()
        self.assertTrue(self.transport.finish_execution_cleanup(job, "native", 9, destroyed=False))
        self.assertIn("finish_restricted_cleanup", self.cursor.execute.call_args.args[0])
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         (self.scope.workspace_id, self.scope.project_id, job, "native", 9, False))
        with self.assertRaises(ValueError):
            self.transport.finish_execution_cleanup(job, "native", 9, destroyed=1)

    def test_evaluator_expiry_has_separate_scope_and_missing_migration_is_no_op(self):
        self.cursor.fetchone.return_value = (False,)
        self.assertEqual(self.transport.fail_expired_evaluations(), 0)
        self.assertEqual(self.cursor.execute.call_count, 1)
        self.cursor.fetchone.side_effect = [(True,), (2,)]
        self.assertEqual(self.transport.fail_expired_evaluations(limit=5), 2)
        self.open_transaction.assert_called_with(evaluating=True)
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         (self.scope.workspace_id, self.scope.project_id, 5))

    def test_busy_native_recovery_blocks_new_boot_even_between_cleanup_retries(self):
        self.cursor.fetchone.side_effect = [(True,), (True,), (True,)]
        self.assertIsNone(self.transport.claim_execution("native"))
        self.assertEqual(self.cursor.execute.call_count, 3)
        self.assertIn("ar.restricted_native_busy", self.cursor.execute.call_args.args[0])
