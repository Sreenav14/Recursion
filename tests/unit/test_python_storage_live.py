"""Hot owner generation reload, with only synthetic isolated credential strings."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from research.development.primary_profile import DATABASE, REGULAR_WORKSPACE
from research.development.python_commissioning import active_commissioned_python_scopes
from research.development.python_storage_live import (
    hot_python_role_environment, public_hot_python_projects, public_hot_python_scopes, publish_owner_python_roles,
)
from research.development.python_storage_startup import PythonStorageStartup, _publish
from research.development.scoped_lab_python import manifest_store_resolver, shared_python_options
from research.kernel import Scope


class PythonHotStorageTests(TestCase):
    def setUp(self):
        if os.name != "nt":
            # Simulate opaque owner and lane-bound handles. Windows exercises real DPAPI.
            packets = {}

            def seal(data, key=None, *, decrypt=False):
                if decrypt:
                    if (key, data) not in packets:
                        raise PermissionError("Unknown test envelope")
                    return packets[key, data]
                handle = uuid4().bytes
                packets[key, handle] = data
                return handle

            for function in ("_dpapi", "_crypt"):
                self.enterContext(patch("research.development.python_storage_live." + function, seal))
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.scope = Scope(workspace_id=UUID(REGULAR_WORKSPACE), project_id=uuid4())
        self.project = str(self.scope.project_id)
        roles = ("runner", "prediction", "cases", "manifest-reader", "manifest-writer")
        self.roles = {key: ["test-user-" + key, "test-key-" + key] for key in roles}
        self.empty = PythonStorageStartup((), {})
        self.ready = PythonStorageStartup((self.project,), {self.project: self.roles})

    def test_role_envelope_reloads_without_leaking_lane_secrets(self):
        public, workers = publish_owner_python_roles(self.home, self.empty, _publish)
        self.assertEqual(public_hot_python_projects(public), ())
        self.assertEqual(hot_python_role_environment(workers["evaluation"], "evaluation"), {})
        next_public, next_workers = publish_owner_python_roles(self.home, self.ready, _publish)
        self.assertEqual((next_public, next_workers), (public, workers))
        self.assertEqual(public_hot_python_projects(public), (self.project,))
        self.assertEqual(hot_python_role_environment(public, "evaluation"), {})
        for lane in ("runner", "research"):
            self.assertEqual(hot_python_role_environment(workers[lane], "evaluation"), {})
        evaluation = hot_python_role_environment(workers["evaluation"], "evaluation")
        self.assertEqual(set(json.loads(evaluation["RECURSION_PYTHON_ROLE_PROJECT_KEYS"])[self.project]),
                         {"prediction", "cases"})
        self.assertNotIn(self.roles["runner"][1], str(evaluation))
        self.assertNotIn(self.roles["manifest-reader"][1], str(evaluation))
        data = Path(public["RECURSION_PYTHON_HOT_STORAGE_FILE"]).read_text()
        self.assertNotIn("test-user-", data)
        self.assertNotIn("test-key-", data)
        publish_owner_python_roles(self.home, self.empty, _publish)
        self.assertEqual(public_hot_python_projects(public), ())
        self.assertEqual(hot_python_role_environment(workers["evaluation"], "evaluation"), {})

    def test_live_pollers_observe_new_scope_without_rebuild(self):
        _, workers = publish_owner_python_roles(self.home, self.empty, _publish)
        connect = Mock()
        dsn = f"host=127.0.0.1 port=61900 dbname={DATABASE}"
        client = Mock()
        with (patch("research.persistence.research_worker_scopes.active_project_scopes",
                    side_effect=lambda *_args, **_kwargs: iter((self.scope,))),
              patch("research.development.scoped_lab_python._scoped_store", return_value=client) as store):
            opts = shared_python_options(discover_connect=connect, connect=connect, evaluating=False,
                                         environ=workers["runner"], dsn=dsn)
            resolver = manifest_store_resolver(workers["research"], role="manifest-reader")
            self.assertEqual(tuple(opts["additional_python_scopes"]()), ())
            self.assertIsNone(resolver(self.scope))
            publish_owner_python_roles(self.home, self.ready, _publish)
            self.assertEqual(tuple(opts["additional_python_scopes"]()), (self.scope,))
            self.assertIs(opts["object_store_for_scope"](self.scope), client)
            self.assertEqual(store.call_args.args[:3], ("runner", self.scope, self.roles["runner"]))
            self.assertIs(resolver(self.scope), client)
            self.assertEqual(store.call_args.args[:3], ("manifest-reader", self.scope, self.roles["manifest-reader"]))
            publish_owner_python_roles(self.home, self.empty, _publish)
            self.assertEqual(tuple(opts["additional_python_scopes"]()), ())
            self.assertIsNone(resolver(self.scope))
            with self.assertRaises(PermissionError):
                opts["object_store_for_scope"](self.scope)

    def test_generation_expires_if_owner_supervisor_disappears(self):
        with patch("research.development.python_storage_live.time", return_value=1000):
            public, workers = publish_owner_python_roles(self.home, self.ready, _publish)
            self.assertTrue(hot_python_role_environment(workers["evaluation"], "evaluation"))
        with patch("research.development.python_storage_live.time", return_value=1061):
            self.assertEqual(public_hot_python_projects(public), ())
            self.assertEqual(hot_python_role_environment(workers["evaluation"], "evaluation"), {})

    def test_public_control_scope_revalidates_active_project_and_has_no_stale_fallback(self):
        public, _ = publish_owner_python_roles(self.home, self.ready, _publish)
        dsn = f"host=127.0.0.1 port=61900 dbname={DATABASE}"
        configured_legacy = {"RECURSION_ENABLE_PHASE1_PYTHON": "1",
                             "RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON": "1",
                             "RECURSION_REGULAR_PYTHON_PROJECTS": json.dumps([self.project])}
        with patch("research.persistence.research_worker_scopes.active_project_scopes",
                   side_effect=lambda *_a, **_kw: iter((self.scope,))) as scopes:
            observed = active_commissioned_python_scopes(Mock(), public | configured_legacy, dsn=dsn)
            self.assertEqual(observed, frozenset((self.scope,)))
            publish_owner_python_roles(self.home, self.empty, _publish)
            self.assertEqual(active_commissioned_python_scopes(Mock(), public | configured_legacy, dsn=dsn),
                             frozenset())
        self.assertEqual(scopes.call_count, 1)

    def test_hot_import_only_scope_is_not_published_as_execution_ready(self):
        imports = {self.project: {role: [role + "-key", role + "-secret"]
                                 for role in ("feature-import", "case-import")}}
        import_only = PythonStorageStartup((), {}, _import_credentials=imports)
        public, workers = publish_owner_python_roles(self.home, import_only, _publish)
        self.assertEqual(public_hot_python_projects(public), ())
        for lane in ("runner", "research"):
            self.assertFalse(hot_python_role_environment(workers[lane], lane))
        self.assertEqual(hot_python_role_environment(public, "evaluation"), {})
        data = hot_python_role_environment(workers["evaluation"], "evaluation")
        self.assertEqual(json.loads(data["RECURSION_PYTHON_IMPORT_KEYS"]), imports)
        self.assertNotIn("RECURSION_PYTHON_ROLE_PROJECT_KEYS", data)
        publish_owner_python_roles(self.home, self.empty, _publish)
        self.assertEqual(hot_python_role_environment(workers["evaluation"], "evaluation"), {})

    def test_exact_scope_metadata_and_api_feature_slice_are_independent_of_execution(self):
        exact = Scope(workspace_id=uuid4(), project_id=uuid4())
        key = f"{exact.workspace_id}/{exact.project_id}"
        features = {key: ["feature-user", "feature-secret"]}
        before = PythonStorageStartup((), {}, _review_feature_credentials=features)
        public, workers = publish_owner_python_roles(self.home, before, _publish)
        self.assertEqual(public_hot_python_scopes(public), ())
        self.assertEqual(json.loads(hot_python_role_environment(workers["api"], "api")[
            "RECURSION_PYTHON_REVIEW_FEATURE_KEYS"]), features)
        self.assertEqual(hot_python_role_environment(workers["api"], "runner"), {})
        self.assertEqual(hot_python_role_environment(workers["runner"], "api"), {})

        ready = PythonStorageStartup((), {key: self.roles}, _review_feature_credentials=features,
                                     commissioned_scopes=(key,))
        publish_owner_python_roles(self.home, ready, _publish)
        self.assertEqual(public_hot_python_projects(public), ())
        self.assertEqual(public_hot_python_scopes(public), (key,))
        exact_env = hot_python_role_environment(workers["evaluation"], "evaluation")
        self.assertEqual(json.loads(exact_env["RECURSION_PYTHON_COMMISSIONED_PROJECT_SCOPES"]), [key])
        self.assertNotIn("feature-secret", str(exact_env))
        self.assertNotIn("test-key-", str(hot_python_role_environment(workers["api"], "api")))
        publish_owner_python_roles(self.home, self.empty, _publish)
        self.assertEqual(public_hot_python_scopes(public), ())
        self.assertEqual(hot_python_role_environment(workers["api"], "api"), {})
