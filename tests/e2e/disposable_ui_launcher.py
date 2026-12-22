"""Disposable PostgreSQL preparation; opt-in caller owns browser/ASGI lifetime."""
from contextlib import contextmanager
import json
import os
import re
from secrets import token_hex
import socket
import sys
from time import monotonic, sleep

import psycopg
from psycopg import sql
from research.api.durable_reports import PostgresReportCatalog

from .disposable_object_boundary import (
    APPROVED_REPO, DATABASE, DOCKER, HEAD, LABEL, ROOT, _run,
    _validate_container_identity, migration_stream, validate_target,
)
from .disposable_ui_identity import (
    VerifiedScratchBinding, cached_config_image_id, validate_fixture_schema,
    validate_requested_port,
)
from .disposable_ui_app import DisposableSessionError, _scratch_connector
from .disposable_ui_lifecycle import require_exited_fixture
from .disposable_ui_relay import serve_disposable_database
from .disposable_ui_seed_plan import build_disposable_ui_seed
from .disposable_ui_shell import assemble_disposable_browser_shell


def _identity(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise PermissionError("Cannot identify the resource created for this rehearsal.")
    return value


def _one(value):
    items = json.loads(value)
    if type(items) is not list or len(items) != 1 or type(items[0]) is not dict:
        raise PermissionError("Expected a single disposable inspect record.")
    return items[0]


def _listen(port):
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(4)
    except BaseException:
        listener.close()
        raise
    return listener


def _attest(psql, schema_ready):
    query = """
        SELECT json_build_object(
            'system_identifier',(pg_control_system()).system_identifier::text,
            'database',current_database(),
            'server_version_num',current_setting('server_version_num')::integer,
            'has_app_schema',to_regnamespace('ar') IS NOT NULL,
            'has_migration_schema',to_regnamespace('migration_meta') IS NOT NULL,
    """
    query += ("""
            'head',(SELECT version_num FROM migration_meta.alembic_version),
            'runtime_owner',r.rolname,'owner_superuser',r.rolsuper,'owner_bypass_rls',r.rolbypassrls)
        FROM pg_class t JOIN pg_roles r ON t.relowner=r.oid
        WHERE t.oid='ar.runtime_revisions'::regclass
        """ if schema_ready else "'head',NULL,'runtime_owner',NULL)")
    return json.loads(psql("BEGIN READ ONLY; " + query + "; ROLLBACK;"))


def _bootstrap(psql, migrate, run):
    rendered = migration_stream(run((sys.executable, "-B", "-m", "alembic", "upgrade", HEAD, "--sql")))
    bootstrap = (ROOT / "migrations/bootstrap_roles.sql").read_text(encoding="utf-8")
    grant = "GRANT CREATE ON DATABASE recursion TO recursion_migrator;"
    if bootstrap.count(grant) != 1:
        raise PermissionError("Unexpected scratch bootstrap grant.")
    psql(bootstrap.replace(grant, f"GRANT CREATE ON DATABASE {DATABASE} TO recursion_migrator;"))
    migrate(rendered)


def _seed(psql, binding, password):
    seed = build_disposable_ui_seed(binding)
    user = sql.Identifier(f"recursion_ui_{binding.nonce}")
    begin = sql.SQL("""
        BEGIN;
        CREATE ROLE {} LOGIN NOINHERIT PASSWORD {};
        GRANT ar_control, ar_identity TO {} WITH INHERIT FALSE;
        GRANT EXECUTE ON FUNCTION pg_catalog.pg_control_system() TO {};
        GRANT USAGE ON SCHEMA migration_meta TO {};
        GRANT SELECT ON migration_meta.alembic_version TO {};
    """).format(user, sql.Literal(password), user, user, user, user).as_string()
    statements = []
    for command, args in seed.statements:
        template = command.replace("%s", "{}")
        statements.append(sql.SQL(template).format(*(sql.Literal(value) for value in args)).as_string() + ";")
    psql(begin + "\n".join(statements) + "\nCOMMIT;")
    return seed


@contextmanager
def prepare_disposable_ui(*, db_port, ui_port, run=_run):
    """Yield fixture, exact scoped seed and held listener; always clean up.

    The trusted integration caller runs ASGI on the held socket and terminates
    its HTTP serving before returning. Never print fixture credentials/bearers.
    """
    if os.getenv("RECURSION_A6_DISPOSABLE_UI_APPROVED") != "1":
        raise PermissionError("Explicit isolated browser rehearsal opt-in required.")
    validate_requested_port(db_port, ())
    validate_requested_port(ui_port, (db_port,))
    nonce = token_hex(16)
    db_name = f"recursion-a6-{nonce}"
    db_password, migration_password, ui_password = token_hex(32), token_hex(32), token_hex(32)
    docker = lambda *args, **kwargs: run((*DOCKER, *args), **kwargs)
    details = docker("image", "inspect", APPROVED_REPO, "--format", "{{.Id}}|{{json .RepoDigests}}")
    image_id = cached_config_image_id(details)
    container_id = None
    container_attempted = False

    def container():
        return _one(docker("inspect", "--type", "container", container_id, timeout=3))

    with _listen(ui_port) as listener, _listen(db_port) as database_listener:
        try:
            container_attempted = True
            container_id = _identity(docker(
                "create", "--name", db_name, "--label", f"{LABEL}={nonce}", "--network", "none",
                "--restart", "no", "--memory", "512m", "--cpus", "1",
                "--security-opt", "no-new-privileges", "--tmpfs", "/var/lib/postgresql/data:rw,nosuid,nodev,size=256m",
                "--env", "POSTGRES_USER=recursion_admin", "--env", f"POSTGRES_DB={DATABASE}",
                "--env", f"POSTGRES_PASSWORD={db_password}",
                "--env", "POSTGRES_INITDB_ARGS=--auth-local=trust --auth-host=scram-sha-256",
                "--env", f"RECURSION_MIGRATION_PASSWORD={migration_password}", image_id,
            ))
            require_exited_fixture(container(), created_id=container_id, nonce=nonce, image_id=image_id)
            docker("start", container_id)
            def attest():
                item = container()
                validate_target(item, container_id=container_id, nonce=nonce, image_id=image_id)
                config, host = item["Config"], item["HostConfig"]
                env, labels = config.get("Env", []), config.get("Labels", {})
                if (type(env) is not list or any(type(v) is not str for v in env)
                        or type(labels) is not dict or any(key.startswith("com.docker.compose.") for key in labels)
                        or host.get("Binds") or host.get("VolumesFrom") or host.get("PublishAllPorts")
                        or [v for v in env if v.partition("=")[0] == "PGDATA"]
                           not in ([], ["PGDATA=/var/lib/postgresql/data"])):
                    raise PermissionError("Expected exact disposable tmpfs and unexposed storage.")
                configured = [v for v in env
                              if v.partition("=")[0] == "POSTGRES_INITDB_ARGS"]
                if configured != ["POSTGRES_INITDB_ARGS=--auth-local=trust --auth-host=scram-sha-256"]:
                    raise PermissionError("Scratch host authentication was not configured exactly.")

            attest()
            applets = docker("exec", "--user", "postgres", container_id, "/bin/busybox", "--list", timeout=6)
            if "nc" not in applets.splitlines():
                raise RuntimeError("Cached PostgreSQL image has no BusyBox nc; relay unavailable.")
            base = ("exec", "-i", "--user", "postgres", "-e", "LC_ALL=C", container_id)
            flags = ("psql", "-XqAt", "-d", DATABASE, "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=verbose")
            def psql(statement):
                return docker(*base, *flags, "-U", "recursion_admin", payload=statement, timeout=15)
            def migrate(statement):
                return docker(*base, "sh", "-c", 'PGPASSWORD="$RECURSION_MIGRATION_PASSWORD" exec "$@"',
                              "sh", *flags, "-U", "recursion_migrator", payload=statement, timeout=120)

            deadline = monotonic() + 45
            while True:
                try:
                    docker("exec", container_id, "pg_isready", "-q", "-h", "127.0.0.1",
                           "-U", "recursion_admin", "-d", DATABASE, timeout=5)
                    facts = _attest(psql, False)
                    break
                except RuntimeError:
                    if monotonic() >= deadline:
                        raise RuntimeError("Disposable PostgreSQL was not ready.") from None
                    sleep(0.5)
            system_id = facts.get("system_identifier")
            if validate_fixture_schema(facts, expected_system_identifier=system_id) != "empty":
                raise PermissionError("Expected a fresh, empty scratch database.")
            _bootstrap(psql, migrate, run)
            attest()
            if validate_fixture_schema(_attest(psql, True), expected_system_identifier=system_id) != "ready":
                raise PermissionError("Expected the exact migrated scratch schema.")
            binding = VerifiedScratchBinding(container_id, nonce, image_id, db_port, DATABASE,
                                             system_id, HEAD, "recursion_migrator")
            seed = _seed(psql, binding, ui_password)
            fixture = assemble_disposable_browser_shell(
                binding, scope=seed.scope, plan_id=seed.plan_id, password=ui_password, port=ui_port,
            )
            rules = """BEGIN READ ONLY; SELECT count(*) FILTER (WHERE type LIKE 'host%') > 0
                     AND bool_and(error IS NULL AND
                         (type = 'local' OR (type LIKE 'host%' AND auth_method = 'scram-sha-256')))
                     FROM pg_hba_file_rules; ROLLBACK;"""
            if psql(rules) != "t":
                raise PermissionError("Disposable TCP HBA does not require SCRAM.")
            with serve_disposable_database(database_listener, container_id=container_id, attest=attest):
                try:
                    with psycopg.connect(
                        host="127.0.0.1", port=db_port, dbname=DATABASE,
                        user=f"recursion_ui_{nonce}", password=token_hex(32),
                        connect_timeout=5, sslmode="disable", gssencmode="disable",
                    ):
                        raise PermissionError("Disposable TCP accepted an invalid viewer password.")
                except psycopg.OperationalError as error:
                    if error.sqlstate != "28P01" and not (
                        error.sqlstate is None and "password authentication failed" in str(error)
                    ):
                        raise RuntimeError("Disposable TCP could not verify password rejection.") from None
                _direct_db_ready(binding, ui_password)
                yield fixture, seed, listener
        finally:
            if container_attempted and container_id is None:
                observed = _one(docker("inspect", "--type", "container", db_name))
                candidate = _identity(observed.get("Id"))
                require_exited_fixture(observed, created_id=candidate, nonce=nonce, image_id=image_id)
                container_id = candidate
            if container_id is not None:
                item = container()
                if (item.get("State") or {}).get("Running") is True:
                    _validate_container_identity(item, container_id=container_id, nonce=nonce, image_id=image_id)
                    docker("stop", "--time", "5", container_id)
                require_exited_fixture(container(), created_id=container_id, nonce=nonce, image_id=image_id)
                docker("rm", container_id)


def _duration_class(seconds):
    return "under_1s" if seconds < 1 else ("1_to_4s" if seconds < 4 else "at_least_4s")


def _direct_db_ready(binding, password):
    """Same restricted connector and real catalog, without ASGI or HTTP."""
    connect = _scratch_connector(binding, password=password)
    started = monotonic()
    try:
        with connect() as connection:
            if connection.execute("SELECT 1").fetchone() != (1,):
                raise RuntimeError
    except (OSError, RuntimeError, psycopg.Error) as error:
        code = error.sqlstate if isinstance(error, psycopg.Error) else None
        diagnostic = (str(error) if isinstance(error, DisposableSessionError) else
                      ("insufficient_privilege" if code == "42501" else "session_not_verified"))
        raise RuntimeError(f"viewer_database:{diagnostic}:{_duration_class(monotonic() - started)}") from None
    print(f"Disposable UI stage: viewer_database=verified:{_duration_class(monotonic() - started)}", flush=True)

    started = monotonic()
    try:
        PostgresReportCatalog(connect).check_ready()
    except (OSError, RuntimeError, psycopg.Error) as error:
        code = error.sqlstate if isinstance(error, psycopg.Error) else None
        diagnostic = {"42501": "insufficient_privilege", "57014": "statement_timeout",
                      "42P01": "missing_relation", "42703": "missing_column"}.get(code, "catalog_not_verified")
        raise RuntimeError(f"catalog_database:{diagnostic}:{_duration_class(monotonic() - started)}") from None
    print(f"Disposable UI stage: catalog_database=verified:{_duration_class(monotonic() - started)}", flush=True)


def _readiness_probe(opener, url, *, stage, bearer=None, timeout=8):
    """Return decoded internal response or a fixed, redacted safe reason."""
    from urllib.error import HTTPError, URLError
    from urllib.request import Request

    headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    try:
        with opener.open(Request(url, headers=headers), timeout=timeout) as response:
            if response.status != 200:
                return None, f"{stage}:http_{response.status}"
            payload = json.loads(response.read(65536))
            if type(payload) is not dict:
                return None, f"{stage}:invalid_response"
            return payload, None
    except HTTPError as error:
        with error:
            try:
                content = json.loads(error.read(4096))
            except (ValueError, OSError):
                content = {}
        code = content.get("code") if isinstance(content, dict) else None
        if code not in ("CATALOG_UNAVAILABLE", "DISPOSABLE_UI_READ_ONLY", "DISPOSABLE_UI_SCOPE_MISMATCH",
                        "DISPOSABLE_UI_ACTOR_UNAVAILABLE", "UNAUTHORIZED", "FORBIDDEN", "NOT_FOUND"):
            code = "unclassified"
        return None, f"{stage}:http_{error.code}:{code}"
    except URLError as error:
        if isinstance(error.reason, ConnectionRefusedError):
            return None, f"{stage}:tcp_refused"
        if isinstance(error.reason, TimeoutError):
            return None, f"{stage}:tcp_connect_timeout"
        return None, f"{stage}:transport_unavailable"
    except TimeoutError:
        return None, f"{stage}:http_read_timeout"
    except OSError:
        return None, f"{stage}:transport_unavailable"
    except ValueError:
        return None, f"{stage}:invalid_response"


def _serve(fixture, seed, listener):
    """Serve for a bounded window after actual authenticated DB-backed readiness."""
    from threading import Thread
    from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

    import uvicorn

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    project = f"/api/v1/workspaces/{seed.scope.workspace_id}/projects/{seed.scope.project_id}"
    plan = f"{project}/research/intakes/{seed.plan_id}"
    opener = build_opener(ProxyHandler({}), NoRedirect())

    server = uvicorn.Server(uvicorn.Config(
        fixture.app, host="127.0.0.1", port=port, access_log=False, log_level="critical",
        proxy_headers=False, timeout_graceful_shutdown=4,
    ))
    thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        started_until = monotonic() + 10
        deadline = monotonic() + 25

        def probe(path, **kw):
            left = deadline - monotonic()
            if left <= 0:
                return None, f"{kw['stage']}:deadline"
            return _readiness_probe(opener, origin + path, timeout=min(8, left), **kw)
        reason = "asgi:not_started"
        ready = False
        while thread.is_alive() and monotonic() < deadline:
            if server.started:
                live, reason = probe("/health/live", stage="http_live")
                if reason is None and live.get("status") != "alive":
                    reason = "http_live:invalid_response"
                if reason is None:
                    status, reason = probe("/health/ready", stage="db_ready")
                    if reason is None and status.get("status") != "ready":
                        reason = "db_ready:invalid_response"
                if reason is None:
                    saved, reason = probe(plan, stage="authenticated_draft",
                                                     bearer=fixture.bearer)
                if reason is None:
                    if (saved.get("id") != str(seed.plan_id) or saved.get("revision") != 1
                            or saved.get("state") != "needs_input"):
                        raise PermissionError("Disposable UI did not return the exact synthetic draft.")
                    ready = True
                    break
                if not (reason.endswith((":transport_unavailable", ":tcp_refused",
                                          ":tcp_connect_timeout", ":http_read_timeout")) or ":http_503:" in reason):
                    break
            elif monotonic() >= started_until:
                break
            sleep(0.25)
        if not ready:
            if not thread.is_alive():
                reason = "asgi:exited"
            raise RuntimeError(f"Disposable UI did not become ready ({reason}).")
        print(json.dumps({"origin": origin, "workspace": str(seed.scope.workspace_id),
                          "project": str(seed.scope.project_id), "plan": str(seed.plan_id),
                          "disposable_login_token": fixture.bearer, "window_seconds": 120}), flush=True)
        thread.join(timeout=120)
        if not thread.is_alive():
            raise RuntimeError("Disposable UI exited before the browser window closed.")
    finally:
        server.should_exit = True
        thread.join(timeout=8)
        if thread.is_alive():
            raise RuntimeError("Disposable UI shutdown was not confirmed.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-port", type=int, required=True)
    parser.add_argument("--ui-port", type=int, required=True)
    parser.add_argument("--emit-ephemeral-login-token", action="store_true", required=True,
                        help="Show the synthetic local viewer token only to the private operator.")
    args = parser.parse_args()
    with prepare_disposable_ui(db_port=args.db_port, ui_port=args.ui_port) as session:
        _serve(*session)
    print("Disposable UI and database resources cleaned up.", flush=True)
