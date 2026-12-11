import json
from dataclasses import replace
from hashlib import sha256
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from uuid import uuid4

from research.evaluation.decision_rules import DecisionCase
from research.evaluation.restricted_feedback import score_restricted_development
from research.experiments.restricted_candidate import RestrictedCandidateApproval, dispatch_restricted_candidate
from research.experiments.restricted_decision import compile_guest_decision, decision_packet, decision_provenance
from research.experiments.sandbox import ExecutionReceipt, Output
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope


def manifest(source):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "decision.py", "files": [{"path": "decision.py", "kind": "source", "content": source}],
        "metric": "Correct decisions", "baseline": "Fixed threshold",
        "acceptance_criterion": "Improve correctness", "representative_inputs": "Two synthetic development cases",
    }).manifest()


class RestrictedCandidateTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.features = ("stock",)
        self.rows = [{"stock": 2}, {"stock": 4}]
        self.baseline, self.candidate = manifest("stock < 5"), manifest("stock < 3")
        self.approval = RestrictedCandidateApproval(
            Scope(workspace_id=uuid4(), project_id=uuid4()), uuid4(), uuid4(),
            self.baseline["version_sha256"], self.candidate["version_sha256"], self.features,
            sha256(decision_packet(self.features, self.rows)).hexdigest(), "pinned", "pinned-image",
        )
        self.provider = AsyncMock()
        self.provider.run_restricted_workspace.side_effect = [
            self.receipt("stock < 5", self.approval.baseline_version, b"1\n1\n"),
            self.receipt("stock < 3", self.approval.candidate_version, b"1\n0\n"),
        ]

    def receipt(self, source, version, output):
        packet = decision_packet(self.features, self.rows)
        proof = decision_provenance(source, compile_guest_decision(source, self.features), packet)
        proof["workspace_version_sha256"] = version
        return ExecutionReceipt("pinned", "pinned-image", 0, Output.capture(output), Output.capture(b""),
                                Output.capture(json.dumps(proof).encode()), None, None, None)

    async def dispatch(self, is_active=lambda _: True, approval=None):
        return await dispatch_restricted_candidate(approval=approval or self.approval,
            baseline=self.baseline, candidate=self.candidate, rows=self.rows,
            provider=self.provider, is_active=is_active)

    async def test_dispatch_worker_only_receives_features_and_evaluator_can_measure(self):
        receipts = await self.dispatch()
        calls = self.provider.run_restricted_workspace.await_args_list
        self.assertEqual([call.args[0] for call in calls], [self.approval.attempt_id("baseline"), self.approval.attempt_id("candidate")])
        self.assertNotEqual(calls[0].args[0], calls[1].args[0])
        self.assertEqual([call.kwargs["rows"] for call in calls], [self.rows, self.rows])
        self.assertEqual(set(calls[0].kwargs), {"manifest", "expected_version", "feature_names", "rows"})
        cases = [DecisionCase(features=row, expected=label) for row, label in zip(self.rows, (True, False), strict=True)]
        result = score_restricted_development(approval=self.approval, baseline=self.baseline,
            candidate=self.candidate, receipts=receipts, development_cases=cases)
        self.assertEqual((result.baseline_correct, result.candidate_correct, result.cases), (1, 2, 2))
        self.assertEqual(result.next_step(current_iteration=1, iteration_limit=2), "seal_candidate_for_confirmation")
        flat = replace(result, candidate_correct=1)
        self.assertEqual(flat.next_step(current_iteration=1, iteration_limit=2), "propose_revision")
        self.assertEqual(flat.next_step(current_iteration=2, iteration_limit=2), "retain_baseline")

    async def test_unapproved_or_out_of_profile_candidate_never_starts_a_guest(self):
        with self.assertRaises(PermissionError):
            await self.dispatch(is_active=lambda _: False)
        self.candidate = manifest("stock + 2 < 4")
        approved = replace(self.approval, candidate_version=self.candidate["version_sha256"])
        with self.assertRaises(ValueError):
            await self.dispatch(approval=approved)
        self.provider.run_restricted_workspace.assert_not_awaited()

    async def test_swapped_input_or_workspace_is_rejected_before_launch(self):
        with self.assertRaisesRegex(ValueError, "approved comparison"):
            await self.dispatch(approval=replace(self.approval, input_sha256="wrong"))
        self.candidate = manifest("stock < 1")
        with self.assertRaisesRegex(ValueError, "pinned version"):
            await self.dispatch()
        self.provider.run_restricted_workspace.assert_not_awaited()

    async def test_lease_loss_between_lanes_prevents_second_guest(self):
        active = iter((True, True, False))
        with self.assertRaises(PermissionError):
            await self.dispatch(is_active=lambda _: next(active))
        self.assertEqual(self.provider.run_restricted_workspace.await_count, 1)

    async def test_evaluator_rejects_nonmatching_cases_and_replayed_baseline_receipt(self):
        receipts = await self.dispatch()
        def score(cases, candidate_receipts):
            return score_restricted_development(approval=self.approval, baseline=self.baseline,
                candidate=self.candidate, receipts=candidate_receipts, development_cases=cases)

        with self.assertRaisesRegex(ValueError, "approved input packet"):
            score([DecisionCase(features={"stock": 99}, expected=False)], receipts)
        original_cases = [DecisionCase(features=row, expected=True) for row in self.rows]
        with self.assertRaisesRegex(ValueError, "pinned inputs"):
            score(original_cases, replace(receipts, candidate=receipts.baseline))
