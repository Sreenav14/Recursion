"""Command-order and isolation checks for an explicitly provisioned scratch DB."""
import json
from unittest import TestCase
from unittest.mock import Mock

from tests.e2e import disposable_object_boundary as fixture


class DisposableObjectBoundaryTest(TestCase):
    container = "a" * 64
    nonce = "b" * 32
    image_id = "sha256:" + "c" * 64

    def image(self, aliases=None):
        return f"{self.image_id}|{json.dumps(aliases if aliases is not None else [fixture.APPROVED_REPO])}"

    def inspect(self):
        return {"Id": self.container, "Name": f"/recursion-a6-{self.nonce}", "Image": self.image_id,
                "State": {"Running": True}, "Config": {"Labels": {fixture.LABEL: self.nonce}},
                "HostConfig": {"NetworkMode": "none", "Memory": 512 * 1024**2,
                               "Tmpfs": {"/var/lib/postgresql/data": "rw,size=384m"}}}

    def test_refuses_primary_legacy_shared_port_and_non_ephemeral_targets_before_exec(self):
        for changes in (
            {"Name": "/recursion-db-rehearsal-071-087"},
            {"Name": "/recursion-acceptance-072"},
            {"HostConfig": self.inspect()["HostConfig"] | {"PortBindings": {"5432/tcp": [{}]}}},
            {"HostConfig": self.inspect()["HostConfig"] | {"NetworkMode": "bridge"}},
            {"NetworkSettings": {"Ports": {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "1234"}]}}},
            {"Mounts": [{"Type": "volume"}]},
            {"Config": {"Labels": {fixture.LABEL: "wrong"}}},
        ):
            with self.subTest(changes=changes):
                run = Mock(side_effect=[json.dumps([self.inspect() | changes]), self.image()])
                with self.assertRaises(PermissionError):
                    fixture.rehearse(self.container, self.nonce, run=run)
                self.assertEqual(run.call_count, 2)
                self.assertTrue(all("exec" not in item.args[0] for item in run.call_args_list))

    def test_exact_owner_bindings_apply_after_empty_guard_before_0112(self):
        rendered = f"BEGIN;\n{fixture.BOUNDARY}\nSELECT '%%';\nCOMMIT;"
        run = Mock(side_effect=[json.dumps([self.inspect()]), self.image(), "t", rendered, "", "", fixture.HEAD, "", ""])
        self.assertEqual(fixture.rehearse(self.container, self.nonce, run=run), fixture.HEAD)
        calls = run.call_args_list
        self.assertIn("BEGIN READ ONLY", calls[2].args[1])
        self.assertEqual(calls[3].args[0][-3:], ("upgrade", fixture.HEAD, "--sql"))
        self.assertIn("GRANT CREATE ON DATABASE recursion_a6_fixture", calls[4].args[1])
        stream = calls[5].args[1]
        self.assertLess(stream.index("CREATE POLICY local_runtime_review_revision_read"),
                        stream.index(fixture.BOUNDARY))
        self.assertIn("SELECT '%';", stream)
        self.assertIn("migration_meta.alembic_version", calls[6].args[1])
        for item in calls[4:]:
            self.assertIn(self.container, item.args[0])
            self.assertIn(fixture.DATABASE, item.args[0])

    def test_rejects_repository_or_config_id_mismatch_before_any_exec(self):
        for item, image in (
            (self.inspect(), self.image(["postgres@sha256:" + "d" * 64])),
            (self.inspect() | {"Image": "sha256:" + "d" * 64}, self.image()),
        ):
            with self.subTest(item=item):
                run = Mock(side_effect=[json.dumps([item]), image])
                with self.assertRaises(PermissionError):
                    fixture.rehearse(self.container, self.nonce, run=run)
                self.assertEqual(run.call_count, 2)
                self.assertIn(fixture.APPROVED_REPO, run.call_args.args[0])

    def test_malformed_migration_stream_stops_before_bootstrap(self):
        run = Mock(side_effect=[json.dumps([self.inspect()]), self.image(), "t", "BEGIN; COMMIT;"])
        with self.assertRaises(ValueError):
            fixture.rehearse(self.container, self.nonce, run=run)
        self.assertEqual(run.call_count, 4)