"""Test the staged candidate syntax and evaluator binding."""

import json
from unittest import TestCase

from research.evaluation.decision_rules import DecisionCase
from research.evaluation.restricted_decision import compare_restricted_workspaces, score_guest_decisions
from research.experiments.restricted_decision import (
    compile_guest_decision, decision_packet, decision_provenance, restricted_workspace_source,
)
from research.experiments.workspace import ExperimentalWorkspace
from research.experiments.sandbox import ExecutionReceipt, Output


class RestrictedDecisionTest(TestCase):
    def test_workspace_source_must_match_the_pinned_manifest(self):
        workspace = ExperimentalWorkspace.model_validate({
            "entrypoint": "candidate.py",
            "files": [{"path": "candidate.py", "kind": "source", "content": "stock < 5"},
                      {"path": "test.py", "kind": "test", "content": "inert development test"}],
            "metric": "Correct decisions", "baseline": "Current rule",
            "acceptance_criterion": "Improve correctness", "representative_inputs": "Fixed evaluation cases",
        })
        manifest = workspace.manifest()
        version = manifest["version_sha256"]
        self.assertEqual(restricted_workspace_source(manifest, expected_version=version), "stock < 5")
        manifest["files"][0]["content"] = "True"
        with self.assertRaisesRegex(ValueError, "pinned version"):
            restricted_workspace_source(manifest, expected_version=version)

    def test_rejects_executable_syntax_and_unknown_features(self):
        for source in ("f(x)", "x.__class__", "x > 0; True", "x > y", "0 <= x < 4", "x",
                       "x > 1_000_001", "x >= True", "x[0] == 0", "[True][0]"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                compile_guest_decision(source, ("x",))
        self.assertIn("&&", compile_guest_decision("x > -1 and not (x == 4)", ("x",)))

    def test_evaluator_rejects_wrong_input_provenance_and_extra_columns(self):
        source = "x > 3"
        features = ("x",)
        cases = [DecisionCase(features={"x": 4}, expected=True)]
        packet = decision_packet(features, [cases[0].features])
        proof = decision_provenance(source, compile_guest_decision(source, features), packet)
        receipt = ExecutionReceipt("version", "image", 0, Output.capture(b"1\n"), Output.capture(b""),
                                   Output.capture(json.dumps(proof).encode()), None, None, None)
        self.assertEqual(score_guest_decisions(receipt, source=source, feature_names=features, cases=cases), 1)
        with self.assertRaisesRegex(ValueError, "pinned inputs"):
            score_guest_decisions(receipt, source=source, feature_names=features,
                                  cases=[DecisionCase(features={"x": 5}, expected=True)])
        with self.assertRaisesRegex(ValueError, "feature values"):
            decision_packet(features, [{"x": 4, "expected": 1}])

    def test_comparison_derives_improvement_and_requires_the_evaluator_pinned_runtime(self):
        cases = [DecisionCase(features={"x": 3}, expected=False), DecisionCase(features={"x": 4}, expected=True)]
        features = ("x",)
        packet = decision_packet(features, [case.features for case in cases])

        def evidence(source, output):
            manifest = ExperimentalWorkspace.model_validate({
                "entrypoint": "candidate.py",
                "files": [{"path": "candidate.py", "kind": "source", "content": source}],
                "metric": "Correct decisions", "baseline": "Prior rule",
                "acceptance_criterion": "Improve correctness", "representative_inputs": "Fixed inputs",
            }).manifest()
            version = manifest["version_sha256"]
            proof = decision_provenance(source, compile_guest_decision(source, features), packet)
            proof["workspace_version_sha256"] = version
            receipt = ExecutionReceipt("pinned", "image", 0, Output.capture(output), Output.capture(b""),
                                       Output.capture(json.dumps(proof).encode()), None, None, None)
            return receipt, manifest, version

        comparison = dict(baseline=evidence("x > 4", b"0\n0\n"), candidate=evidence("x > 3", b"0\n1\n"),
                          feature_names=features, cases=cases, runtime_version="pinned")
        verdict = compare_restricted_workspaces(**comparison, image_digest="image")
        self.assertEqual((verdict["baseline"]["correct"], verdict["candidate"]["correct"], verdict["correct_delta"]), (1, 2, 1))
        self.assertNotEqual(verdict["baseline"]["receipt_sha256"], verdict["candidate"]["receipt_sha256"])
        with self.assertRaisesRegex(ValueError, "unapproved runtime or image"):
            compare_restricted_workspaces(**comparison, image_digest="other")
