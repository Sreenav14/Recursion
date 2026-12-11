from hashlib import sha256
from unittest import TestCase

from benchmarks.intelligence_v1.freeze import assets, canonical
from research.evaluation.architecture_benchmark_inputs import (
    PilotInputDenied, independent_evaluator_input, public_model_input,
)


def digest(value):
    return sha256(value).hexdigest()


class PilotInputsTest(TestCase):
    def test_all_frozen_pairs_are_role_separated(self):
        fixture = assets()
        cases = [name for name in fixture if name.startswith("public/")]
        self.assertEqual(len(cases), 12)
        for case in cases:
            with self.subTest(case=case):
                task = case.split("/")[1].split(".")[0]
                public = fixture[case]
                private = fixture[f"evaluator_only/{task}.json"]
                self.assertEqual(public_model_input(task, digest(public), public).public_bytes, public)
                self.assertEqual(independent_evaluator_input(task, digest(private), private)["task"], task)
                with self.assertRaises(PilotInputDenied):
                    public_model_input(task, digest(private), private)
                with self.assertRaises(PilotInputDenied):
                    independent_evaluator_input(task, digest(public), public)

    def test_tampering_scope_substitution_and_nested_private_output_fail(self):
        fixture = assets()["public/RET-01.json"]
        for task, pin, data in [
            ("RET-01", digest(fixture), fixture+b" "),
            ("RET-02", digest(fixture), fixture),
            ("../RET-01", digest(fixture), fixture),
        ]:
            with self.assertRaises(PilotInputDenied):
                public_model_input(task, pin, data)
        for key in ("confirmation", "evaluator_only_path", "mandatory"):
            data = canonical({"kind": "retrieval", "version": "recursion-intelligence-pilot-v1",
                              "task": "RET-01", "objective": "valid", "nested": [{key: "hidden"}]})
            with self.assertRaises(PilotInputDenied):
                public_model_input("RET-01", digest(data), data)

    def test_manifest_not_an_arm_input(self):
        manifest = assets()["owner_manifest.json"]
        with self.assertRaises(PilotInputDenied):
            public_model_input("RET-01", digest(manifest), manifest)
