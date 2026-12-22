import unittest

from tests.e2e.disposable_ui_private_network import validate_private_network


class TestPrivateNetwork(unittest.TestCase):
    def test_accepts_only_exact_internal_network_and_expected_peer(self):
        nonce, network_id, container_id = "a" * 32, "b" * 64, "c" * 64
        name = f"recursion-a6-net-{nonce}"
        item = {"Name": name, "Id": network_id, "Internal": True, "Scope": "local",
                "Driver": "bridge", "Ingress": False, "EnableIPv6": False,
                "Labels": {"recursion.qa.a6": nonce}, "Containers": {container_id: {}}}
        args = {"network_id": network_id, "nonce": nonce, "container_id": container_id}
        self.assertEqual(validate_private_network(item, **args), name)
        for update in ({"Name": "bridge"}, {"Internal": False}, {"EnableIPv6": True},
                       {"Containers": {container_id: {}, "d" * 64: {}}},
                       {"Containers": {}}, {"Labels": {}}):
            with self.subTest(update=update), self.assertRaises(PermissionError):
                validate_private_network(item | update, **args)
