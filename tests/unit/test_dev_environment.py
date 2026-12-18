"""Tests for centralized settings, app factory, dev supervision, and loopback dev auth."""

from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from research.api.auth import Hs256Verifier
from research.api.bootstrap import build_configured_application, create_app_from_env
from research.api.runtime_mode import ApiMode
from research.api.settings import (
    build_api_process_environment,
    build_web_process_environment,
    build_worker_process_environment,
    load_dotenv_file,
    load_settings,
    validate_api_settings,
)
from research.development.commands import _primary_worker_environment, _web_dev_command, cmd_doctor, cmd_up
from research.development.configuration import load_dev_settings, resolve_worker
from research.development.supervisor import (
    ForegroundProcessJob,
    ManagedProcessRecord,
    is_owned_process_alive,
    process_create_time,
    spawn_managed_process,
    stop_managed_process,
)

TEST_SECRET = "test-jwt-secret-with-more-than-32-bytes"


class StartupPortSafetyTests(unittest.TestCase):
    def test_existing_app_blocks_before_any_infrastructure_changes(self):
        from types import SimpleNamespace

        settings = SimpleNamespace(api_port=18000, web_port=5175, compose_project="recursion-dev")
        base = "research.development.commands."
        with patch(base + "load_dev_settings", return_value=settings),              patch(base + "load_supervisor_state", return_value={}),              patch(base + "is_port_listening", return_value=True),              patch(base + "_ensure_infra_running") as start,              patch(base + "check_alembic_schema") as check:
            self.assertEqual(cmd_up(SimpleNamespace(no_infra=False)), 1)
        start.assert_not_called()
        check.assert_not_called()


