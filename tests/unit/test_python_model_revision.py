"""Configured model revision consumes aggregates without forwarding private evidence."""
import json
from unittest import TestCase
from unittest.mock import Mock

from research.evaluation.restricted_feedback import RestrictedDevelopmentResult
from research.experiments.workspace import ExperimentalWorkspace
from research.orchestration.checkpoints import new_checkpointer
from research.orchestration.python_model_revision import checkpointed_python_model_revision
from research.orchestration.python_admission import propose_python_revision


def workspace(expression, *, top_level=""):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "main.py",
        "files": [{"path": "main.py", "kind": "source", "content": "from rule import decide\n"},
                  {"path": "rule.py", "kind": "source",
                   "content": "def decide(stock):\n    return " + expression + "\n" + top_level},
                  {"path": "example.txt", "kind": "development_data", "content": "not provided to model"}],
        "metric": "Correct decisions", "baseline": "threshold", "acceptance_criterion": "Improve score",
        "representative_inputs": "public features",
    }).manifest()


class PythonModelRevisionTests(TestCase):
    def setUp(self):
        self.baseline, self.prior = workspace("stock < 5"), workspace("stock < 9")
        self.call = Mock(return_value={"action": "revise", "decision_expression": "stock < 7 and stock > 2"})
        self.args = dict(
            objective_thread_id="objective:scope:approved-plan", result=RestrictedDevelopmentResult(6, 4, 4, "a" * 64, "b" * 64),
            current_iteration=1, iteration_limit=2, remaining_proposals=1, baseline_manifest=self.baseline,
            baseline_version=self.baseline["version_sha256"], prior_manifest=self.prior, prior_version=self.prior["version_sha256"],
            feature_names=("stock",), route="configured-plan-route", call=self.call, alive=lambda: True,
        )
        self.store = new_checkpointer()

    def revise(self, **changes):
        return checkpointed_python_model_revision(self.store, **(self.args | changes))

    def test_configured_route_sees_aggregate_only_and_replays_single_model_operation(self):
        revision = self.revise()
        self.assertIsNotNone(revision)
        self.assertEqual(self.revise(), revision)
        self.call.assert_called_once()
        route, key, request = self.call.call_args.args
        self.assertEqual(route, "configured-plan-route")
        self.assertTrue(key.startswith("restricted-python-revision:1:"))
        self.assertEqual(request.kind, "plan")
        self.assertLessEqual(request.max_output_tokens, 512)
        serialized = json.loads(request.structured_input)
        self.assertEqual(set(serialized), {"task", "feature_names", "development_aggregate"})
        self.assertEqual(serialized["development_aggregate"], {"cases": 6, "baseline_correct": 4, "candidate_correct": 4})
        self.assertNotIn("not provided to model", request.structured_input)
        self.assertNotIn("a" * 64, request.structured_input)
        self.assertEqual(revision.manifest["parent_sha256"], self.prior["version_sha256"])
        self.assertEqual(revision.next_iteration, 2)
        files = {file["path"]: file["content"] for file in revision.manifest["files"]}
        self.assertEqual(files["rule.py"], "def decide(stock):\n    return stock < 7 and stock > 2\n")
        self.assertEqual(files["example.txt"], "not provided to model")

    def test_budget_stop_never_calls_model(self):
        self.assertIsNone(self.revise(remaining_proposals=0))
        self.call.assert_not_called()

    def test_model_can_stop_and_checkpoint_the_stop(self):
        self.call.return_value = {"action": "stop"}
        self.assertIsNone(self.revise())
        self.assertIsNone(self.revise())
        self.call.assert_called_once()

    def test_assertion_payload_and_executably_unsafe_proposals_never_publish(self):
        self.call.return_value = {"action": "revise", "decision_expression": "stock < 6\nassert False"}
        self.assertIsNone(self.revise())
        self.call.assert_called_once()

    def test_ineligible_prior_with_top_level_assert_keeps_both_revision_guards(self):
        prior = workspace("stock < 8", top_level="assert decide(4)\n")
        source = dict(prior_manifest=prior, prior_version=prior["version_sha256"])
        deterministic = {name: self.args[name] for name in ("baseline_manifest", "baseline_version", "feature_names")}
        self.assertIsNone(propose_python_revision(**(deterministic | source)))
        self.assertIsNone(self.revise(**source))
        self.call.assert_not_called()
