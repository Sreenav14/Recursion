"""Command-order and isolation checks for an explicitly provisioned scratch DB."""
import json
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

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
        run = Mock(side_effect=[json.dumps([self.inspect()]), self.image(), "t", rendered, "", "", fixture.HEAD, "t", "", ""])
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
        self.assertIn("recursion_admin", calls[4].args[0])
        self.assertIn("recursion_migrator", calls[5].args[0])
        self.assertNotIn("recursion_admin", calls[5].args[0])
        self.assertIn('PGPASSWORD="$RECURSION_MIGRATION_PASSWORD" exec "$@"', calls[5].args[0])
        self.assertIn("LC_ALL=C", calls[5].args[0])
        self.assertIn("CREATE ROLE recursion_migrator LOGIN", calls[4].args[1])
        self.assertIn("NOT r.rolsuper AND NOT r.rolbypassrls", calls[7].args[1])
        self.assertIn("recursion_admin", calls[8].args[0])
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

    def test_failure_diagnostics_emit_only_the_validated_postgres_state(self):
        special = "upstream@example localhost password=Secret123 SELECT private_parameter"
        for executable, stderr, expected in (
            ("psql", f"psql:<stdin>:12: ERROR:  42501: {special}", " SQLSTATE 42501."),
            ("psql", f"ERROR:  22p02: {special}", ""),
            ("psql", f"DETAIL:  42501: {special}", ""),
            ("alembic", f"ERROR:  42501: {special}", ""),
        ):
            with self.subTest(executable=executable, expected=expected):
                failed = SimpleNamespace(returncode=1, stdout=special, stderr=stderr)
                with patch.object(fixture.subprocess, "run", return_value=failed):
                    with self.assertRaises(RuntimeError) as error:
                        fixture._run((executable,), special)
                self.assertEqual(str(error.exception), "Disposable fixture command failed." + expected)
                self.assertNotIn(special, str(error.exception))

    def test_announces_exact_fixture_before_attempt_instead_of_hiding_breakpoint(self):
        rendered = f"BEGIN;\n{fixture.BOUNDARY}\nCOMMIT;"
        for first_failure, names in (
            (True, ["postgres_jobs.sql"]),
            (False, ["postgres_jobs.sql", "postgres_durable_v1.sql"]),
        ):
            with self.subTest(first_failure=first_failure):
                run = Mock(side_effect=[json.dumps([self.inspect()]), self.image(), "t",
                                         rendered, "", "", fixture.HEAD, "t",
                                         *([] if first_failure else [""]), RuntimeError("safe failure")])
                output = StringIO()
                with redirect_stdout(output), self.assertRaisesRegex(RuntimeError, "safe failure"):
                    fixture.rehearse(self.container, self.nonce, run=run)
                self.assertEqual(output.getvalue().splitlines(), [f"Scratch SQL fixture: {name}" for name in names])

    def test_malformed_migration_stream_stops_before_bootstrap(self):
        run = Mock(side_effect=[json.dumps([self.inspect()]), self.image(), "t", "BEGIN; COMMIT;"])
        with self.assertRaises(ValueError):
            fixture.rehearse(self.container, self.nonce, run=run)
        self.assertEqual(run.call_count, 4)