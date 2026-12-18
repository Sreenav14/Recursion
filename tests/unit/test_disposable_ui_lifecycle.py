"""An exited or never-started fixture retains an exact cleanup identity."""
import unittest

from tests.e2e.disposable_ui_lifecycle import require_exited_fixture


class TestExitedFixture(unittest.TestCase):
    def test_lost_readiness_mapping_is_not_a_cleanup_blocker(self):
        inputs = dict(created_id="a" * 64, nonce="b" * 32, image_id="sha256:" + "c" * 64)
        record = {
            "Id": inputs["created_id"], "Name": f"/recursion-a6-{inputs['nonce']}",
            "Image": inputs["image_id"], "Config": {"Labels": {"recursion.qa.a6": inputs["nonce"]}},
            "State": {"Status": "exited", "Running": False}, "NetworkSettings": {"Ports": None},
        }
        self.assertEqual(require_exited_fixture(record, **inputs), inputs["created_id"])
        for changed in (
            {"Id": "d" * 64}, {"Image": "sha256:" + "d" * 64}, {"Name": "/recursion-primary"},
            {"Config": {"Labels": {"recursion.qa.a6": inputs["nonce"], "com.docker.compose.project": "qa"}}},
            {"State": {"Status": "restarting", "Running": False}},
            {"State": {"Status": "exited", "Running": True}},
        ):
            with self.subTest(changed=changed), self.assertRaises(PermissionError):
                require_exited_fixture(record | changed, **inputs)
