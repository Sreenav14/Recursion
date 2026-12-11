"""Scope and budget tests for post-evaluation adaptive proposals."""

from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from research.evaluation.restricted_feedback import RestrictedDevelopmentResult
from research.experiments.workspace import ExperimentalWorkspace
from research.persistence.restricted_feedback import _decision


def _workspace(source, parent=None):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "decision.py",
        "files": [{"path": "decision.py", "kind": "source", "content": source}],
        "metric": "accuracy", "baseline": "threshold",
        "acceptance_criterion": "improve score", "representative_inputs": "fixed integers",
    }).manifest(parent)


class RestrictedAdaptiveHandoffTests(TestCase):
    def _decide(self, correct, limit):
        baseline = _workspace("x < 3")
        candidate = _workspace("x < 1", baseline["version_sha256"])
        score = RestrictedDevelopmentResult(6, 4, correct, "a" * 64, "b" * 64)
        pair = {m["version_sha256"]: m for m in (baseline, candidate)}
        outcome = _decision(
            InMemorySaver(), scope=SimpleNamespace(workspace_id=uuid4(), project_id=uuid4()), plan_id=uuid4(),
            result=score, stage_limit=limit, binding=(*pair, ["x"]), workspaces=pair, alive=lambda: True,
        )
        return outcome, candidate

    def test_tie_generates_unmeasured_child_with_new_digest(self):
        (action, _, proposal, digest), candidate = self._decide(4, 4)
        self.assertEqual(action, "revision_proposed")
        self.assertNotEqual(proposal["version_sha256"], candidate["version_sha256"])
        self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_no_revision_when_budget_exhausted_or_candidate_improves(self):
        self.assertEqual(self._decide(3, 3)[0][0], "retain_baseline")
        self.assertEqual(self._decide(6, 4)[0][0], "confirmation_needed")
        self.assertIsNone(self._decide(6, 4)[0][2])

