import unittest

from tests.e2e.disposable_ui_relay import relay_command


class TestDisposableRelay(unittest.TestCase):
    def test_relay_accepts_only_full_id_and_fixed_local_target(self):
        exact = "a" * 64
        self.assertEqual(relay_command(exact), (
            "docker", "--context", "desktop-linux", "exec", "-i", "--user", "postgres",
            exact, "/bin/busybox", "nc", "-w", "5", "127.0.0.1", "5432",
        ))
        for bad in ("recursion-db-rehearsal-071-087", "-t", "a" * 12, exact + " ", None):
            with self.assertRaises(PermissionError):
                relay_command(bad)
