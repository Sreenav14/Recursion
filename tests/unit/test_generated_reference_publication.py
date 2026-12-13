from hashlib import sha256
import json
from unittest import TestCase

from research.experiments.workspace import ExperimentalWorkspace
from research.persistence.python_baseline_publication import reference_manifest_from_study


def generated_workspace(entrypoint="regression.py"):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": entrypoint,
        "files": [{"path": entrypoint, "kind": "source",
                   "content": "raise RuntimeError('must never run during publication')"}],
        "metric": "mae", "baseline": "Reference estimator",
        "acceptance_criterion": "Compare on the same development cohort",
        "representative_inputs": "Frozen training and unlabeled development observations",
    })


class GeneratedReferencePublicationTests(TestCase):
    def test_preserve_exact_code_version_without_executing_it(self):
        workspace = generated_workspace()
        manifest = workspace.manifest()
        retained = manifest | {"title": "A proposed reference", "specialist_id": "agent"}
        study = {"review_kind": "live_objective_study", "experimental_workspaces": [retained]}
        content = reference_manifest_from_study(study, manifest["version_sha256"])
        self.assertEqual(json.loads(content), manifest)
        self.assertEqual(content, reference_manifest_from_study(study, manifest["version_sha256"]))
        self.assertEqual(sha256(content).hexdigest(), sha256(json.dumps(manifest,
            sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest())

    def test_reject_wrong_version_tampering_and_ambiguous_selection(self):
        manifest = generated_workspace().manifest()
        study = {"review_kind": "live_objective_study", "experimental_workspaces": [manifest]}
        with self.assertRaises(ValueError):
            reference_manifest_from_study(study, "0"*64)
        for altered in (
            study | {"review_kind": "static_review"},
            study | {"experimental_workspaces": [manifest, manifest]},
            study | {"experimental_workspaces": [manifest | {"files": [
                manifest["files"][0] | {"content": "altered"}]}]},
        ):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                reference_manifest_from_study(altered, manifest["version_sha256"])

    def test_reject_unsupported_source_language(self):
        manifest = generated_workspace("reference.js").manifest()
        with self.assertRaises(ValueError):
            reference_manifest_from_study({"review_kind": "live_objective_study",
                "experimental_workspaces": [manifest]}, manifest["version_sha256"])
