"""Read-only Python enrollment planning and exact storage grants."""

import json
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from uuid import UUID, uuid4

from research.development.primary_profile import DATABASE, REGULAR_NEW_PROJECTS_SINCE, REGULAR_WORKSPACE
from research.development.python_commissioning import (
    active_commissioned_python_scopes, commissioned_python_scopes, discover_regular_python_projects,
    explicit_python_scopes, plan_regular_python_enrollment,
)
from research.development.python_project_storage import python_project_storage_policies
from research.kernel import Scope


class PythonProjectEnrollmentTests(TestCase):
    def setUp(self):
        self.workspace = UUID(REGULAR_WORKSPACE)
        self.first, self.second, self.retired = (
            Scope(workspace_id=self.workspace, project_id=uuid4()) for _ in range(3)
        )
        self.enrolled = {"RECURSION_ENABLE_PHASE1_PYTHON": "1", "RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON": "1",
                         "RECURSION_REGULAR_PYTHON_PROJECTS": json.dumps(
                             [str(self.first.project_id), str(self.retired.project_id)])}
        self.dsn = f"host=127.0.0.1 port=61863 dbname={DATABASE}"
        self.connect = Mock()

    def test_active_discovery_does_not_grant_enrollment(self):
        with patch("research.persistence.research_worker_scopes.active_project_scopes",
                   side_effect=lambda *args, **kwargs: iter((self.first, self.second))) as discovery:
            self.assertEqual(plan_regular_python_enrollment(self.connect, self.enrolled, dsn=self.dsn), (self.second,))
            self.assertEqual(active_commissioned_python_scopes(self.connect, self.enrolled, dsn=self.dsn), {self.first})
        for call in discovery.call_args_list:
            self.assertEqual(call.args, (self.connect, self.workspace))
            self.assertEqual(call.kwargs, {"created_since": REGULAR_NEW_PROJECTS_SINCE})
        self.connect.assert_not_called()

    def test_requires_explicit_primary_and_rejects_cross_workspace_discovery(self):
        discovery_fn = "research.persistence.research_worker_scopes.active_project_scopes"
        with patch(discovery_fn) as called:
            for bad in (self.dsn + " hostaddr=192.0.2.1", f"host=127.0.0.1 port=15432 dbname={DATABASE}",
                        f"host=127.0.0.1 port=61863 dbname={DATABASE} service=elsewhere"):
                with self.subTest(dsn=bad), self.assertRaises(PermissionError):
                    tuple(discover_regular_python_projects(self.connect, self.enrolled, dsn=bad))
            self.assertEqual(tuple(discover_regular_python_projects(self.connect, {}, dsn=self.dsn)), ())
            called.assert_not_called()
        foreign = Scope(workspace_id=uuid4(), project_id=uuid4())
        with patch(discovery_fn, return_value=iter((foreign,))), self.assertRaises(PermissionError):
            tuple(discover_regular_python_projects(self.connect, self.enrolled, dsn=self.dsn))

    def test_storage_policies_do_not_mix_projects_channels_or_private_cases(self):
        policies = python_project_storage_policies(self.first)
        self.assertEqual(set(policies), {"runner", "prediction", "cases"})
        rendered = json.dumps(policies)
        self.assertNotIn("s3:List", rendered)
        self.assertNotIn("s3:Delete", rendered)
        self.assertNotIn("holdout", rendered)
        self.assertNotIn(str(self.second.project_id), rendered)
        self.assertNotIn("ar-benchmarks", json.dumps(policies["runner"]))
        self.assertIn("/predictions/", json.dumps(policies["prediction"]))
        self.assertNotIn("/models/", json.dumps(policies["prediction"]))
        self.assertIn("research-development-cases", json.dumps(policies["cases"]))
        for role, policy in policies.items():
            for statement in policy["Statement"]:
                for resource in statement["Resource"]:
                    self.assertIn(f"/{self.workspace}/{self.first.project_id}/", resource)
                if role != "runner":
                    self.assertEqual(statement["Action"], ["s3:GetObjectVersion"])

    def test_exact_allowlist_is_not_readiness_and_active_check_uses_both_ids(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        key = f"{scope.workspace_id}/{scope.project_id}"
        config = {"RECURSION_ENABLE_PHASE1_PYTHON": "1", "RECURSION_PYTHON_PROJECT_SCOPES": key}
        self.assertEqual(explicit_python_scopes(config), {scope})
        self.assertEqual(commissioned_python_scopes(config, dsn=self.dsn), frozenset())
        for value in (str(scope.project_id), key + "," + key, key.upper(), key + ","):
            with self.subTest(value=value), self.assertRaises(ValueError):
                explicit_python_scopes(config | {"RECURSION_PYTHON_PROJECT_SCOPES": value})

        published = config | {"RECURSION_PYTHON_COMMISSIONED_PROJECT_SCOPES": json.dumps([key])}
        connect = MagicMock()
        cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(True,), (False,)]
        self.assertEqual(commissioned_python_scopes(published, dsn=self.dsn), {scope})
        self.assertEqual(active_commissioned_python_scopes(connect, published, dsn=self.dsn), {scope})
        self.assertEqual(active_commissioned_python_scopes(connect, published, dsn=self.dsn), frozenset())
        self.assertEqual(cursor.execute.call_args.args[1], (scope.workspace_id, scope.project_id))
