"""Process inspection failures must not discard the live owner's records."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from research.development import commands


class SupervisorStateGuardTests(TestCase):
    def test_read_or_conflicting_start_preserves_unobservable_processes(self):
        settings = SimpleNamespace(api_port=18000, web_port=5175, compose_project="recursion-dev")
        records = {"api": SimpleNamespace(pid=123)}
        with (
            patch.object(commands, "load_dev_settings", return_value=settings),
            patch.object(commands, "load_supervisor_state", return_value=records),
            patch.object(commands, "save_supervisor_state") as save,
            patch.object(commands, "is_owned_process_alive", return_value=(False, "stopped")),
            patch.object(commands, "is_port_listening", return_value=True),
            patch.object(commands, "compose_ps_status", return_value={}),
            patch.object(commands, "probe_http_status", return_value=200),
            patch.object(commands, "probe_http_json", side_effect=[(200, {}), (200, {"openapi": "3.1.0"})]),
            patch("research.development.primary_profile.selected", return_value=False),
            patch.object(commands, "check_alembic_schema", return_value=("head", "head", None)),
        ):
            with patch("builtins.print") as output:
                self.assertEqual(commands.cmd_status(None), 0)
                output.assert_any_call(
                    "API contract: live OpenAPI differs from the checkout. Check which version the server is running."
                )
            self.assertEqual(commands.cmd_up(SimpleNamespace(no_infra=False)), 1)
            save.assert_not_called()