class RuntimeSettingsTests(unittest.TestCase):
    def test_native_launcher_rejects_alternate_compose_projects(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"RECURSION_COMPOSE_PROJECT": "recursion-v1-pilot"}, clear=True):
            with self.assertRaisesRegex(ValueError, "Native development uses recursion-dev"):
                load_dev_settings(Path(folder))

    def test_host_development_translates_container_endpoints_without_leaking_secrets(self):
        env = {
            "RECURSION_ENVIRONMENT": "development",
            "RECURSION_API_MODE": "durable",
            "RECURSION_API_JWT_SECRET": TEST_SECRET,
            "RECURSION_POSTGRES_PASSWORD": "pg-admin-secret-value",
            "RECURSION_MIGRATION_PASSWORD": "pg-mig-secret-value",
            "RECURSION_API_REPORT_CATALOG_DSN": "postgresql://recursion_api:dbpass@postgres:5432/recursion",
            "RECURSION_KNOWLEDGE_DSN": "postgresql://recursion_knowledge:kpass@postgres:5432/recursion",
            "RECURSION_API_S3_ENDPOINT": "http://object-store:9000",
            "RECURSION_API_S3_ACCESS_KEY": "api-access",
            "RECURSION_API_S3_SECRET_KEY": "api-secret-value",
            "RECURSION_KNOWLEDGE_OPENSEARCH_URL": "https://node-0.example.com:9200",
            "RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE": "/run/recursion/opensearch-ca.pem",
            "RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD": "os-knowledge-secret",
            "OPENAI_API_KEY": "sk-provider-secret-value",
        }
        settings = load_settings(env, use_dotenv=False)
        self.assertEqual(settings.environment, "development")
        self.assertEqual(settings.database.host, "127.0.0.1")
        self.assertEqual(settings.database.port, 15432)
        self.assertEqual(
            settings.database.report_catalog_dsn,
            "postgresql://recursion_api:dbpass@127.0.0.1:15432/recursion",
        )
        self.assertEqual(settings.storage.endpoint, "http://127.0.0.1:19000")
        self.assertEqual(settings.search.knowledge_url, "https://127.0.0.1:19200")
        self.assertTrue(settings.search.ca_file.endswith(os.path.join(".local", "opensearch-ca.pem")))
        self.assertEqual(settings.models.mode, "fake")
        self.assertFalse(settings.models.enable_hosted_embeddings)

        rendered = repr(settings) + str(settings.redacted_summary())
        for secret in (
            TEST_SECRET,
            "pg-admin-secret-value",
            "pg-mig-secret-value",
            "dbpass",
            "kpass",
            "api-secret-value",
            "os-knowledge-secret",
            "sk-provider-secret-value",
        ):
            self.assertNotIn(secret, rendered)

    def test_container_mode_preserves_container_hostnames_and_ports(self):
        env = {
            "RECURSION_ENVIRONMENT": "container",
            "RECURSION_API_MODE": "durable",
            "RECURSION_API_JWT_SECRET": TEST_SECRET,
            "RECURSION_API_REPORT_CATALOG_DSN": "postgresql://recursion_api:dbpass@postgres:5432/recursion",
            "RECURSION_API_S3_ENDPOINT": "http://object-store:9000",
            "RECURSION_API_S3_ACCESS_KEY": "api-access",
            "RECURSION_API_S3_SECRET_KEY": "api-secret",
        }
        settings = load_settings(env, use_dotenv=False)
        self.assertEqual(settings.api_host, "0.0.0.0")
        self.assertEqual(settings.api_port, 8000)
        self.assertEqual(settings.database.port, 5432)
        self.assertEqual(
            settings.database.report_catalog_dsn,
            "postgresql://recursion_api:dbpass@postgres:5432/recursion",
        )
        self.assertEqual(settings.storage.endpoint, "http://object-store:9000")

    def test_role_filtered_environments_never_leak_admin_or_web_secrets(self):
        env = {
            "RECURSION_ENVIRONMENT": "development",
            "RECURSION_API_MODE": "durable",
            "RECURSION_API_JWT_SECRET": TEST_SECRET,
            "RECURSION_POSTGRES_PASSWORD": "admin-db-password",
            "RECURSION_MIGRATION_PASSWORD": "mig-db-password",
            "RECURSION_S3_SECRET_KEY": "minio-root-secret",
            "RECURSION_OPENSEARCH_PASSWORD": "os-admin-password",
            "RECURSION_API_REPORT_CATALOG_DSN": "postgresql://recursion_api:apipass@postgres:5432/recursion",
            "RECURSION_API_S3_ACCESS_KEY": "api-key",
            "RECURSION_API_S3_SECRET_KEY": "api-secret",
            "RECURSION_KNOWLEDGE_DSN": "postgresql://recursion_knowledge:kpass@postgres:5432/recursion",
            "RECURSION_KNOWLEDGE_S3_ACCESS_KEY": "k-key",
            "RECURSION_KNOWLEDGE_S3_SECRET_KEY": "k-secret",
            "RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD": "k-os-pass",
            "OPENAI_API_KEY": "sk-test-key",
            "KAFKA_ENABLED": "true",
            "KAFKA_SASL_USERNAME": "worker-only-name",
            "RECURSION_RESEARCH_CHECKPOINT_DSN": "postgresql://checkpoint-worker@127.0.0.1/checkpoints",
            "KAFKA_SASL_PASSWORD": "worker-only-password",
        }
        settings = load_settings(env, use_dotenv=False)
        web_env = build_web_process_environment(settings, env)
        self.assertEqual(web_env["RECURSION_API_PORT"], "18000")
        for forbidden in (
            "RECURSION_API_JWT_SECRET",
            "RECURSION_POSTGRES_PASSWORD",
            "RECURSION_MIGRATION_PASSWORD",
            "RECURSION_S3_SECRET_KEY",
            "RECURSION_API_S3_SECRET_KEY",
            "OPENAI_API_KEY",
        ):
            self.assertNotIn(forbidden, web_env)

        api_env = build_api_process_environment(settings, env)
        self.assertNotIn("RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS", api_env)
        forwarded_api_env = build_api_process_environment(
            settings, env | {"RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS": "3072"}
        )
        self.assertEqual(forwarded_api_env["RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS"], "3072")
        for admin_key in (
            "RECURSION_POSTGRES_PASSWORD",
            "RECURSION_MIGRATION_PASSWORD",
            "RECURSION_S3_SECRET_KEY",
            "RECURSION_OPENSEARCH_PASSWORD",
            "OPENAI_API_KEY",
        ):
            self.assertNotIn(admin_key, api_env)

        worker_env = build_worker_process_environment(settings, "knowledge", env)
        for forbidden in (
            "RECURSION_POSTGRES_PASSWORD",
            "RECURSION_MIGRATION_PASSWORD",
            "RECURSION_API_JWT_SECRET",
            "RECURSION_API_REPORT_CATALOG_DSN",
            "OPENAI_API_KEY",
        ):
            self.assertNotIn(forbidden, worker_env)
        self.assertIn("RECURSION_KNOWLEDGE_DSN", worker_env)
        self.assertIn("127.0.0.1:15432", worker_env["RECURSION_KNOWLEDGE_DSN"])
        self.assertEqual(api_env["RECURSION_RESEARCH_INITIATION_OUTBOX"], "1")
        for role_env in (web_env, api_env, worker_env):
            self.assertNotIn("KAFKA_SASL_USERNAME", role_env)
            self.assertNotIn("KAFKA_SASL_PASSWORD", role_env)
            self.assertNotIn("RECURSION_RESEARCH_CHECKPOINT_DSN", role_env)
        research_env = build_worker_process_environment(settings, "repository-fixture", env)
        self.assertEqual(research_env["KAFKA_SASL_USERNAME"], "worker-only-name")
        self.assertEqual(research_env["KAFKA_SASL_PASSWORD"], "worker-only-password")
        self.assertEqual(research_env["RECURSION_RESEARCH_CHECKPOINT_DSN"], env["RECURSION_RESEARCH_CHECKPOINT_DSN"])

    def test_validate_api_settings_reports_missing_variables(self):
        settings = load_settings(
            {"RECURSION_ENVIRONMENT": "development", "RECURSION_API_MODE": "durable", "RECURSION_API_JWT_SECRET": TEST_SECRET},
            use_dotenv=False,
        )
        with self.assertRaisesRegex(ValueError, "RECURSION_API_REPORT_CATALOG_DSN"):
            validate_api_settings(settings)

    def test_dotenv_loader_reads_key_values_without_mutating_environ(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text("# comment\nRECURSION_POSTGRES_PORT=15433\nexport RECURSION_API_PORT='18001'\n", encoding="utf-8")
            parsed = load_dotenv_file(env_path)
            self.assertEqual(parsed["RECURSION_POSTGRES_PORT"], "15433")
            self.assertEqual(parsed["RECURSION_API_PORT"], "18001")
            self.assertNotIn("RECURSION_POSTGRES_PORT", os.environ)


class AppFactoryAndLocalSessionTests(unittest.TestCase):
    def test_create_app_from_env_builds_demo_app_without_local_session_by_default(self):
        env = {
            "RECURSION_ENVIRONMENT": "test",
            "RECURSION_API_MODE": "demo",
            "RECURSION_API_JWT_SECRET": TEST_SECRET,
        }
        with patch.dict(os.environ, env, clear=False):
            app = create_app_from_env()
        client = TestClient(app)
        self.assertEqual(client.get("/health/live").status_code, 200)
        self.assertEqual(client.get("/_local/session").status_code, 404)
        self.assertEqual(client.post("/_local/session").status_code, 404)

    def test_loopback_local_session_issues_valid_token_only_in_non_container_mode(self):
        dev_settings = load_settings(
            {
                "RECURSION_ENVIRONMENT": "test",
                "RECURSION_API_MODE": "demo",
                "RECURSION_API_JWT_SECRET": TEST_SECRET,
                "RECURSION_LOCAL_SIGN_IN": "1",
            },
            use_dotenv=False,
        )
        client = TestClient(build_configured_application(dev_settings))
        status = client.get("/_local/session", headers={"Host": "127.0.0.1:18000"})
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json(), {"enabled": True})

        # Missing header/origin must be rejected
        self.assertEqual(client.post("/_local/session", headers={"Host": "127.0.0.1:18000"}).status_code, 403)
        self.assertEqual(
            client.post(
                "/_local/session",
                headers={
                    "Host": "127.0.0.1:18000",
                    "Origin": "https://evil.example",
                    "X-Recursion-Local-Session": "1",
                },
            ).status_code,
            403,
        )

        issued = client.post(
            "/_local/session",
            headers={
                "Host": "127.0.0.1:5175",
                "Origin": "http://127.0.0.1:5175",
                "X-Recursion-Local-Session": "1",
            },
        )
        self.assertEqual(issued.status_code, 200)
        token = issued.json()["token"]
        principal = Hs256Verifier(TEST_SECRET, dev_settings.jwt_issuer, dev_settings.jwt_audience).verify(token)
        self.assertEqual(principal.subject, "dev-user")

        # Container mode must never expose /_local/session even if flag is set
        container_settings = load_settings(
            {
                "RECURSION_ENVIRONMENT": "container",
                "RECURSION_API_MODE": "demo",
                "RECURSION_API_JWT_SECRET": TEST_SECRET,
                "RECURSION_LOCAL_SIGN_IN": "1",
            },
            use_dotenv=False,
        )
        container_client = TestClient(build_configured_application(container_settings))
        self.assertEqual(container_client.get("/_local/session").status_code, 404)
        self.assertEqual(container_client.post("/_local/session").status_code, 404)


