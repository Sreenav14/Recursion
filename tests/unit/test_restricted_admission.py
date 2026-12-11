"""Only immutable and runnable restricted manifests are eligible."""

from unittest import TestCase

from research.experiments.workspace import ExperimentalWorkspace
from research.orchestration.restricted_admission import restricted_workspace_versions


def workspace(source):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "candidate.py",
        "files": [{"path": "candidate.py", "kind": "source", "content": source}],
        "metric": "Correct cases", "baseline": "Fixed rule",
        "acceptance_criterion": "Beat the baseline", "representative_inputs": "Development cohort",
    }).manifest()


class RestrictedAdmissionTest(TestCase):
    def test_skips_general_programs_and_forged_versions(self):
        good = workspace("stock < 3")
        general = workspace("print(stock)")
        forged = workspace("stock < 5")
        forged["files"][0]["content"] = "stock < 4"
        self.assertEqual(restricted_workspace_versions(
            {"experimental_workspaces": [general, False, forged, good]}, ("stock",),
        ), (good["version_sha256"],))

    def test_rejects_duplicate_identities_and_requires_named_features(self):
        manifest = workspace("stock < 3")
        self.assertEqual(restricted_workspace_versions(
            {"experimental_workspaces": [manifest, manifest]}, ("stock",),
        ), ())
        self.assertEqual(restricted_workspace_versions({"experimental_workspaces": [manifest]}, ()), ())
