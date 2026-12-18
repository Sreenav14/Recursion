"""Trusted one-shot IAM startup wiring without live services or credentials."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from research.development.primary_profile import REGULAR_WORKSPACE
from research.development.python_commissioning import import_scope_key
from research.development.python_storage_startup import (
    PythonStorageStartup, _compose_provision, prepare_python_storage_startup,
)
from research.kernel import Scope


class PythonStorageStartupTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.root = Path(temp)
        self.home = self.root / ".local" / "launcher"
        self.home.mkdir(parents=True)
        self.scope = Scope(workspace_id=UUID(REGULAR_WORKSPACE), project_id=uuid4())
        self.flags = {key: "1" for key in (
            "RECURSION_ENABLE_AUTOMATIC_PYTHON_ENROLLMENT", "RECURSION_ENABLE_PHASE1_PYTHON",
            "RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON", "RECURSION_ENABLE_EXECUTION_MANIFEST_PUBLICATION",
        )}
        self.provision = Mock()
        self.args = dict(root=self.root, owner_home=self.home, settings=Mock(), environ=self.flags, dsn="primary",
                         discover_connect=Mock(), approve_scope=Mock(return_value=True), provision=self.provision)

    def test_only_storage_init_on_selected_existing_loopback_service_is_used(self):
        with (patch("research.development.commands._run_compose",
                    side_effect=[SimpleNamespace(stdout="127.0.0.1:19000\n"), Mock()]) as compose,
              patch("research.development.python_storage_startup.subprocess.run",
                    return_value=SimpleNamespace(returncode=0)) as cached):
            _compose_provision(SimpleNamespace(compose_project="recursion-dev"), self.root,
                               [{"sample": "secret marker only"}])
        self.assertEqual(cached.call_args.args[0], ["docker", "image", "inspect", "recursion-dev-storage-init"])
        command = compose.call_args.args[2]
        self.assertEqual(command[:7], ["run", "--rm", "--no-deps", "--pull", "never", "-T", "--entrypoint"])
        self.assertIn("storage-init", command)
        self.assertIn("secret marker only", compose.call_args.kwargs["input_text"])
        self.assertNotIn("secret marker only", str(command))
        with patch("research.development.commands._run_compose", return_value=SimpleNamespace(stdout="0.0.0.0:19000")) as bad:
            with self.assertRaisesRegex(RuntimeError, "reconciliation failed closed"):
                _compose_provision(Mock(), self.root, [])
        self.assertEqual(bad.call_count, 1)

    def test_exact_new_profile_worker_slices_and_retry_without_rotation(self):
        project = str(self.scope.project_id)
        crypto = lambda payload, decrypt=False: payload[4:] if decrypt else b"test" + payload
        with (patch("research.development.python_storage_startup.discover_regular_python_projects", return_value=[self.scope]),
              patch("research.development.python_storage_startup._dpapi", side_effect=crypto)):
            ready = prepare_python_storage_startup(**self.args)
            again = prepare_python_storage_startup(**self.args)
        self.assertEqual(ready.projects, (project,))
        self.assertEqual(again.public_environment(), ready.public_environment())
        self.assertEqual(self.provision.call_count, 1)
        items = self.provision.call_args.args[2]
        self.assertEqual(len(items), 5)
        self.assertEqual(len({item["access_key"] for item in items}), 5)
        self.assertNotIn("RECURSION_PYTHON_ROLE_PROJECT_KEYS", ready.public_environment())
        self.assertNotIn("RECURSION_PYTHON_MANIFEST_KEYS", ready.public_environment())
        worker_roles = lambda name: set(json.loads(ready.worker_environment(name)["RECURSION_PYTHON_ROLE_PROJECT_KEYS"])[project])
        self.assertEqual(worker_roles("runner"), {"runner"})
        self.assertEqual(worker_roles("evaluation"), {"prediction", "cases"})
        self.assertNotIn("RECURSION_PYTHON_ROLE_PROJECT_KEYS", ready.worker_environment("research"))
        self.assertNotIn("RECURSION_PYTHON_MANIFEST_KEYS", ready.worker_environment("runner"))
        for lane in ("runner", "evaluation", "research"):
            self.assertEqual(again.worker_environment(lane), ready.worker_environment(lane))
        writer = json.loads(ready.worker_environment("evaluation")["RECURSION_PYTHON_MANIFEST_KEYS"])[project]
        reader = json.loads(ready.worker_environment("research")["RECURSION_PYTHON_MANIFEST_KEYS"])[project]
        self.assertNotEqual(writer, reader)
        self.assertNotIn(writer[1], repr(ready))
        self.assertEqual(ready.worker_environment("api"), {})
        with self.assertRaises(PermissionError):
            ready.worker_environment("unrecognized")

    def test_failed_or_ineligible_enrollment_never_publishes_credentials(self):
        with (patch("research.development.python_storage_startup.discover_regular_python_projects", return_value=[self.scope]),
              patch("research.development.python_storage_startup._dpapi", return_value=b"sealed")):
            denied = prepare_python_storage_startup(**dict(self.args, approve_scope=Mock(return_value=False)))
            self.assertEqual(denied.public_environment(), {})
            self.provision.assert_not_called()
            self.provision.side_effect = RuntimeError("raw sensitive text")
            with self.assertRaisesRegex(RuntimeError, "^Could not commission and deliver scoped Python storage identities$"):
                prepare_python_storage_startup(**self.args)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_existing_commissioning_lock_preserves_marker_and_prevents_iam(self):
        lock = self.home / "regular-python-projects.dpapi.lock"
        lock.write_bytes(b"4242")
        with patch("research.development.python_storage_startup.discover_regular_python_projects") as discover:
            with self.assertRaisesRegex(PermissionError, "storage-init helper have exited"):
                prepare_python_storage_startup(**self.args)
        discover.assert_not_called()
        self.provision.assert_not_called()
        self.assertEqual(lock.read_bytes(), b"4242")

    def test_disabled_automatic_mode_does_not_read_profile(self):
        with patch("research.development.python_storage_startup._load") as load:
            self.assertIsNone(prepare_python_storage_startup(**dict(self.args, environ={})))
        load.assert_not_called()

    def test_pre_run_baseline_storage_is_not_execution_enrollment(self):
        self.flags["RECURSION_ENABLE_NUMERIC_IMPORT"] = "1"
        crypto = lambda payload, decrypt=False: payload[4:] if decrypt else b"test" + payload
        args = dict(self.args, approve_scope=Mock(return_value=False), prepare_baseline_scope=Mock(return_value=True))
        with (patch("research.development.python_storage_startup.discover_regular_python_projects", return_value=[self.scope]),
              patch("research.development.python_storage_startup._dpapi", side_effect=crypto)):
            ready = prepare_python_storage_startup(**args)
            again = prepare_python_storage_startup(**args)
            denied = prepare_python_storage_startup(**dict(args, prepare_baseline_scope=Mock(return_value=False)))
        self.assertEqual(ready.projects, ())
        self.assertEqual(ready.public_environment(), {})
        self.assertIsNotNone(ready.owner_baseline_writer(self.scope))
        self.assertEqual(ready.owner_baseline_writer(self.scope), again.owner_baseline_writer(self.scope))
        self.assertIsNone(denied.owner_baseline_writer(self.scope))
        self.assertEqual(self.provision.call_count, 1)
        for lane in ("research", "evaluation", "runner"):
            self.assertNotIn("RECURSION_PYTHON_MANIFEST_KEYS", ready.worker_environment(lane))
            self.assertNotIn("RECURSION_PYTHON_ROLE_PROJECT_KEYS", ready.worker_environment(lane))
        self.assertEqual(len(self.provision.call_args.args[2]), 4)
        self.assertNotIn(ready.owner_baseline_writer(self.scope)[1], repr(ready))


    def test_development_import_breaks_the_storage_approval_cycle_without_execution_grants(self):
        project = str(self.scope.project_id)
        crypto = lambda payload, decrypt=False: payload[4:] if decrypt else b"test" + payload
        self.flags["RECURSION_ENABLE_NUMERIC_IMPORT"] = "1"
        with (patch("research.development.python_storage_startup.discover_regular_python_projects", return_value=[self.scope]),
              patch("research.development.python_storage_startup._dpapi", side_effect=crypto)):
            import_only = prepare_python_storage_startup(**dict(self.args, approve_scope=Mock(return_value=False)))
            ready = prepare_python_storage_startup(**self.args)
        variable = "RECURSION_PYTHON_IMPORT_KEYS"
        self.assertEqual(import_only.projects, ())
        for lane in ("runner", "research"):
            self.assertEqual(import_only.worker_environment(lane), {})
            self.assertNotIn(variable, ready.worker_environment(lane))
        self.assertEqual(import_only.public_environment(), {})
        self.assertNotIn(variable, ready.public_environment())
        imports = json.loads(import_only.worker_environment("evaluation")[variable])
        self.assertEqual(imports, json.loads(ready.worker_environment("evaluation")[variable]))
        self.assertEqual(set(imports[project]), {"feature-import", "case-import"})
        self.assertEqual([len(call.args[2]) for call in self.provision.call_args_list], [2, 5])
        policy = json.dumps([item["policy"] for item in self.provision.call_args_list[0].args[2]])
        self.assertIn(f"/{project}/", policy)
        self.assertNotIn("holdout", policy)
        self.assertNotIn("s3:Delete", policy)
        self.assertNotIn("s3:List", policy)

    def test_new_workspace_import_is_shared_but_execution_requires_exact_scope_and_approval(self):
        workspace = uuid4()
        selected = Scope(workspace_id=workspace, project_id=uuid4())
        sibling = Scope(workspace_id=workspace, project_id=uuid4())
        unrelated = Scope(workspace_id=uuid4(), project_id=uuid4())
        selected_key, sibling_key, unrelated_key = map(import_scope_key, (selected, sibling, unrelated))
        flags = self.flags | {
            "RECURSION_ENABLE_NUMERIC_IMPORT": "1",
            "RECURSION_NUMERIC_IMPORT_WORKSPACES": str(workspace),
            "RECURSION_PYTHON_PROJECT_SCOPES": selected_key,
        }
        crypto = lambda payload, decrypt=False: payload[4:] if decrypt else b"test" + payload
        approved = Mock(return_value=False)
        args = self.args | {"environ": flags, "approve_scope": approved}

        def discover(_connect, workspace_id, **_):
            if workspace_id == workspace:
                return (selected, sibling)
            if workspace_id == unrelated.workspace_id:
                raise AssertionError("Unrelated workspace must not be queried")
            return ()

        with (patch("research.development.python_storage_startup.active_exact_python_scopes",
                    return_value=frozenset({selected})),
              patch("research.development.python_commissioning._require_regular_primary_dsn"),
              patch("research.persistence.research_worker_scopes.active_project_scopes", side_effect=discover),
              patch("research.development.python_storage_startup._dpapi", side_effect=crypto)):
            pending = prepare_python_storage_startup(**args)
            approved.return_value = True
            ready = prepare_python_storage_startup(**args)

        imports = json.loads(pending.worker_environment("evaluation")["RECURSION_PYTHON_IMPORT_KEYS"])
        self.assertEqual(set(imports), {selected_key, sibling_key})
        self.assertNotIn(unrelated_key, imports)
        self.assertEqual({role for lanes in imports.values() for role in lanes}, {"feature-import", "case-import"})
        self.assertEqual(len({pair[0] for lanes in imports.values() for pair in lanes.values()}), 4)
        self.assertEqual(pending.worker_environment("runner"), {})
        self.assertEqual(ready.commissioned_scopes, (selected_key,))
        for lane, roles in (("runner", {"runner"}), ("evaluation", {"prediction", "cases"})):
            credentials = json.loads(ready.worker_environment(lane)["RECURSION_PYTHON_ROLE_PROJECT_KEYS"])
            self.assertEqual(set(credentials), {selected_key})
            self.assertEqual(set(credentials[selected_key]), roles)
            self.assertTrue(all(pair not in imports[selected_key].values()
                                for pair in credentials[selected_key].values()))
        self.assertEqual(json.loads(ready.worker_environment("evaluation")["RECURSION_PYTHON_IMPORT_KEYS"]), imports)
        self.assertEqual([call.args for call in approved.call_args_list], [(selected,), (selected,)])

    def test_exact_external_scope_has_separate_review_and_execution_credentials(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        key = import_scope_key(scope)
        flags = self.flags | {"RECURSION_PYTHON_PROJECT_SCOPES": key, "RECURSION_ENABLE_NUMERIC_IMPORT": "1"}
        flags.pop("RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON")
        args = dict(self.args, environ=flags, approve_scope=Mock(return_value=False),
                    prepare_baseline_scope=Mock(return_value=False))
        crypto = lambda payload, decrypt=False: payload[4:] if decrypt else b"test" + payload
        with (patch("research.development.python_storage_startup.active_exact_python_scopes",
                    return_value=frozenset((scope,))) as active,
              patch("research.development.python_storage_startup._dpapi", side_effect=crypto)):
            before_plan = prepare_python_storage_startup(**args)
            review = prepare_python_storage_startup(**dict(args, prepare_baseline_scope=Mock(return_value=True)))
            ready = prepare_python_storage_startup(**dict(args, approve_scope=Mock(return_value=True)))
            active.return_value = frozenset()
            archived = prepare_python_storage_startup(**args)

        self.assertEqual(before_plan.public_environment(), {})
        self.assertEqual(before_plan.worker_environment("runner"), {})
        self.assertEqual(before_plan.worker_environment("evaluation"), {})
        self.assertIsNone(before_plan.owner_baseline_writer(scope))
        self.assertIsNotNone(review.owner_baseline_writer(scope))
        self.assertEqual(review.review_cases(scope), before_plan.review_cases(scope))
        self.assertEqual(review.review_features(scope), before_plan.review_features(scope))
        self.assertEqual(json.loads(review.worker_environment("api")["RECURSION_PYTHON_REVIEW_FEATURE_KEYS"]),
                         {key: list(review.review_features(scope))})
        self.assertEqual(ready.projects, ())
        self.assertEqual(ready.commissioned_scopes, (key,))
        self.assertEqual(set(json.loads(ready.worker_environment("runner")["RECURSION_PYTHON_ROLE_PROJECT_KEYS"])[key]),
                         {"runner"})
        self.assertEqual(set(json.loads(ready.worker_environment("evaluation")["RECURSION_PYTHON_ROLE_PROJECT_KEYS"])[key]),
                         {"prediction", "cases"})
        self.assertNotIn("RECURSION_PYTHON_IMPORT_KEYS", ready.worker_environment("evaluation"))
        self.assertEqual(archived.worker_environment("api"), {})
        self.assertIsNone(archived.review_cases(scope))
        self.assertEqual([len(call.args[2]) for call in self.provision.call_args_list], [2, 1, 4])
        writer = self.provision.call_args_list[1].args[2][0]["policy"]["Statement"][0]
        self.assertEqual(writer["Resource"], [f"arn:aws:s3:::ar-artifacts/{key}/execution-manifests/*/baseline-v1/*"])
