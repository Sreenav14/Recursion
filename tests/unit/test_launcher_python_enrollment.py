"""Offline checks of trusted-launcher MinIO enrollment handoff."""
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from research.development.primary_profile import REGULAR_WORKSPACE
from research.development.python_project_enrollment import enroll_regular_python_projects, python_project_grants
from research.kernel import Scope


class LauncherPythonEnrollmentTests(TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=UUID(REGULAR_WORKSPACE), project_id=uuid4())
        self.flags = {key: "1" for key in (
            "RECURSION_ENABLE_AUTOMATIC_PYTHON_ENROLLMENT", "RECURSION_ENABLE_PHASE1_PYTHON",
            "RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON",
        )}

    def test_recipient_lanes_keep_cases_off_execution(self):
        runner, predictions, cases = python_project_grants(self.scope)
        self.assertEqual((runner.recipient, predictions.recipient, cases.recipient),
                         ("execution", "independent_evaluator", "independent_evaluator"))
        self.assertEqual((runner.role, predictions.role, cases.role), ("runner", "prediction", "cases"))
        self.assertNotIn("ar-benchmarks", str(runner.policy()))
        self.assertNotIn("ar-benchmarks", str(predictions.policy()))
        self.assertNotIn("/models/", str(predictions.policy()))
        self.assertIn("research-development-cases/", str(cases.policy()))
        self.assertNotIn("holdout", str(cases.policy()))

    def test_disabled_or_no_trusted_adapter_never_discovers(self):
        with patch("research.development.python_project_enrollment.plan_regular_python_enrollment") as discover:
            self.assertEqual(enroll_regular_python_projects(Mock(), self.flags, dsn="not read"), ())
            for flag in self.flags:
                flags = dict(self.flags, **{flag: "0"})
                self.assertEqual(enroll_regular_python_projects(Mock(), flags, dsn="not read", enroll=Mock()), ())
        discover.assert_not_called()

    def test_only_confirmed_credential_free_delivery_is_reported_and_poll_is_bounded(self):
        projects = [Scope(workspace_id=self.scope.workspace_id, project_id=uuid4()) for _ in range(7)]
        broker = Mock(side_effect=[True, RuntimeError("redact backend secret"), False, {"runner": "never return"}])
        with patch("research.development.python_project_enrollment.plan_regular_python_enrollment",
                   return_value=projects) as discover:
            result = enroll_regular_python_projects(Mock(), self.flags, dsn="primary scope", enroll=broker)
        self.assertEqual(result, (projects[0],))
        self.assertEqual(broker.call_count, 4)
        self.assertEqual(broker.call_args_list[0].args, (projects[0], python_project_grants(projects[0])))
        self.assertEqual(discover.call_args.kwargs["dsn"], "primary scope")

    def test_unexpected_discovered_workspace_is_not_provisioned(self):
        broker = Mock()
        with patch("research.development.python_project_enrollment.plan_regular_python_enrollment",
                   return_value=(Scope(workspace_id=uuid4(), project_id=uuid4()),)):
            with self.assertRaises(PermissionError):
                enroll_regular_python_projects(Mock(), self.flags, dsn="primary", enroll=broker)
        broker.assert_not_called()
