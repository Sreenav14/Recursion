from dataclasses import FrozenInstanceError
import json
from unittest import TestCase

from tests.e2e import disposable_ui_identity as guard
from tests.e2e.disposable_object_boundary import LABEL


class DisposableUIIdentityTest(TestCase):
    identity = "a" * 64
    nonce = "b" * 32
    image = "sha256:" + "c" * 64
    port = 57842
    system = "7812345678901234567"

    def item(self):
        bindings = {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(self.port)}]}
        return {
            "Id": self.identity, "Name": f"/recursion-a6-{self.nonce}", "Image": self.image,
            "State": {"Running": True}, "Config": {"Labels": {LABEL: self.nonce}},
            "HostConfig": {"NetworkMode": "bridge", "PortBindings": bindings,
                           "Memory": 512 * 1024**2, "Tmpfs": {"/var/lib/postgresql/data": "rw,size=384m"}},
            "NetworkSettings": {"Ports": bindings, "Networks": {"bridge": {}}},
        }

    def ready(self):
        return {"system_identifier": self.system, "database": "recursion_a6_fixture", "server_version_num": 170011,
                "has_app_schema": True, "has_migration_schema": True, "head": "0113_registered_cancel",
                "runtime_owner": "recursion_migrator", "owner_superuser": False, "owner_bypass_rls": False}

    def test_exact_loopback_host_binding_is_frozen_and_nonsecret_not_an_egress_check(self):
        details = self.image + "|" + json.dumps([guard.APPROVED_REPO])
        bound = guard.bind_ready_fixture(
            item=self.item(), image_details=details, facts=self.ready(), expected_system_identifier=self.system,
            container_id=self.identity, nonce=self.nonce, port=self.port,
        )
        self.assertEqual((bound.port, bound.database, bound.system_identifier),
                         (self.port, "recursion_a6_fixture", self.system))
        with self.assertRaises(FrozenInstanceError):
            bound.port = 5432
        self.assertFalse(hasattr(bound, "dsn"))
        with self.assertRaises(PermissionError):
            guard.cached_config_image_id(self.image + '|["postgres:latest"]')

    def test_protected_port_parsing_and_existing_bindings_are_denied(self):
        for value in (True, "57842", 5432, 54293, 25432, 15432, 5175, 18000, self.port, 65536):
            with self.subTest(value=value), self.assertRaises(PermissionError):
                guard.validate_requested_port(value, {self.port})
        self.assertEqual(guard.validate_requested_port(self.port, {54293}), self.port)

    def test_three_separate_ports_must_be_free_and_not_protected(self):
        self.assertEqual(guard.validate_ui_ports(database=57842, api=57843, web=57844, occupied_ports={54293}),
                         (57842, 57843, 57844))
        for api, web, occupied in ((57842, 57844, set()), (18000, 57844, set()), (57843, 57844, {57844})):
            with self.subTest(api=api, web=web, occupied=occupied), self.assertRaises(PermissionError):
                guard.validate_ui_ports(database=57842, api=api, web=web, occupied_ports=occupied)

    def test_rejects_pgdata_overrides_without_disclosing_environment(self):
        for pgdata in (
            ["PGDATA=/var/lib/postgresql/persistent-private"],
            ["PGDATA=/var/lib/postgresql/data", "PGDATA=/private"],
            ["PGDATA"],
        ):
            item = self.item()
            item["Config"]["Env"] = [*pgdata, "POSTGRES_PASSWORD=never-disclose"]
            with self.subTest(n=len(pgdata)), self.assertRaises(PermissionError) as raised:
                guard.validate_ui_target(item, container_id=self.identity, nonce=self.nonce,
                                         image_id=self.image, port=self.port)
            self.assertEqual(str(raised.exception), "Disposable PostgreSQL data must remain on tmpfs.")
        good = self.item()
        good["Config"]["Env"] = ["PGDATA=/var/lib/postgresql/data", "POSTGRES_PASSWORD=never-disclose"]
        guard.validate_ui_target(good, container_id=self.identity, nonce=self.nonce,
                                 image_id=self.image, port=self.port)

    def test_wrong_or_ambiguous_live_bindings_can_never_supply_identity(self):
        for edits in (
            {"Name": "/recursion-db-rehearsal-071-087"}, {"Name": "/recursion-acceptance-072"},
            {"Config": {"Labels": {LABEL: self.nonce, "com.docker.compose.project": "production"}}},
            {"Image": "sha256:" + "d" * 64}, {"Id": "d" * 64}, {"Mounts": [{"Type": "bind"}]},
            {"HostConfig": self.item()["HostConfig"] | {"NetworkMode": "none"}},
            {"HostConfig": self.item()["HostConfig"] | {"PublishAllPorts": True}},
            {"NetworkSettings": self.item()["NetworkSettings"] | {"Networks": {"bridge": {}, "extra": {}}}},
        ):
            with self.subTest(edits=edits), self.assertRaises(PermissionError):
                guard.validate_ui_target(self.item() | edits, container_id=self.identity,
                                         nonce=self.nonce, image_id=self.image, port=self.port)
        for ip, port in (("0.0.0.0", self.port), ("::1", self.port), ("127.0.0.1", self.port + 1)):
            item = self.item()
            item["NetworkSettings"]["Ports"] = {"5432/tcp": [{"HostIp": ip, "HostPort": str(port)}]}
            with self.subTest(ip=ip, port=port), self.assertRaises(PermissionError):
                guard.validate_ui_target(item, container_id=self.identity, nonce=self.nonce,
                                         image_id=self.image, port=self.port)

    def test_missing_effective_binding_is_distinct_from_config_and_redacts_metadata(self):
        item = self.item()
        network_id = "d" * 64
        name = f"recursion-a6-net-{self.nonce}"
        private = {"Id": network_id, "Name": name, "Internal": True, "Ingress": False,
                   "EnableIPv6": False, "Driver": "bridge", "Scope": "local",
                   "Labels": {LABEL: self.nonce}, "Containers": {self.identity: {}}}
        item["HostConfig"]["NetworkMode"] = network_id
        item["NetworkSettings"]["Networks"] = {name: {"NetworkID": network_id}}
        args = dict(container_id=self.identity, nonce=self.nonce, image_id=self.image,
                    port=self.port, private_network=private, network_id=network_id)
        guard.validate_ui_target(item, **args)

        item["NetworkSettings"]["Ports"] = {"5432/tcp": None}
        item["Config"]["Env"] = ["POSTGRES_PASSWORD=never-disclose"]
        with self.assertRaises(PermissionError) as failure:
            guard.validate_ui_target(item, **args)
        self.assertEqual(str(failure.exception),
                         "Expected only the exact disposable loopback binding: effective_port_binding")

    def test_only_empty_or_exact_restricted_schema_can_pass(self):
        facts = self.ready()
        empty = facts | {"has_app_schema": False, "has_migration_schema": False,
                         "head": None, "runtime_owner": None}
        self.assertEqual(guard.validate_fixture_schema(empty, expected_system_identifier=self.system), "empty")
        for changes in (
            {"system_identifier": "123"}, {"database": "recursion"}, {"server_version_num": 160011},
            {"has_app_schema": False}, {"head": "0087_pilot_signed_approval"},
            {"runtime_owner": "recursion_admin"}, {"owner_superuser": True}, {"owner_bypass_rls": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(PermissionError):
                guard.validate_fixture_schema(facts | changes, expected_system_identifier=self.system)