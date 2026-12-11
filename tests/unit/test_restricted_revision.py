"""Pure bounded threshold revisions from aggregate evidence only."""

from dataclasses import replace
from hashlib import sha256
from unittest import TestCase

from research.evaluation.restricted_feedback import RestrictedDevelopmentResult
from research.experiments.restricted_decision import compile_guest_decision, restricted_workspace_source
from research.experiments.workspace import ExperimentalWorkspace
from research.orchestration.restricted_revision import propose_restricted_revision


def manifest(source):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "decision.py", "files": [{"path": "decision.py", "kind": "source", "content": source}],
        "metric": "Correct decisions", "baseline": "Fixed threshold",
        "acceptance_criterion": "Improve correctness", "representative_inputs": "Two synthetic cases",
    }).manifest()


class RestrictedRevisionTests(TestCase):
    def setUp(self):
        self.baseline = manifest("stock < 5")
        self.prior = manifest("stock < 4")
        self.result = RestrictedDevelopmentResult(2, 1, 1, "a" * 64, "b" * 64)

    def propose(self, **overrides):
        specific = {
            "result": self.result, "current_iteration": 1, "iteration_limit": 3, "remaining_proposals": 2,
            "baseline_manifest": self.baseline, "baseline_version": self.baseline["version_sha256"],
            "prior_manifest": self.prior, "prior_version": self.prior["version_sha256"], "feature_names": ("stock",),
        }
        return propose_restricted_revision(**(specific | overrides))

    def test_reproducible_compiled_child_is_unmeasured(self):
        proposal = self.propose()
        self.assertEqual(proposal, self.propose())
        self.assertEqual(proposal.next_iteration, 2)
        self.assertEqual(proposal.manifest["parent_sha256"], self.prior["version_sha256"])
        self.assertEqual(proposal.manifest["execution_status"], "awaiting_isolated_runner")
        source = restricted_workspace_source(proposal.manifest, expected_version=proposal.manifest["version_sha256"])
        self.assertEqual(source, "stock < 3")
        self.assertEqual(proposal.program_sha256, sha256(compile_guest_decision(source, ("stock",)).encode()).hexdigest())

    def test_skip_compiled_equivalent_of_previous_source(self):
        proposal = self.propose()
        next_ = self.propose(current_iteration=2, tried_sources=("(stock<0x4)",),
                             prior_manifest=proposal.manifest, prior_version=proposal.manifest["version_sha256"])
        self.assertEqual(next_.manifest["files"][0]["content"], "stock < 2")
        self.assertNotEqual(next_.program_sha256, proposal.program_sha256)

    def test_no_revision_if_development_improved_or_budget_exhausted(self):
        self.assertIsNone(self.propose(result=replace(self.result, candidate_correct=2)))
        self.assertIsNone(self.propose(remaining_proposals=0))
        self.assertIsNone(self.propose(iteration_limit=1))

    def test_no_readmission_on_invalid_inputs_or_missing_lineage(self):
        with self.assertRaisesRegex(ValueError, "development aggregate"):
            self.propose(result=replace(self.result, candidate_correct=3))
        with self.assertRaisesRegex(ValueError, "revision budget"):
            self.propose(iteration_limit=100000)
        with self.assertRaisesRegex(ValueError, "tried-source history"):
            self.propose(current_iteration=2)
        with self.assertRaisesRegex(ValueError, "pinned version"):
            self.propose(prior_version="0" * 64)

    def test_neighborhood_may_be_empty(self):
        no_threshold = manifest("True")
        self.assertIsNone(self.propose(prior_manifest=no_threshold, prior_version=no_threshold["version_sha256"]))
        self.assertIsNone(self.propose(current_iteration=2, tried_sources=("stock < 3",)))
