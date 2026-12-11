"""Objective adaptation relies only on committed development aggregates."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from research.evaluation.restricted_feedback import RestrictedDevelopmentResult
from research.orchestration.checkpoints import new_checkpointer
from research.orchestration.objective_research import checkpointed_restricted_feedback


class ObjectiveRestrictedFeedbackTests(TestCase):
    def setUp(self):
        self.checkpointer = new_checkpointer()
        self.aggregate = RestrictedDevelopmentResult(10, 7, 7, "a" * 64, "b" * 64)

    def invoke(self, **options):
        arguments = {
            "objective_thread_id": "research-v1:test-run",
            "result": self.aggregate,
            "current_iteration": 1,
            "iteration_limit": 3,
            "remaining_proposals": 2,
            "alive": lambda: True,
        }
        return checkpointed_restricted_feedback(self.checkpointer, **(arguments | options))

    def test_durable_replay_does_not_recompute_completed_decision(self):
        expected = {"action": "propose_revision", "reason": "development_not_improved", "next_iteration": 2}
        self.assertEqual(self.invoke(), expected)
        with patch.object(RestrictedDevelopmentResult, "next_step", side_effect=AssertionError("replayed")):
            self.assertEqual(self.invoke(), expected)

    def test_persistent_checkpoint_rejects_changed_aggregate_or_budget(self):
        self.invoke()
        for changed in (
            {"result": replace(self.aggregate, candidate_correct=8)},
            {"remaining_proposals": 0},
        ):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "checkpoint input changed"):
                self.invoke(**changed)

    def test_second_iteration_does_not_overwrite_first_checkpoint(self):
        self.assertEqual(self.invoke()["next_iteration"], 2)
        improved = self.invoke(current_iteration=2, result=replace(self.aggregate, candidate_correct=8))
        self.assertEqual(improved, {"action": "seal_candidate_for_confirmation", "reason": "development_improved",
                                    "next_iteration": None})
        self.assertEqual(self.invoke()["next_iteration"], 2)

    def test_iteration_limit_and_exhausted_proposal_budget_retain_baseline(self):
        exhausted = self.invoke(remaining_proposals=0)
        self.assertEqual(exhausted, {"action": "retain_baseline", "reason": "proposal_budget_exhausted",
                                     "next_iteration": None})
        capped = self.invoke(current_iteration=3)
        self.assertEqual(capped, {"action": "retain_baseline", "reason": "iteration_limit_reached",
                                  "next_iteration": None})

    def test_invalid_evaluation_and_stale_lease_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "Invalid restricted development aggregate"):
            self.invoke(result=replace(self.aggregate, candidate_correct=11))
        with self.assertRaisesRegex(TypeError, "verified development aggregate"):
            self.invoke(result={"cases": 10})
        with self.assertRaisesRegex(RuntimeError, "lease is no longer active"):
            self.invoke(alive=lambda: False)

    def test_checkpoint_can_resume_interrupted_decision(self):
        checks = iter((True, True, False))
        with self.assertRaisesRegex(RuntimeError, "lease is no longer active"):
            self.invoke(alive=lambda: next(checks))
        self.assertEqual(self.invoke()["action"], "propose_revision")