class SupervisorAndWorkerRegistryTests(unittest.TestCase):
    def test_primary_doctor_distinguishes_running_processes_from_project_readiness(self):
        records = dict.fromkeys(("worker:knowledge", "worker:research", "worker:execution", "worker:evaluation"), object())
        for pid_alive in (True, False):
            with self.subTest(pid_alive=pid_alive):
                text = StringIO()
                with (patch("research.development.primary_profile.selected", return_value=True),
                      patch("research.development.primary_profile.inspect_database", return_value=(5432, "head")),
                      patch("research.development.commands.repo_root", return_value=Path.cwd()),
                      patch("research.development.commands.load_dev_settings"),
                      patch("research.development.commands.state_dir"),
                      patch("research.development.commands.load_supervisor_state", return_value=records),
                      patch("research.development.commands.is_owned_process_alive", return_value=(pid_alive, "")),
                      patch("research.development.commands.probe_http_json", return_value=(200, {})),
                      patch("research.development.commands.probe_http_status", return_value=200),
                      redirect_stdout(text)):
                    self.assertEqual(cmd_doctor(None), 0 if pid_alive else 1)
                self.assertIn("Project-level worker readiness and heartbeat freshness were not checked.", text.getvalue())
                self.assertIn("process check only" if pid_alive else "required workers not running", text.getvalue())

    def test_native_timing_requires_exact_owner_opt_in_and_only_reaches_execution(self):
        flag = "RECURSION_LOCAL_NATIVE_TIMING"
        configured = {"RECURSION_EXISTING_SETTING": "keep"}
        for value in (None, "", "0", "true", " 1 ", "1"):
            owner = {"RECURSION_UNRELATED_SECRET": "not inherited"}
            if value is not None:
                owner[flag] = value
            for worker in ("knowledge", "research", "evaluation", "execution"):
                with self.subTest(value=value, worker=worker):
                    expected = configured | ({flag: "1"} if worker == "execution" and value == "1" else {})
                    self.assertEqual(_primary_worker_environment(worker, configured, owner), expected)
                    self.assertNotIn(flag, configured)

    def test_pid_reuse_guard_refuses_to_kill_unrelated_process(self):
        current_pid = os.getpid()
        real_ct = process_create_time(current_pid)
        self.assertIsNotNone(real_ct)
        stale_record = ManagedProcessRecord(
            name="api",
            pid=current_pid,
            create_time=(real_ct or 0) + 99999,
            command=["python"],
            cwd=".",
            log_path="api.log",
            started_at="2026-01-01T00:00:00+00:00",
        )
        alive, reason = is_owned_process_alive(stale_record)
        self.assertFalse(alive)
        self.assertEqual(reason, "pid_reused")
        self.assertEqual(stop_managed_process(stale_record), "pid_reused")

    def test_stop_managed_process_cleans_up_child_tree_without_orphans(self):
        import subprocess
        import sys
        import time

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pid_file = tmp_path / "child.pid"
            # Parent spawns a detached-like child process that sleeps, then parent sleeps.
            script = (
                "import pathlib, subprocess, sys, time; "
                f"c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                f"pathlib.Path({str(pid_file)!r}).write_text(str(c.pid), encoding='utf-8'); "
                "time.sleep(60)"
            )
            proc, record = spawn_managed_process(
                "tree-test",
                [sys.executable, "-c", script],
                cwd=tmp_path,
                env=os.environ,
                log_dir=tmp_path / "logs",
            )
            try:
                deadline = time.monotonic() + 10
                while not pid_file.is_file() or not pid_file.read_text(encoding="utf-8").strip():
                    if time.monotonic() > deadline:
                        self.fail("Child process PID file was not written in time")
                    time.sleep(0.05)
                child_pid = int(pid_file.read_text(encoding="utf-8").strip())
                child_ct = process_create_time(child_pid)
                self.assertIsNotNone(child_ct)

                outcome = stop_managed_process(record, grace_seconds=0.3)
                self.assertIn(outcome, ("stopped", "terminated"))
                proc.wait(timeout=5)
                # Both parent and child must be dead.
                self.assertIsNone(process_create_time(record.pid))
                self.assertIsNone(process_create_time(child_pid))
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)

    def test_foreground_job_object_cleans_up_on_close(self):
        import subprocess
        import sys
        import time

        if os.name != "nt":
            self.skipTest("Windows Job Object check only applies on Windows")
        job = ForegroundProcessJob()
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            pid = proc.pid
            self.assertTrue(job.assign(pid))
            self.assertIsNotNone(process_create_time(pid))
            job.close()
            proc.wait(timeout=5)
            self.assertIsNone(process_create_time(pid))
        finally:
            job.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def test_web_dev_command_prefers_direct_vite_binary_when_installed(self):
        settings = load_settings(
            {"RECURSION_ENVIRONMENT": "development", "RECURSION_API_MODE": "demo", "RECURSION_API_JWT_SECRET": TEST_SECRET},
            use_dotenv=False,
        )
        with tempfile.TemporaryDirectory() as tmp:
            web_dir = Path(tmp)
            vite_js = web_dir / "node_modules" / "vite" / "bin" / "vite.js"
            vite_js.parent.mkdir(parents=True)
            vite_js.write_text("// stub", encoding="utf-8")
            with patch("research.development.commands.shutil.which", return_value="C:\\nodejs\\node.exe"):
                cmd = _web_dev_command(settings, web_dir)
            self.assertEqual(cmd[0], "C:\\nodejs\\node.exe")
            self.assertEqual(Path(cmd[1]), vite_js)
            self.assertIn("--strictPort", cmd)

    def test_worker_registry_resolves_actual_workers_and_aliases(self):
        self.assertEqual(resolve_worker("knowledge").script_relpath, "workers/api/main.py")
        self.assertEqual(resolve_worker("coordinator").name, "research")
        self.assertEqual(resolve_worker("ranking").name, "campaigns")
        self.assertEqual(resolve_worker("reports").script_relpath, "workers/campaigns/publish_report.py")
        self.assertEqual(resolve_worker("repository-fixture").args, ("--repository-fixture-worker",))
        with self.assertRaises(ValueError):
            resolve_worker("unknown-worker")

    def test_console_safe_reloader_stops_child_without_console_ctrl_c(self):
        from unittest.mock import MagicMock
        from uvicorn.config import Config
        from research.development.api_reloader import ConsoleSafeStatReload

        cfg = Config("research.api.bootstrap:create_app_from_env", factory=True, reload=True)
        sock = MagicMock()
        reloader = ConsoleSafeStatReload(cfg, [sock])
        fake_proc = MagicMock()
        fake_proc.is_alive.return_value = False
        fake_event = MagicMock()
        reloader.process = fake_proc
        reloader._stop_event = fake_event

        with patch("os.kill") as mock_kill, patch.object(
            reloader, "_spawn_server_process", return_value=fake_proc
        ) as mock_spawn:
            reloader.restart()
            reloader.shutdown()
        mock_kill.assert_not_called()
        self.assertGreaterEqual(fake_event.set.call_count, 2)
        mock_spawn.assert_called_once()
        sock.close.assert_called_once()

    def test_can_bind_loopback_detects_bound_port_and_opensearch_tls_checks_https(self):
        import socket
        from research.development.diagnostics import can_bind_loopback, check_opensearch_tls

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            sock.listen(1)
            self.assertFalse(can_bind_loopback(port))

        ok, msg = check_opensearch_tls("http://127.0.0.1:19200", "u", "p", __file__, path="/")
        self.assertFalse(ok)
        self.assertIn("HTTPS", msg)

    def test_save_supervisor_state_retries_transient_windows_permission_error(self):
        from research.development.supervisor import load_supervisor_state, save_supervisor_state

        with tempfile.TemporaryDirectory() as tmp:
            sup_dir = Path(tmp)
            real_replace = Path.replace
            calls = 0

            def flaky_replace(self_path: Path, target: Path) -> Path:
                nonlocal calls
                calls += 1
                if calls < 3:
                    raise PermissionError(13, "Access is denied")
                return real_replace(self_path, target)

            with patch.object(Path, "replace", flaky_replace):
                save_supervisor_state(
                    sup_dir,
                    compose_project="recursion-dev",
                    records={
                        "api": ManagedProcessRecord(
                            name="api",
                            pid=1234,
                            create_time=5678,
                            command=["python"],
                            cwd=".",
                            log_path="api.log",
                            started_at="2026-01-01T00:00:00+00:00",
                        )
                    },
                )
            self.assertEqual(calls, 3)
            loaded = load_supervisor_state(sup_dir)
            self.assertIn("api", loaded)


