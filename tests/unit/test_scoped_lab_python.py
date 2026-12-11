import unittest
from uuid import uuid4

from research.development.scoped_lab_python import commissioned_python_options, storage_request_allowed
from research.kernel import Scope


class ScopedLabPythonTests(unittest.TestCase):
    def test_credentials_are_optional_but_never_shared(self):
        w, p = uuid4(), uuid4()
        base = dict(workspace_id=w, connect=lambda: None)
        self.assertEqual(commissioned_python_options(**base, evaluating=False, environ={}), {})
        values = {"LAB_PHASE1_PROJECT_ID": str(p), "LAB_PHASE1_RUNNER_ACCESS_KEY": "runner",
                  "LAB_PHASE1_RUNNER_SECRET_KEY": "runner-secret"}
        opts = commissioned_python_options(**base, evaluating=False, environ=values)
        self.assertTrue(opts["object_eligible"](Scope(workspace_id=w, project_id=p)))
        with self.assertRaises(PermissionError):
            opts["object_store_for_scope"](Scope(workspace_id=w, project_id=uuid4()))
        with self.assertRaises(PermissionError):
            commissioned_python_options(**base, evaluating=True, environ=values)
        same = {"LAB_PHASE1_PROJECT_ID": str(p)}
        for role in ("CASES", "PREDICTION"):
            same["LAB_PHASE1_"+role+"_ACCESS_KEY"] = "shared"
            same["LAB_PHASE1_"+role+"_SECRET_KEY"] = "secret"
        with self.assertRaises(PermissionError):
            commissioned_python_options(**base, evaluating=True, environ=same)

    def test_exact_channels_and_version_are_required(self):
        s = Scope(workspace_id=uuid4(), project_id=uuid4())
        prefix = f"{s.workspace_id}/{s.project_id}/{uuid4()}"
        digest = "f"*64
        cases = dict(Bucket="ar-benchmarks", Key=f"research-development-cases/{prefix}/{digest}", VersionId="1")
        predictions = dict(Bucket="ar-artifacts", Key=f"research-results/{prefix}/predictions/{digest}", VersionId="1")
        feature = dict(Bucket="ar-sources", Key=f"research-features/{prefix}/{uuid4()}/{digest}", VersionId="1")
        self.assertTrue(storage_request_allowed("cases", s, "GetObject", cases))
        self.assertFalse(storage_request_allowed("runner", s, "GetObject", cases))
        self.assertFalse(storage_request_allowed("prediction", s, "GetObject", cases))
        self.assertTrue(storage_request_allowed("runner", s, "GetObject", feature))
        self.assertFalse(storage_request_allowed("runner", s, "PutObject", feature))
        self.assertTrue(storage_request_allowed("runner", s, "PutObject", predictions))
        self.assertTrue(storage_request_allowed("prediction", s, "GetObject", predictions))
        self.assertFalse(storage_request_allowed("prediction", s, "GetObject", predictions | {"VersionId": "null"}))
        self.assertFalse(storage_request_allowed("prediction", s, "GetObject",
            predictions | {"Key": predictions["Key"].replace("/predictions/", "/models/")}))
        self.assertFalse(storage_request_allowed("cases", s, "GetObject",
            cases | {"Bucket": "ar-holdout-queries"}))
        self.assertFalse(storage_request_allowed("runner", s, "PutObject", predictions | {"Key": predictions["Key"]+"\\n"}))



    def test_owner_baseline_channels_do_not_open_candidate_or_case_paths(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        prefix = f"{scope.workspace_id}/{scope.project_id}"
        handoff, digest, plan = "b" * 64, "a" * 64, uuid4()
        source = dict(Bucket="ar-artifacts", Key=f"{prefix}/manual/{digest}", VersionId="version-1")
        staged = dict(Bucket="ar-artifacts",
            Key=f"{prefix}/execution-manifests/{plan}/baseline-v1/{handoff}/execution_environment/{digest}.json",
            VersionId="version-2")
        self.assertTrue(storage_request_allowed("baseline-source", scope, "GetObject", source))
        self.assertTrue(storage_request_allowed("baseline-writer", scope, "PutObject", staged))
        self.assertTrue(storage_request_allowed("baseline-reader", scope, "GetObject", staged))
        self.assertFalse(storage_request_allowed("baseline-source", scope, "PutObject", source))
        self.assertFalse(storage_request_allowed("baseline-source", scope, "GetObject", source | {"VersionId": "null"}))
        self.assertFalse(storage_request_allowed("baseline-writer", scope, "PutObject", source))
        self.assertFalse(storage_request_allowed("baseline-reader", scope, "GetObject", staged | {"Bucket": "ar-benchmarks"}))
        self.assertFalse(storage_request_allowed("manifest-writer", scope, "PutObject", staged))
        self.assertFalse(storage_request_allowed("runner", scope, "GetObject", staged))



class SharedPythonRoleTests(unittest.TestCase):
    def test_two_projects_use_exact_role_credentials_and_no_cross_project_reads(self):
        import json
        from unittest.mock import Mock, patch
        from uuid import UUID, uuid4

        from research.development.primary_profile import DATABASE, REGULAR_WORKSPACE, REGULAR_NEW_PROJECTS_SINCE
        from research.development.scoped_lab_python import shared_python_options
        from research.kernel import Scope

        workspace = UUID(REGULAR_WORKSPACE)
        a, b, denied = [Scope(workspace_id=workspace, project_id=uuid4()) for _ in range(3)]
        keys = {str(scope.project_id): {"runner": [uuid4().hex, uuid4().hex]} for scope in (a,b)}
        env = {"RECURSION_ENABLE_PHASE1_PYTHON": "1", "RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON": "1",
               "RECURSION_REGULAR_PYTHON_PROJECTS": json.dumps(list(keys)),
               "RECURSION_PYTHON_ROLE_PROJECT_KEYS": json.dumps(keys)}
        dsn = f"host=127.0.0.1 port=61863 dbname={DATABASE}"
        connect = Mock()
        discovery = Mock()
        factory = Mock()
        factory.return_value.meta.endpoint_url = "http://127.0.0.1:19000"
        with patch("research.persistence.research_worker_scopes.active_project_scopes",
                   return_value=iter((a, denied, b))) as discover:
            options = shared_python_options(discover_connect=discovery, connect=connect, evaluating=False,
                                            environ=env, dsn=dsn, client_factory=factory)
            self.assertEqual(tuple(options["additional_python_scopes"]()), (a,b))
            discover.assert_called_once_with(discovery, workspace, created_since=REGULAR_NEW_PROJECTS_SINCE)
        options["object_store_for_scope"](a)
        options["object_store_for_scope"](b)
        with self.assertRaises(PermissionError):
            options["object_store_for_scope"](denied)
        self.assertEqual([call.args[1:] for call in factory.call_args_list],
                         [tuple(keys[str(scope.project_id)]["runner"]) for scope in (a,b)])
        with self.assertRaises(PermissionError):
            shared_python_options(discover_connect=discovery, connect=connect, evaluating=True, environ=env, dsn=dsn)
        reused = {str(scope.project_id): {"runner": ["same-account", uuid4().hex]} for scope in (a,b)}
        with self.assertRaises(PermissionError):
            shared_python_options(discover_connect=discovery, connect=connect, evaluating=False,
                environ={**env, "RECURSION_PYTHON_ROLE_PROJECT_KEYS": json.dumps(reused)}, dsn=dsn)


class DevelopmentImportTickTests(unittest.TestCase):
    def test_import_only_project_gets_an_exact_claim_without_execution_settings(self):
        import json
        from unittest.mock import MagicMock, Mock, patch
        from uuid import UUID

        from research.development.primary_profile import DATABASE, REGULAR_WORKSPACE
        from research.development.scoped_lab_python import development_import_tick

        workspace = UUID(REGULAR_WORKSPACE)
        scope = Scope(workspace_id=workspace, project_id=uuid4())
        other = Scope(workspace_id=workspace, project_id=uuid4())
        environ = {
            "RECURSION_ENABLE_NUMERIC_IMPORT": "1",
            "RECURSION_PYTHON_IMPORT_KEYS": json.dumps({
                str(scope.project_id): {"feature-import": ["f-key", "f-secret"], "case-import": ["c-key", "c-secret"]}
            }),
        }
        with (patch("research.persistence.research_worker_scopes.active_project_scopes", return_value=iter((other, scope))),
              patch("research.development.scoped_lab_python._scoped_store", side_effect=[Mock(), Mock()]) as stores,
              patch("research.persistence.worker_health.WorkerHealth") as health,
              patch("research.evaluation.private_import.process_queued_import", return_value=True) as claim):
            tick = development_import_tick(discover_connect=Mock(), importer_connect=MagicMock(),
                dsn=f"host=127.0.0.1 port=61863 dbname={DATABASE}", environ=environ)
            self.assertTrue(tick(None))
        self.assertEqual([call.args[:2] for call in stores.call_args_list],
                         [("feature-import", scope), ("case-import", scope)])
        self.assertEqual(claim.call_args.args[1], None)
        self.assertEqual(claim.call_args.kwargs["project_id"], scope.project_id)
        self.assertEqual(health.call_args.args[2], "numeric_import")
