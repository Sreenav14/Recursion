from uuid import uuid4

from unittest import TestCase
from pydantic import ValidationError

from research.experiments.research_environment import ExecutionBudget, ResearchEnvironment
from research.experiments.workspace import ExperimentalWorkspace, WorkspaceFile
from research.experiments.workspace_ide import CandidateWorkspaceIDE, FileEdit, GuestCheckRequest, PatchRequest


class TestWorkspaceIDE(TestCase):
    def setUp(self):
        workspace = ExperimentalWorkspace(
            entrypoint="src/main.py",
            metric="accuracy", baseline="constant", acceptance_criterion="better", representative_inputs="integer rows",
            files=[
                WorkspaceFile(path="src/main.py", kind="source", content="def predict(x):\n    return x + 1\n"),
                WorkspaceFile(path="tests/test_main.py", kind="test", content="assert 1 != 2\n"),
                WorkspaceFile(path="data/opaque.json", kind="development_data", content='{"not_for_agent": true}'),
                WorkspaceFile(path="requirements.txt", kind="dependencies", content="not-visible"),
            ],
        )
        manifest = workspace.manifest()
        environment = ResearchEnvironment(uuid4(), uuid4(), "registry.example.org/python@sha256:" + "3" * 64,
                                          resources=ExecutionBudget(command_seconds=3))
        version = manifest["version_sha256"]
        self.fixture = CandidateWorkspaceIDE(manifest, expected_version=version, workspace_id=environment.workspace_id,
                                     project_id=environment.project_id), version, environment, workspace


    def test_reads_searches_only_pinned_source_and_development_tests(self):
        ide, version, _, _ = self.fixture
        page = ide.read(version=version, path="src/main.py", offset=4, length=7)
        assert page["content"] == "predict"
        assert page["next_offset"] == 11 and len(page["sha256"]) == 64
        assert ide.search(version=version, query="assert")["hits"][0]["path"] == "tests/test_main.py"
        assert ide.search(version=version, query="not_for_agent")["hits"] == []
        assert ide.search(version=version, query=".*")["hits"] == []
        for path in ("../src/main.py", "data/opaque.json", "requirements.txt", "SRC/main.py", "C:/secret.py"):
            with self.assertRaises(LookupError):
                ide.read(version=version, path=path)
        with self.assertRaises(PermissionError):
            ide.search(version="a" * 64, query="predict")
        with self.assertRaises(ValueError):
            ide.read(version=version, path="src/main.py", length=2049)


    def test_patch_uses_matching_file_and_revision_digests_and_keeps_non_source_private(self):
        ide, version, _, _ = self.fixture
        sha = ide.read(version=version, path="src/main.py")["sha256"]
        change = FileEdit(path="src/main.py", old_sha256=sha, content="def predict(x):\n    return x - 1\n")
        addition = FileEdit(path="src/helpers.py", old_sha256=None, kind="source", content="ZERO = 0\n")
        edited = ide.apply(PatchRequest(base_version_sha256=version, edits=(change, addition)))
        new_version = edited.agent_response["version_sha256"]
        manifest = edited.manifest_for_persistence
        assert new_version != version and manifest["parent_sha256"] == version
        assert ExperimentalWorkspace.verify_manifest(manifest, expected_version=new_version).files
        assert "-    return x + 1" in edited.agent_response["diff"]["text"]
        assert "+    return x - 1" in edited.agent_response["diff"]["text"]
        assert "not_for_agent" not in str(edited.agent_response)
        assert ide.read(version=version, path="src/main.py")["sha256"] == sha
        with self.assertRaises(PermissionError):
            ide.apply(PatchRequest(base_version_sha256=new_version, edits=(change,)))
        with self.assertRaisesRegex(ValueError, "digest changed"):
            ide.apply(PatchRequest(base_version_sha256=version, edits=(change.model_copy(update={"old_sha256": "f" * 64}),)))
        with self.assertRaisesRegex(ValueError, "Repeated"):
            ide.apply(PatchRequest(base_version_sha256=version, edits=(change, change)))


    def test_patch_revalidates_workspace_invariants_and_declines_unrelated_diff(self):
        ide, version, _, workspace = self.fixture
        sha = ide.read(version=version, path="src/main.py")["sha256"]
        for path in ("../evil.py", "C:/host.py", "requirements.txt"):
            with self.assertRaises(ValidationError):
                FileEdit(path=path, old_sha256=None, kind="source", content="pass")
        with self.assertRaisesRegex(ValueError, "entrypoint"):
            ide.apply(PatchRequest(base_version_sha256=version, edits=(
                FileEdit(path="src/main.py", old_sha256=sha, content=None),
            )))
        with self.assertRaisesRegex(ValueError, "unique"):
            ide.apply(PatchRequest(base_version_sha256=version, edits=(
                FileEdit(path="SRC/main.py", old_sha256=None, kind="source", content="pass"),
            )))
        unrelated = workspace.manifest(parent_sha256="4" * 64)
        with self.assertRaises(PermissionError):
            ide.diff(unrelated, expected_child_version=unrelated["version_sha256"])


    def test_guest_plans_are_typed_without_commands_and_reuse_approved_scope_and_caps(self):
        ide, version, environment, _ = self.fixture
        request = GuestCheckRequest(version_sha256=version, operation="python_development_tests")
        plan = ide.guest_plan(request, environment=environment, approved_environment_sha256=environment.environment_sha256)
        assert plan.paths == ("tests/test_main.py",)
        assert plan.resources is environment.resources and plan.resources.command_seconds == 3
        assert plan.image_digest == environment.image_digest
        assert plan.input_policy == "workspace_only"
        with self.assertRaises(PermissionError):
            ide.guest_plan(request, environment=environment, approved_environment_sha256="e" * 64)
        other = ResearchEnvironment(uuid4(), environment.project_id, environment.image_ref)
        with self.assertRaises(PermissionError):
            ide.guest_plan(request, environment=other, approved_environment_sha256=other.environment_sha256)
        with self.assertRaisesRegex(ValueError, "test files"):
            ide.guest_plan(GuestCheckRequest(version_sha256=version, operation="python_development_tests",
                                             paths=("src/main.py",)), environment=environment,
                           approved_environment_sha256=environment.environment_sha256)
        with self.assertRaises(LookupError):
            ide.guest_plan(GuestCheckRequest(version_sha256=version, operation="python_syntax",
                                             paths=("src/main.py", "data/opaque.json")), environment=environment,
                           approved_environment_sha256=environment.environment_sha256)
        with self.assertRaises(ValidationError):
            GuestCheckRequest(version_sha256=version, operation="python_syntax", command="unsupported")

    def test_search_and_diff_bound_their_output(self):
        _, _, environment, workspace = self.fixture
        many_hits = WorkspaceFile(path="src/long.py", kind="source", content="token " * 510 + "\n" + "token\n" * 350)
        original = workspace.model_copy(update={"files": [*workspace.files, many_hits]})
        manifest = original.manifest()
        version = manifest["version_sha256"]
        ide = CandidateWorkspaceIDE(manifest, expected_version=version, workspace_id=environment.workspace_id,
                                    project_id=environment.project_id)
        search = ide.search(version=version, query="token", limit=1)
        self.assertEqual(len(search["hits"]), 1)
        self.assertLessEqual(len(search["hits"][0]["snippet"]), 220)
        self.assertTrue(search["truncated"])
        old_sha = ide.read(version=version, path="src/long.py")["sha256"]
        patch = PatchRequest(base_version_sha256=version, edits=(
            FileEdit(path="src/long.py", old_sha256=old_sha, content="new = 1\n" * 650),
        ))
        diff = ide.apply(patch).agent_response["diff"]
        self.assertTrue(diff["truncated"])
        self.assertEqual(len(diff["text"]), 8192)