if __name__ == "__main__":
    unittest.main()


class DetachedOwnerSupervisorTests(unittest.TestCase):
    def test_previous_research_worker_cannot_mark_new_launch_ready(self):
        from research.development.commands import _research_startup_check
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "worker-research.log"
            log.write_text("Research health sweep completed.\n")
            ready = _research_startup_check(log.parent)
            self.assertFalse(ready())
            with log.open("a") as stream:
                stream.write("Research health sweep completed.\n")
            self.assertTrue(ready())

    def test_hot_detach_reuses_existing_owner_and_requires_managed_workers(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from research.development import commands

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = SimpleNamespace(no_infra=True, local_sign_in=True)
            settings = SimpleNamespace(api_port=18000, web_port=5175)
            records = dict.fromkeys(("api", "web", "worker:knowledge", "worker:research",
                                     "worker:execution", "worker:evaluation"), object())
            with (patch.object(commands.subprocess, "DETACHED_PROCESS", 8, create=True),
                  patch.object(commands.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, create=True),
                  patch.object(commands.subprocess, "Popen", return_value=Mock(poll=Mock(return_value=None))) as popen,
                  patch.object(commands, "probe_http_json", return_value=(200, {})),
                  patch.object(commands, "probe_http_status", return_value=200),
                  patch.object(commands, "state_dir", return_value=root),
                  patch.object(commands, "load_supervisor_state", return_value=records),
                  patch.object(commands, "_research_startup_check", return_value=Mock(side_effect=[False, True])),
                  patch.object(commands, "is_owned_process_alive", return_value=(True, None))):
                self.assertEqual(commands._detach_owner_supervisor(root, settings, args, root), 0)
            self.assertEqual(popen.call_args.args[0][-4:], ["dev", "up", "--no-infra", "--local-sign-in"])
            self.assertEqual(popen.call_args.kwargs["creationflags"], 520)
