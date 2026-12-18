"""Exercise refusal without touching the filesystem, a database or native services."""
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.e2e.isolated_ui_execution_preflight import bind_ui_only_fixture


class IsolatedUIExecutionPreflightTests(TestCase):
    def setUp(self):
        self.identity = dict(item={}, image_details="", facts={}, expected_system_identifier="123",
                             container_id="a" * 64, nonce="b" * 32, port=51000)
        self.config = dict(model_mode="offline", native_runtime_home=None, worker_roles=(),
                           checkpoint_mode="disabled", external_network=False)

    def test_ui_only_mode_still_requires_shared_disposable_identity(self):
        with self.assertRaises(PermissionError):
            bind_ui_only_fixture(**self.identity, execution_config=self.config)
        target = Mock()
        with patch("tests.e2e.isolated_ui_execution_preflight.bind_ready_fixture", return_value=target) as inspect:
            self.assertIs(bind_ui_only_fixture(
                **self.identity, execution_config=self.config), target)
        inspect.assert_called_once_with(**self.identity)

    def test_refuses_runtime_workers_paid_modes_and_implicit_or_inherited_settings(self):
        rejected = (
            {"model_mode": "local_development"}, {"model_mode": "fake"},
            {"native_runtime_home": "already-installed"}, {"worker_roles": ("execution",)},
            {"worker_roles": []}, {"checkpoint_mode": "postgres"}, {"external_network": True},
            {"external_network": 0}, {"unexpected_connection_setting": "external"},
        )
        with patch("tests.e2e.isolated_ui_execution_preflight.bind_ready_fixture") as inspect:
            for changes in rejected:
                with self.subTest(changes=changes), self.assertRaises(PermissionError):
                    bind_ui_only_fixture(**self.identity, execution_config=self.config | changes)
            for key in self.config:
                with self.subTest(missing=key), self.assertRaises(PermissionError):
                    bind_ui_only_fixture(**self.identity,
                        execution_config={k: v for k, v in self.config.items() if k != key})
        inspect.assert_not_called()
