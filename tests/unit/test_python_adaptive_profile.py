"""Eligibility and determinism for adaptive multi-file Python."""

from unittest import TestCase

from research.experiments.workspace import ExperimentalWorkspace
from research.orchestration.python_admission import propose_python_revision, python_proposal_digest, python_workspace_versions


def workspace(expression, parent=None, data_kind="development_data"):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "main.py",
        "files": [
            {"path":"main.py", "kind":"source", "content":"from rule import decide\n"},
            {"path":"rule.py", "kind":"source", "content":"def decide(stock):\n    return " + expression + "\n"},
            {"path":"data.txt", "kind":data_kind, "content":"public test value"},
        ],
        "metric":"accuracy","baseline":"fixed threshold","acceptance_criterion":"higher score",
        "representative_inputs":"pinned integers",
    }).manifest(parent)


class PythonAdaptiveProfileTests(TestCase):
    def test_distinct_pinned_multifile_manifest_only(self):
        good = workspace("stock < 4")
        bad = workspace("stock < 5", data_kind="dependencies")
        self.assertEqual(python_workspace_versions({"experimental_workspaces":[good,bad]}), (good["version_sha256"],))
        self.assertEqual(python_workspace_versions({"experimental_workspaces":[good,good,bad]}), ())

    def test_revision_changes_only_rule_and_binds_parent(self):
        baseline = workspace("stock < 4")
        prior = workspace("stock < 0", baseline["version_sha256"])
        args = dict(baseline_manifest=baseline, baseline_version=baseline["version_sha256"],
                    prior_manifest=prior, prior_version=prior["version_sha256"], feature_names=("stock",))
        proposed = propose_python_revision(**args)
        self.assertEqual(proposed, propose_python_revision(**args))
        self.assertEqual(proposed.manifest["parent_sha256"], prior["version_sha256"])
        self.assertEqual(proposed.program_sha256, python_proposal_digest(proposed.manifest, proposed.manifest["version_sha256"]))
        for file in proposed.manifest["files"]:
            if file["path"]=="rule.py":
                self.assertIn("stock < 1", file["content"])
            else:
                self.assertIn(file, prior["files"])

    def test_unknown_revision_shape_abstains(self):
        baseline = workspace("stock < 4")
        prior = workspace("stock < 2 and stock > 0", baseline["version_sha256"])
        self.assertIsNone(propose_python_revision(
            baseline_manifest=baseline, baseline_version=baseline["version_sha256"],
            prior_manifest=prior, prior_version=prior["version_sha256"], feature_names=("stock",),
        ))

