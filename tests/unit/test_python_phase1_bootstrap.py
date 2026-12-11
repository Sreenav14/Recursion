"""Feature advertisement requires installed independent review and revision gates."""

from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from research.api.bootstrap import _python_phase1_available


class PythonPhase1BootstrapTests(unittest.TestCase):
    env = {
        "RECURSION_ENABLE_REHEARSAL_LOCAL_OBJECTIVE_MODELS": "1",
        "RECURSION_ENABLE_PHASE1_PYTHON": "1",
    }
    local = SimpleNamespace(local_development=True)

    def test_default_configuration_does_not_connect(self):
        connect = MagicMock()
        self.assertFalse(_python_phase1_available({}, self.local, connect))
        self.assertFalse(_python_phase1_available(self.env, None, connect))
        connect.assert_not_called()

    def test_flag_does_not_bypass_missing_schema(self):
        connect = MagicMock()
        cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        for row in ((False,), None, (True,)):
            with self.subTest(row=row):
                cursor.fetchone.return_value = row
                self.assertEqual(_python_phase1_available(self.env, self.local, connect), row == (True,))
        connect.return_value.execute.assert_called_with("SET ROLE ar_control")
        signatures = cursor.execute.call_args.args[1][0]
        self.assertEqual(len(signatures), 3)
        self.assertTrue(any("next_reviewed_object_admission" in s for s in signatures))
        self.assertTrue(any("next_object_successor_review" in s for s in signatures))

    def test_connection_failure_disables_only_the_python_feature(self):
        connect = MagicMock(side_effect=OSError("backend unavailable"))
        with self.assertLogs(level="WARNING"):
            self.assertFalse(_python_phase1_available(self.env, self.local, connect))
