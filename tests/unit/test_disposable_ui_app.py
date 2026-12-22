"""Real fixture API routes with no socket, database, or external provider."""
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from research.kernel import Scope
from tests.e2e import disposable_ui_app as fixture
from tests.e2e.disposable_ui_identity import VerifiedScratchBinding


class DisposableReadOnlyUiTests(TestCase):
    def setUp(self):
        self.binding = VerifiedScratchBinding("a" * 64, "b" * 32, "sha256:" + "c" * 64, 57842,
                                             "recursion_a6_fixture", "7812345678901234567",
                                             "0113_registered_cancel", "recursion_migrator")
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan = uuid4()
        self.password = "d" * 64
        self.spec_env = patch.dict("os.environ", {}, clear=True)
        self.spec_env.start()
        self.addCleanup(self.spec_env.stop)

    def assemble(self):
        return fixture.assemble_disposable_read_only_ui(
            self.binding, scope=self.scope, plan_id=self.plan, password=self.password,
        )

    def fake_connection(self):
        conn, cursor = Mock(), Mock()
        conn.__enter__ = Mock(return_value=conn)
        conn.__exit__ = Mock(return_value=False)
        conn.transaction.side_effect = nullcontext
        conn.cursor.side_effect = lambda: nullcontext(cursor)
        conn.execute.return_value.fetchone.return_value = (
            self.binding.database, f"recursion_ui_{self.binding.nonce}", "on",
            self.binding.system_identifier, False, True, True, ["ar_control", "ar_identity"], True,
        )
        metadata = Mock()
        metadata.fetchone.return_value = ([self.binding.schema], self.binding.runtime_owner, False, False)
        conn.execute.side_effect = lambda sql: metadata if "migration_meta.alembic_version" in sql else conn.execute.return_value
        conn.metadata = metadata
        return conn, cursor

    def test_assembly_and_deny_routes_make_no_connection(self):
        with patch.object(fixture.psycopg, "connect") as connect:
            ui = self.assemble()
            self.assertNotIn(ui.bearer, repr(ui))
            with TestClient(ui.app, client=("127.0.0.1", 50000)) as client:
                headers = {"Authorization": f"Bearer {ui.bearer}"}
                self.assertEqual(client.get("/health/live").status_code, 200)
                workspace = f"/api/v1/workspaces/{self.scope.workspace_id}"
                project = f"{workspace}/projects/{self.scope.project_id}"
                for method, path in (("POST", "/_local/session"), ("POST", "/api/v1/workspaces"),
                                     ("DELETE", project), ("GET", f"{workspace}/projects/{uuid4()}"),
                                     ("GET", f"{project}/research/intakes/{uuid4()}/run"),
                                     ("GET", f"{project}/research/intakes/{self.plan}/source"),
                                     ("GET", "/openapi.json")):
                    with self.subTest(method=method, path=path):
                        response = client.request(method, path, headers=headers)
                        self.assertEqual((response.status_code, response.json()["code"]),
                                         (403, "DISPOSABLE_UI_READ_ONLY"))
                self.assertEqual(client.get("/api/v1/users/me").status_code, 401)
            with TestClient(ui.app, client=("192.0.2.1", 50000)) as remote:
                self.assertEqual(remote.get("/health/live").status_code, 403)
            connect.assert_not_called()

    def test_readiness_runs_the_real_catalog_probes_only_against_attested_scratch(self):
        from psycopg import OperationalError

        conn, cursor = self.fake_connection()
        with patch.object(fixture.psycopg, "connect", return_value=conn) as connect:
            ui = self.assemble()
            with TestClient(ui.app, client=("192.0.2.1", 50000)) as remote:
                self.assertEqual(remote.get("/health/ready").status_code, 403)
                connect.assert_not_called()
            with TestClient(ui.app, client=("127.0.0.1", 50000)) as client:
                self.assertEqual(client.post("/health/ready").status_code, 403)
                connect.assert_not_called()
                response = client.get("/health/ready")
                self.assertEqual((response.status_code, response.json()), (200, {"status": "ready"}))
                connect.assert_called_once()
                self.assertEqual(connect.call_args.kwargs["port"], self.binding.port)
                self.assertEqual(connect.call_args.kwargs["dbname"], self.binding.database)
                self.assertIn("default_transaction_read_only=on", connect.call_args.kwargs["options"])
                probes = cursor.execute.call_args.args[0]
                self.assertIn("SET LOCAL ROLE ar_control", probes)
                self.assertIn("SELECT capability FROM ar.worker_health LIMIT 0", probes)

                cursor.execute.side_effect = OperationalError("private catalog backend")
                response = client.get("/health/ready")
                self.assertEqual((response.status_code, response.json()["code"]), (503, "CATALOG_UNAVAILABLE"))
                self.assertNotIn("private catalog backend", response.text)
                cursor.execute.reset_mock(side_effect=True)
                conn.metadata.fetchone.return_value = (["0087"], self.binding.runtime_owner, False, False)
                response = client.get("/health/ready")
                self.assertEqual((response.status_code, response.json()["code"]), (503, "CATALOG_UNAVAILABLE"))
                cursor.execute.assert_not_called()

    def test_existing_viewer_is_read_through_the_actual_users_me_route(self):
        conn, cursor = self.fake_connection()
        cursor.fetchone.return_value = (uuid4(),)
        cursor.fetchall.return_value = [(self.scope.workspace_id, "Synthetic QA", "viewer")]
        with patch.object(fixture.psycopg, "connect", return_value=conn) as connect:
            ui = self.assemble()
            headers = {"Authorization": f"Bearer {ui.bearer}"}
            with TestClient(ui.app, client=("127.0.0.1", 50000)) as client:
                response = client.get("/api/v1/users/me", headers=headers)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["workspace_roles"], {str(self.scope.workspace_id): "viewer"})
                sql = [call.args[0] for call in cursor.execute.call_args_list]
                self.assertTrue(any("disabled_at IS NULL" in statement and "FROM ar.users" in statement for statement in sql))
                self.assertFalse(any("INSERT" in statement or "UPDATE" in statement for statement in sql))
                self.assertEqual(connect.call_count, 2)
                self.assertEqual(connect.call_args.kwargs["host"], "127.0.0.1")
                self.assertEqual(connect.call_args.kwargs["dbname"], self.binding.database)

                cursor.fetchall.return_value = [(self.scope.workspace_id, "Wrong role", "owner")]
                self.assertEqual(client.get("/api/v1/users/me", headers=headers).status_code, 403)
                cursor.fetchall.return_value = [(uuid4(), "Unexpected workspace", "viewer")]
                self.assertEqual(client.get("/api/v1/workspaces", headers=headers).status_code, 403)

                cursor.fetchone.return_value = None
                self.assertEqual(client.get("/api/v1/users/me", headers=headers).json()["code"],
                                 "DISPOSABLE_UI_ACTOR_UNAVAILABLE")
                project = f"/api/v1/workspaces/{self.scope.workspace_id}/projects/{self.scope.project_id}"
                self.assertEqual(client.get(project, headers=headers).status_code, 404)
                self.assertTrue(any("account.disabled_at IS NULL" in call.args[0]
                                    for call in cursor.execute.call_args_list))

    def test_real_capability_and_report_routes_read_only_exact_fixture_plan(self):
        conn, cursor = self.fake_connection()
        actor = uuid4()

        def execute(statement, _=None):
            if "SELECT account.id, m.role" in statement:
                cursor.fetchone.return_value = (actor, "viewer")
            elif "SELECT name, status FROM ar.projects" in statement:
                cursor.fetchone.return_value = ("Synthetic QA project", "active")
            else:
                cursor.fetchone.return_value = None

        cursor.execute.side_effect = execute
        synthetic_run = SimpleNamespace(
            control_state="completed", plan_sha256="e" * 64, model_steps=[], experiment_history=None,
            investigation=SimpleNamespace(status="succeeded", evidence={"review_kind": "live_objective_study"}),
        )
        from research.persistence.research_runs import PostgresResearchRuns

        with (patch.object(fixture.psycopg, "connect", return_value=conn) as connect,
              patch.object(PostgresResearchRuns, "read", return_value=synthetic_run) as read):
            ui = self.assemble()
            headers = {"Authorization": f"Bearer {ui.bearer}"}
            project = f"/api/v1/workspaces/{self.scope.workspace_id}/projects/{self.scope.project_id}"
            with TestClient(ui.app, client=("127.0.0.1", 50000)) as client:
                caps = client.get(project + "/research/capabilities", headers=headers)
                self.assertEqual(caps.status_code, 200)
                self.assertFalse(caps.json()["objective_model_worker_ready"])
                report = client.get(project + f"/research/intakes/{self.plan}/objective-report", headers=headers)
                self.assertEqual(report.status_code, 200)
                self.assertEqual(report.json()["plan_id"], str(self.plan))
                self.assertNotIn("experiment_history", report.json())
                self.assertEqual(read.call_args.args[0], self.scope)
                self.assertEqual(read.call_args.args[2], self.plan)
                calls = connect.call_count
                url = project + f"/research/intakes/{self.plan}/objective-report"
                self.assertEqual(client.post(url, headers=headers).status_code, 403)
                other = project + f"/research/intakes/{uuid4()}/objective-report"
                self.assertEqual(client.get(other, headers=headers).status_code, 403)
                self.assertEqual(connect.call_count, calls)

    def test_runtime_verification_rejects_wrong_cluster_writes_and_extra_roles(self):
        conn, _ = self.fake_connection()
        actual = conn.execute.return_value.fetchone.return_value
        with patch.object(fixture.psycopg, "connect", return_value=conn):
            guarded = fixture._scratch_connector(self.binding, password=self.password)
            for forged in (actual[:2] + ("off",) + actual[3:],
                           actual[:3] + ("1897",) + actual[4:],
                           actual[:4] + (True,) + actual[5:],
                           actual[:-2] + (["ar_control", "ar_identity", "admin"], True),
                           actual[:-1] + (False,)):
                conn.execute.return_value.fetchone.return_value = forged
                with self.assertRaises(PermissionError):
                    guarded()
            self.assertEqual(conn.close.call_count, 5)
            conn.execute.return_value.fetchone.return_value = actual
            self.assertIs(guarded(), conn)

    def test_schema_or_owner_drift_rejects_the_first_service_session(self):
        conn, _ = self.fake_connection()
        with patch.object(fixture.psycopg, "connect", return_value=conn):
            guarded = fixture._scratch_connector(self.binding, password=self.password)
            for invalid in ((["0087"], self.binding.runtime_owner, False, False),
                            ([self.binding.schema, "new_head"], self.binding.runtime_owner, False, False),
                            ([self.binding.schema], "wrong_owner", False, False),
                            ([self.binding.schema], self.binding.runtime_owner, True, False),
                            ([self.binding.schema], self.binding.runtime_owner, False, True),
                            None):
                with self.subTest(metadata=invalid):
                    conn.metadata.fetchone.return_value = invalid
                    with self.assertRaisesRegex(PermissionError, "^schema_metadata:(mismatch:|unexpected_shape$)"):
                        guarded()
            self.assertEqual(conn.close.call_count, 6)
            self.assertIn("runtime_schema.nspname='ar' AND runtime_catalog.relname='runtime_revisions'", conn.execute.call_args.args[0])
            self.assertNotIn('to_regclass', conn.execute.call_args.args[0])

    def test_app_assembles_from_shared_ui_only_boundary(self):
        import json
        from tests.e2e.disposable_object_boundary import LABEL
        from tests.e2e.disposable_ui_identity import APPROVED_REPO
        from tests.e2e.isolated_ui_execution_preflight import bind_ui_only_fixture

        x = self.binding
        ports = {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(x.port)}]}
        item = {
            "Id": x.container_id, "Name": f"/recursion-a6-{x.nonce}", "Image": x.image_id,
            "State": {"Running": True}, "Config": {"Labels": {LABEL: x.nonce}},
            "HostConfig": {"NetworkMode": "bridge", "PortBindings": ports,
                           "Memory": 512 * 1024**2, "Tmpfs": {"/var/lib/postgresql/data": "rw,size=384m"}},
            "NetworkSettings": {"Ports": ports, "Networks": {"bridge": {}}},
        }
        facts = {"system_identifier": x.system_identifier, "database": x.database,
                 "server_version_num": 170011, "has_app_schema": True, "has_migration_schema": True,
                 "head": x.schema, "runtime_owner": x.runtime_owner, "owner_superuser": False, "owner_bypass_rls": False}
        bound = bind_ui_only_fixture(
            item=item, image_details=x.image_id + "|" + json.dumps([APPROVED_REPO]), facts=facts,
            expected_system_identifier=x.system_identifier, container_id=x.container_id, nonce=x.nonce, port=x.port,
            execution_config={"model_mode": "offline", "native_runtime_home": None, "worker_roles": (),
                              "checkpoint_mode": "disabled", "external_network": False},
        )
        with patch.object(fixture.psycopg, "connect") as connect:
            ui = fixture.assemble_disposable_read_only_ui(bound, scope=self.scope, plan_id=self.plan,
                                                         password=self.password)
            with TestClient(ui.app, client=("127.0.0.1", 50000)) as client:
                self.assertEqual(client.get("/health/live").status_code, 200)
            connect.assert_not_called()

    def test_connection_and_unavailable_identity_errors_are_redacted_and_fail_closed(self):
        from psycopg import OperationalError
        from psycopg.errors import InsufficientPrivilege

        guarded = fixture._scratch_connector(self.binding, password=self.password)
        with patch.object(fixture.psycopg, "connect", side_effect=OperationalError("private DSN detail")):
            with self.assertRaisesRegex(PermissionError, "^connect:database_error$") as opened:
                guarded()
            self.assertTrue(opened.exception.__suppress_context__)
        conn, _ = self.fake_connection()
        conn.execute.side_effect = InsufficientPrivilege("private cluster identity details")
        with patch.object(fixture.psycopg, "connect", return_value=conn):
            with self.assertRaisesRegex(PermissionError, "^role_query:insufficient_privilege$") as verified:
                guarded()
            self.assertTrue(verified.exception.__suppress_context__)
            conn.close.assert_called_once()

    def test_historical_default_or_redirected_binding_is_rejected_before_service(self):
        with patch.object(fixture.psycopg, "connect") as connect:
            for binding in (replace(self.binding, port=25432), replace(self.binding, port=5432),
                            replace(self.binding, database="recursion"), replace(self.binding, schema="0087")):
                with self.assertRaises(PermissionError):
                    fixture.assemble_disposable_read_only_ui(
                        binding, scope=self.scope, plan_id=self.plan, password=self.password)
            with patch.dict("os.environ", {"PGHOSTADDR": "192.0.2.1"}):
                with self.assertRaises(PermissionError):
                    self.assemble()
            connect.assert_not_called()

    def test_connector_reports_only_fixed_failed_attestation_checks(self):
        from psycopg.errors import InsufficientPrivilege

        conn, _ = self.fake_connection()
        verify = fixture._scratch_connector(self.binding, password=self.password)
        with patch.object(fixture.psycopg, "connect", return_value=conn):
            good = conn.execute.return_value.fetchone.return_value
            conn.execute.return_value.fetchone.return_value = (
                "private_database", *good[1:7], ["private_role"], good[8],
            )
            with self.assertRaisesRegex(fixture.DisposableSessionError,
                                        "^role_metadata:mismatch:database,role_set$"):
                verify()
            conn.execute.return_value.fetchone.return_value = good
            conn.metadata.fetchone.side_effect = InsufficientPrivilege("private_schema")
            with self.assertRaisesRegex(fixture.DisposableSessionError, "^schema_query:insufficient_privilege$"):
                verify()
        self.assertEqual(conn.close.call_count, 2)
