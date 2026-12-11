"""Negative and positive coverage for the evaluator-only Python profile."""

import json
from dataclasses import asdict, replace
from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.evaluation.decision_rules import DecisionCase
from research.evaluation.python_workspace import PythonDecisionEvaluationApproval, score_python_decision_development
from research.evaluation.restricted_execution_worker import work_restricted_evaluation
from research.experiments.python_workspace import PYTHON_PROFILE, python_workspace_provenance
from research.experiments.restricted_candidate import RestrictedCandidateReceipts
from research.experiments.restricted_decision import decision_packet
from research.experiments.sandbox import ExecutionReceipt, Output
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope, fingerprint


class PythonWorkspaceEvaluationTest(TestCase):
    def setUp(self):
        features = ("stock",)
        rows = [{"stock": 2}, {"stock": 4}]
        labels = [True, False]
        packet = decision_packet(features, rows)

        def workspace(source):
            return ExperimentalWorkspace.model_validate({
                "entrypoint": "main.py",
                "files": [{"path": "main.py", "kind": "source", "content": source}],
                "metric": "Correct decisions", "baseline": "Threshold",
                "acceptance_criterion": "Improve correctness", "representative_inputs": "Synthetic inventory",
            }).manifest()

        # The evaluator never imports or executes either workspace. These valid
        # Python source files would raise immediately if loaded.
        self.baseline = workspace("raise AssertionError('Never execute baseline in evaluator')\n")
        self.candidate = workspace("raise AssertionError('Never execute candidate in evaluator')\n")

        def receipt(manifest, output):
            proof = python_workspace_provenance(
                manifest, expected_version=manifest["version_sha256"], input_bytes=packet,
            )
            return ExecutionReceipt(
                "pinned-runtime", ("sha256:" + "c" * 64), 0, Output.capture(output), Output.capture(b""),
                Output.capture(json.dumps(proof, sort_keys=True).encode()), None, None, None,
            )

        baseline, candidate = receipt(self.baseline, b"1\n1\n"), receipt(self.candidate, b"1\n0\n")
        self.receipts = RestrictedCandidateReceipts(baseline, candidate)
        input_hash = sha256(packet).hexdigest()
        self.approval = PythonDecisionEvaluationApproval(
            Scope(workspace_id=uuid4(), project_id=uuid4()), uuid4(), uuid4(),
            self.baseline["version_sha256"], self.candidate["version_sha256"], features, input_hash,
            fingerprint({"feature_names": list(features), "labels": labels, "input_sha256": input_hash}),
            "pinned-runtime", ("sha256:" + "c" * 64), fingerprint(baseline.serialize()), fingerprint(candidate.serialize()),
        )
        self.cases = tuple(DecisionCase(features=row, expected=label) for row, label in zip(rows, labels, strict=True))

    def score(self, *, approval=None, candidate=None, receipts=None, cases=None):
        return score_python_decision_development(
            approval=approval if approval is not None else self.approval, baseline=self.baseline,
            candidate=candidate if candidate is not None else self.candidate,
            receipts=receipts if receipts is not None else self.receipts,
            development_cases=cases if cases is not None else self.cases,
        )

    def with_candidate_receipt(self, receipt):
        return (replace(self.approval, candidate_receipt_sha256=fingerprint(receipt.serialize())),
                replace(self.receipts, candidate=receipt))

    def test_scores_captured_bits_without_loading_candidate_or_disclosing_private_cases(self):
        self.assertEqual(asdict(self.score()), {
            "cases": 2, "baseline_correct": 1, "candidate_correct": 2,
            "baseline_receipt_sha256": self.approval.baseline_receipt_sha256,
            "candidate_receipt_sha256": self.approval.candidate_receipt_sha256,
        })

    def test_rejects_changed_features_or_private_labels(self):
        changed_features = (DecisionCase(features={"stock": 3}, expected=True), self.cases[1])
        swapped_labels = tuple(DecisionCase(features=case.features, expected=not case.expected) for case in self.cases)
        with self.assertRaisesRegex(ValueError, "public packet"):
            self.score(cases=changed_features)
        with self.assertRaisesRegex(ValueError, "Protected development labels"):
            self.score(cases=swapped_labels)

    def test_rejects_unapproved_profile_and_criterion(self):
        for approval in (replace(self.approval, profile="arbitrary"), replace(self.approval, criterion="custom")):
            with self.subTest(approval=approval), self.assertRaisesRegex(ValueError, "profile or criterion"):
                self.score(approval=approval)

    def test_rejects_unpinned_receipt_and_forged_provenance_even_if_durably_stored(self):
        replay = self.receipts.baseline
        with self.assertRaisesRegex(ValueError, "durable evidence pin"):
            self.score(receipts=replace(self.receipts, candidate=replay))
        approval, receipts = self.with_candidate_receipt(replay)
        with self.assertRaisesRegex(ValueError, "Execution provenance"):
            self.score(approval=approval, receipts=receipts)

    def test_rejects_wrong_version_even_if_receipt_artifact_is_valid(self):
        with self.assertRaisesRegex(ValueError, "pinned version"):
            self.score(candidate=self.baseline)

    def test_checks_receipt_runtime_status_and_output_hash_before_counting(self):
        candidate = self.receipts.candidate
        for receipt, error in (
            (replace(candidate, image_digest="other"), "runtime or image"),
            (replace(candidate, exit_code=1), "did not finish cleanly"),
            (replace(candidate, stderr=Output.capture(b"unexpected")), "did not finish cleanly"),
            (replace(candidate, stdout=replace(candidate.stdout, sha256="a" * 64)), "checksum or length"),
            (replace(candidate, stdout=Output.capture(b"1\n0\nextra\n")), "one newline-terminated decision bit"),
            (replace(candidate, stdout=Output.capture(b"1\r\n0\r\n")), "one newline-terminated decision bit"),
            (replace(candidate, stdout=Output.capture(b"1\n0")), "one newline-terminated decision bit"),
        ):
            with self.subTest(error=error):
                approval, receipts = self.with_candidate_receipt(receipt)
                with self.assertRaisesRegex(ValueError, error):
                    self.score(approval=approval, receipts=receipts)


    def claimed_transport(self):
        approval = self.approval
        claim = {
            "id": str(uuid4()), "fence": 1, "plan_id": str(approval.plan_id),
            "comparison_id": str(approval.comparison_id), "plan_sha256": "d" * 64,
            "baseline_version": approval.baseline_version, "candidate_version": approval.candidate_version,
            "feature_names": list(approval.feature_names), "input_sha256": approval.input_sha256,
            "evaluation_sha256": approval.evaluation_sha256, "runtime_version": approval.runtime_version,
            "image_digest": approval.image_digest, "baseline_receipt_sha256": approval.baseline_receipt_sha256,
            "candidate_receipt_sha256": approval.candidate_receipt_sha256, "execution_profile": PYTHON_PROFILE,
            "rows": [case.features for case in self.cases], "labels": [case.expected for case in self.cases],
            "baseline": self.baseline, "candidate": self.candidate,
            "pair": {"baseline": self.receipts.baseline.serialize(), "candidate": self.receipts.candidate.serialize()},
        }
        transport = Mock()
        transport.claim_evaluation.return_value = claim
        transport.evaluation_active.return_value = True
        return transport, claim

    def test_running_evaluator_routes_trusted_python_profile_on_independently_approved_image(self):
        transport, _ = self.claimed_transport()
        self.assertTrue(work_restricted_evaluation(
            transport, scope=self.approval.scope, worker_id="worker", python_image_digest=self.approval.image_digest,
        ))
        self.assertEqual(transport.finish_evaluation.call_args.kwargs["scores"], {
            "baseline_correct": 1, "candidate_correct": 2,
            "baseline_receipt_sha256": self.approval.baseline_receipt_sha256,
            "candidate_receipt_sha256": self.approval.candidate_receipt_sha256,
        })

    def test_evaluator_rejects_unconfigured_python_image_or_unrecognized_profile(self):
        for profile, image in ((PYTHON_PROFILE, None), (PYTHON_PROFILE, "sha256:" + "d" * 64),
                               ("custom", self.approval.image_digest)):
            with self.subTest(profile=profile, image=image):
                transport, claim = self.claimed_transport()
                claim["execution_profile"] = profile
                self.assertTrue(work_restricted_evaluation(
                    transport, scope=self.approval.scope, worker_id="worker", python_image_digest=image,
                ))
                self.assertEqual(transport.finish_evaluation.call_args.kwargs, {
                    "error": "restricted_evaluation_invalid_assignment",
                })
