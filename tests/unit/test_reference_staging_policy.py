from unittest import TestCase
from uuid import uuid4

from research.development.python_project_enrollment import python_project_grants
from research.development.reference_staging import configured_reference_scope, build_reference_staging_writer
from research.development.scoped_lab_python import storage_request_allowed
from research.kernel import Scope


class ReferenceStagingPolicyTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(str(uuid4()), str(uuid4()))

    def test_default_off_and_exact_scope(self):
        self.assertIsNone(build_reference_staging_writer({}, lambda *_: self.fail("opened client")))
        env = {"RECURSION_REFERENCE_STAGING_PROJECT_SCOPE": f"{self.scope.workspace_id}/{self.scope.project_id}"}
        self.assertEqual(configured_reference_scope(env), self.scope)
        with self.assertRaises(PermissionError):
            configured_reference_scope({key: value + ",other" for key, value in env.items()})

    def test_separate_minio_actions_and_no_default_staging(self):
        names = {grant.role for grant in python_project_grants(self.scope, explicit=True)}
        self.assertNotIn("reference-stage-writer", names)
        self.assertNotIn("reference-stage-reader", names)
        roles = {grant.role: grant for grant in python_project_grants(
            self.scope, explicit=True, reference_staging=True)}
        for role, action in (("reference-stage-writer", "s3:PutObject"),
                             ("reference-stage-reader", "s3:GetObjectVersion")):
            statement, = roles[role].statements
            self.assertEqual(statement, ((action,), f"arn:aws:s3:::ar-artifacts/"
                f"{self.scope.workspace_id}/{self.scope.project_id}/reference-workspaces/" + "?" * 64))

    def test_guard_denies_swapped_roles_and_invalid_requests(self):
        key = f"{self.scope.workspace_id}/{self.scope.project_id}/reference-workspaces/" + "a" * 64
        params = {"Bucket": "ar-artifacts", "Key": key}
        allow = lambda role, op, data: storage_request_allowed("reference-stage-" + role, self.scope, op, data)
        self.assertTrue(allow("writer", "PutObject", params))
        self.assertTrue(allow("reader", "GetObject", dict(params, VersionId="version-1")))
        self.assertFalse(allow("reader", "GetObject", params))
        self.assertFalse(allow("writer", "HeadObject", params))
        self.assertFalse(allow("reader", "PutObject", params))
        self.assertFalse(allow("writer", "PutObject", dict(params, Key=key + ".json")))
        self.assertFalse(allow("writer", "PutObject", dict(params, Key=key.replace(str(self.scope.project_id), str(uuid4())))))
        self.assertFalse(allow("reader", "GetObject", dict(params, Bucket="ar-benchmarks", VersionId="version-1")))


    def test_download_reader_defaults_to_deny_and_only_uses_exact_scope(self):
        import json
        from unittest.mock import patch
        from research.development.reference_staging import build_reference_download_reader
        from research.development.python_commissioning import import_scope_key
        from research.development.python_storage_startup import PythonStorageStartup

        key = import_scope_key(self.scope)
        peer = Scope.parse(str(self.scope.workspace_id), str(uuid4()))
        creds = {key: {"reference-stage-reader": ["reader", "test-only"],
                       "reference-stage-writer": ["writer", "test-only"]}}
        base = {"RECURSION_REFERENCE_STAGING_PROJECT_SCOPE": f"{self.scope.workspace_id}/{self.scope.project_id}"}
        default = PythonStorageStartup((), {}, _reference_staging_credentials=creds)
        opted = PythonStorageStartup((), {}, _reference_staging_credentials=creds,
                                   _deliver_reference_download_reader=True)
        default_env = base | default.worker_environment("api")
        self.assertNotIn("RECURSION_REFERENCE_DOWNLOAD_KEYS", default_env)
        self.assertNotIn("RECURSION_REFERENCE_DOWNLOAD_KEYS", opted.worker_environment("evaluation"))
        factory = lambda *_: self.fail("unexpected client")
        env = base | opted.worker_environment("api")
        with patch("research.development.scoped_lab_python._scoped_store") as store:
            self.assertIsNone(build_reference_download_reader(default_env, self.scope, factory))
            self.assertIsNone(build_reference_download_reader(env, peer, factory))
            mixed = env | {"RECURSION_REFERENCE_DOWNLOAD_KEYS": json.dumps({key: ["a", "b"], "another": ["c", "d"]})}
            self.assertIsNone(build_reference_download_reader(mixed, self.scope, factory))
            store.assert_not_called()
            self.assertIs(build_reference_download_reader(env, self.scope, factory), store.return_value)
            store.assert_called_once_with("reference-stage-reader", self.scope, ["reader", "test-only"], factory)
