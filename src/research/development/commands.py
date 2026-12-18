"""Unified `research dev` subcommands for Windows/uv local development."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Sequence
from urllib.parse import urlsplit
from uuid import UUID

from .configuration import (
    INFRA_SERVICES,
    WORKERS,
    build_api_process_environment,
    build_web_process_environment,
    build_worker_process_environment,
    compose_base_command,
    compose_infra_environment,
    load_dev_settings,
    repo_root,
    resolve_worker,
    state_dir,
)
from .diagnostics import (
    can_bind_loopback,
    check_alembic_schema,
    check_minio_storage,
    check_opensearch_tls,
    check_postgres_login,
    compose_ps_status,
    is_port_listening,
    probe_http_json,
    probe_http_status,
    run_doctor,
)
from .supervisor import (
    ForegroundProcessJob,
    ManagedProcessRecord,
    is_owned_process_alive,
    load_supervisor_state,
    save_supervisor_state,
    spawn_managed_process,
    stop_managed_process,
    tail_file,
)


def _npm_executable() -> str:
    found = shutil.which("npm.cmd" if os.name == "nt" else "npm") or shutil.which("npm")
    if not found:
        raise RuntimeError("npm was not found in PATH. Install Node.js 22+ and npm.")
    return found


def _web_dev_command(settings, web_dir: Path) -> list[str]:
    """Prefer direct `node .../vite.js` invocation to avoid batch-wrapper orphans on Windows."""
    node_exe = shutil.which("node")
    vite_bin = web_dir / "node_modules" / "vite" / "bin" / "vite.js"
    if node_exe and vite_bin.is_file():
        return [
            node_exe,
            str(vite_bin),
            "--host",
            settings.web_host,
            "--port",
            str(settings.web_port),
            "--strictPort",
        ]
    return [
        _npm_executable(),
        "run",
        "dev",
        "--",
        "--host",
        settings.web_host,
        "--port",
        str(settings.web_port),
        "--strictPort",
    ]


def _run_compose(settings, root: Path, args: Sequence[str], *, input_text: str | None = None,
                 capture: bool = False, timeout: float | None = None):
    cmd = [*compose_base_command(settings, root), *args]
    return subprocess.run(
        cmd,
        cwd=root,
        env=compose_infra_environment(settings),
        input=input_text,
        text=True,
        encoding="utf-8",
        capture_output=capture,
        check=True,
        timeout=timeout,
    )


def _ensure_infra_running(settings, root: Path, *, reconcile: bool = False) -> None:
    ps = compose_ps_status(settings, root)
    all_healthy = all(
        ps.get(svc, {}).get("state") == "running" and ps.get(svc, {}).get("health") in ("", "healthy")
        for svc in INFRA_SERVICES
    )
    ports_reachable = all(
        is_port_listening("127.0.0.1", port)
        for port in (settings.database.port, settings.search.port, settings.storage.port)
    )
    if not reconcile and all_healthy and ports_reachable:
        return
    for label, port in (
        ("postgres", settings.database.port),
        ("opensearch", settings.search.port),
        ("object-store", settings.storage.port),
    ):
        svc_running = ps.get(label, {}).get("state") == "running"
        if not svc_running and is_port_listening("127.0.0.1", port):
            raise RuntimeError(
                f"Port 127.0.0.1:{port} needed by {label} is already in use by another process or stack."
            )
    print(f"Starting Docker infrastructure in project {settings.compose_project!r}...")
    _run_compose(settings, root, ["up", "-d", "--wait", "--wait-timeout", "180", *INFRA_SERVICES])


def _sync_opensearch_ca(settings, root: Path, *, refresh: bool = False) -> None:
    ca_path = Path(settings.search.ca_file) if settings.search.ca_file else (root / ".local" / "opensearch-ca.pem")
    ca_path.parent.mkdir(parents=True, exist_ok=True)
    result = _run_compose(
        settings,
        root,
        ["exec", "-T", "opensearch", "cat", "/usr/share/opensearch/config/root-ca.pem"],
        capture=True,
    )
    container_pem = result.stdout
    if not ca_path.is_file() or refresh:
        ca_path.write_text(container_pem, encoding="utf-8", newline="\n")
        print(f"Wrote OpenSearch CA certificate to {ca_path}.")
    elif ca_path.read_text(encoding="utf-8") != container_pem:
        print(
            f"Warning: {ca_path} differs from {settings.compose_project} OpenSearch CA. "
            "Pass --refresh-ca to update it.",
            file=sys.stderr,
        )


def _bootstrap_postgres_roles_and_logins(settings, root: Path) -> None:
    if not settings.database.migration_password:
        raise RuntimeError("Set RECURSION_MIGRATION_PASSWORD in .env before bootstrapping database roles.")
    if not settings.database.admin_password:
        raise RuntimeError("Set RECURSION_POSTGRES_PASSWORD in .env before bootstrapping database roles.")

    bootstrap_sql = (root / "migrations" / "bootstrap_roles.sql").read_text(encoding="utf-8")
    _run_compose(
        settings,
        root,
        [
            "exec",
            "-T",
            "-e",
            "RECURSION_MIGRATION_PASSWORD",
            "postgres",
            "psql",
            "-X",
            "-U",
            "recursion_admin",
            "-d",
            settings.database.database,
        ],
        input_text=bootstrap_sql,
    )

    dsn_roles = (
        ("report_catalog_dsn", settings.database.report_catalog_dsn, ("ar_control", "ar_identity")),
        ("knowledge_dsn", settings.database.knowledge_dsn, ("ar_control",)),
        ("research_dsn", settings.database.research_dsn, ("ar_control", "ar_research")),
        ("ranking_dsn", settings.database.ranking_dsn, ("ar_control",)),
        ("evaluator_dsn", settings.database.evaluator_dsn, ("ar_evaluator",)),
        ("importer_dsn", settings.database.importer_dsn, ("ar_benchmark_importer",)),
        ("report_publisher_dsn", settings.database.report_publisher_dsn, ("ar_control",)),
    )
    import psycopg
    from psycopg import sql

    admin_dsn = (
        f"postgresql://recursion_admin@127.0.0.1:{settings.database.port}/{settings.database.database}"
    )
    with psycopg.connect(
        admin_dsn,
        password=settings.database.admin_password,
        autocommit=True,
        connect_timeout=10,
    ) as conn:
        for label, dsn, roles in dsn_roles:
            if not dsn:
                continue
            parsed = urlsplit(dsn)
            username = parsed.username
            password = parsed.password
            if not username or not password:
                print(f"Skipping {label}: DSN omits username or password.", file=sys.stderr)
                continue
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (username,)).fetchone()
            if exists is None:
                conn.execute(
                    sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(
                        sql.Identifier(username),
                        sql.Literal(password),
                    )
                )
            priv = conn.execute("""
                SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication OR NOT rolcanlogin
                FROM pg_roles WHERE rolname = %s
            """, (username,)).fetchone()
            if priv != (False,):
                raise RuntimeError(f"Database login {username!r} has unexpected elevated privileges.")
            for role in roles:
                conn.execute(
                    sql.SQL("GRANT {} TO {}").format(sql.Identifier(role), sql.Identifier(username))
                )
    print("Verified PostgreSQL base roles and scoped logins.")


def _bootstrap_opensearch_roles(settings, root: Path) -> None:
    targets: list[tuple[str, str, list[str]]] = []
    if settings.search.benchmark_password:
        targets.append(("benchmark", settings.search.benchmark_password, ["recursion_benchmark"]))
    if settings.search.api_password:
        targets.append(("campaign", settings.search.api_password, ["recursion_campaign"]))
    if settings.search.evaluator_password:
        targets.append(("development-review", settings.search.evaluator_password, ["recursion_development_review"]))
    if settings.search.knowledge_password:
        targets.append(("knowledge", settings.search.knowledge_password, ["recursion_knowledge"]))

    for kind, password, roles in targets:
        _run_compose(
            settings,
            root,
            ["exec", "-T", "opensearch", "sh", "/run/recursion/bootstrap-benchmark.sh", kind],
            input_text=json.dumps({"password": password, "opendistro_security_roles": roles}),
        )
    if (
        settings.search.research_password
        and settings.worker_workspace_id
        and settings.worker_project_id
    ):
        _run_compose(
            settings,
            root,
            [
                "exec",
                "-T",
                "opensearch",
                "sh",
                "/run/recursion/bootstrap-benchmark.sh",
                "research",
                settings.worker_workspace_id,
                settings.worker_project_id,
            ],
            input_text=json.dumps({
                "password": settings.search.research_password,
                "opendistro_security_roles": ["recursion_research"],
            }),
        )
    print("Verified OpenSearch scoped roles and credentials.")


def _bootstrap_minio_storage(settings, root: Path) -> None:
    if not (settings.storage.root_access_key and settings.storage.root_secret_key):
        raise RuntimeError("Set RECURSION_S3_ACCESS_KEY and RECURSION_S3_SECRET_KEY in .env.")
    _run_compose(settings, root, ["run", "--rm", "--no-deps", "storage-init"])

    worker_identities = [
        (
            "recursion-knowledge-objects",
            settings.storage.knowledge_access_key,
            settings.storage.knowledge_secret_key,
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:GetObjectVersion"],
                        "Resource": ["arn:aws:s3:::ar-sources/*"],
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetBucketVersioning"],
                        "Resource": ["arn:aws:s3:::ar-sources"],
                    },
                ],
            },
        ),
        (
            "recursion-ranking-objects",
            settings.storage.ranking_access_key,
            settings.storage.ranking_secret_key,
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:GetObjectVersion"],
                        "Resource": ["arn:aws:s3:::ar-sources/*", "arn:aws:s3:::ar-artifacts/*"],
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["s3:PutObject"],
                        "Resource": ["arn:aws:s3:::ar-artifacts/*"],
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetBucketVersioning"],
                        "Resource": ["arn:aws:s3:::ar-sources", "arn:aws:s3:::ar-artifacts"],
                    },
                ],
            },
        ),
        (
            "recursion-report-objects",
            settings.storage.report_access_key,
            settings.storage.report_secret_key,
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:GetObjectVersion"],
                        "Resource": [
                            "arn:aws:s3:::ar-artifacts/*",
                            "arn:aws:s3:::ar-final-evidence/*",
                            "arn:aws:s3:::ar-reports/*",
                        ],
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["s3:PutObject"],
                        "Resource": ["arn:aws:s3:::ar-reports/*"],
                    },
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetBucketVersioning"],
                        "Resource": [
                            "arn:aws:s3:::ar-artifacts",
                            "arn:aws:s3:::ar-final-evidence",
                            "arn:aws:s3:::ar-reports",
                        ],
                    },
                ],
            },
        ),
    ]
    provision_items = [
        {"policy_name": policy_name, "access_key": ak, "secret_key": sk, "policy": policy}
        for policy_name, ak, sk, policy in worker_identities
        if ak and sk and ak not in (settings.storage.root_access_key, settings.storage.api_access_key)
    ]
    if provision_items:
        script = "\n".join((
            "import json, os, subprocess, sys",
            "from pathlib import Path",
            "from tempfile import TemporaryDirectory",
            "items = json.load(sys.stdin)",
            "endpoint = 'http://object-store:9000'",
            "root_ak = os.environ['RECURSION_S3_ACCESS_KEY']",
            "root_sk = os.environ['RECURSION_S3_SECRET_KEY']",
            "with TemporaryDirectory() as d:",
            "  subprocess.run(['mc', '--config-dir', d, 'alias', 'set', 'local', endpoint, root_ak, root_sk, '--api', 'S3v4', '--path', 'on'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
            "  for item in items:",
            "    pp = Path(d) / f\"{item['policy_name']}.json\"",
            "    pp.write_text(json.dumps(item['policy']), encoding='utf-8')",
            "    subprocess.run(['mc', '--config-dir', d, 'admin', 'user', 'add', 'local', item['access_key'], item['secret_key']], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
            "    subprocess.run(['mc', '--config-dir', d, 'admin', 'policy', 'create', 'local', item['policy_name'], str(pp)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
            "    subprocess.run(['mc', '--config-dir', d, 'admin', 'policy', 'attach', 'local', item['policy_name'], '--user', item['access_key']], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
        ))
        _run_compose(
            settings,
            root,
            [
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "--entrypoint",
                "python",
                "storage-init",
                "-c",
                script,
            ],
            input_text=json.dumps(provision_items),
        )
    print("Verified MinIO buckets, versioning, and scoped API/worker storage policies.")


def cmd_setup(args) -> int:
    root = repo_root()
    from . import primary_profile

    try:
        if primary_profile.selected(root):
            if getattr(args, "rehearse_migration", False):
                revision = primary_profile.migrate(root, rehearse=True)
                print(f"Validated the pending migration and rolled it back. Selected primary remains at {revision}.")
                return 0
            if not args.migrate:
                print("The existing promoted database is already initialized. Use research dev up or run setup --migrate for a verified primary upgrade.", file=sys.stderr)
                return 1
            print(f"Selected Recursion primary database verified at {primary_profile.migrate(root)}.")
            return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Primary profile: {error}", file=sys.stderr)
        return 1
    if getattr(args, "rehearse_migration", False):
        print("Migration rehearsal requires the explicitly selected primary database.", file=sys.stderr)
        return 1
    print("Checking local toolchain prerequisites...")
    for binary in ("uv", "node", "npm", "docker"):
        if not shutil.which(binary):
            print(f"Missing required prerequisite: {binary}", file=sys.stderr)
            return 1
    comp = subprocess.run(["docker", "compose", "version"], capture_output=True, text=True, check=False)
    if comp.returncode != 0:
        print("Docker Compose v2 plugin (`docker compose`) is required.", file=sys.stderr)
        return 1
    eng = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True, check=False)
    if eng.returncode != 0:
        print("Docker Desktop engine is not reachable. Start Docker Desktop and retry.", file=sys.stderr)
        return 1

    env_path = root / ".env"
    if not env_path.is_file():
        print(
            "Missing .env file. Copy .env.example to .env and configure local development credentials before running setup.",
            file=sys.stderr,
        )
        return 1

    settings = load_dev_settings(root)
    web_dir = root / "apps" / "web"
    if args.install_web or not (web_dir / "node_modules").is_dir():
        print("Installing locked frontend dependencies (npm ci)...")
        subprocess.run(
            [_npm_executable(), "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
            cwd=web_dir,
            env=build_web_process_environment(settings),
            check=True,
        )

    _ensure_infra_running(settings, root, reconcile=True)
    _sync_opensearch_ca(settings, root, refresh=args.refresh_ca)
    _bootstrap_minio_storage(settings, root)
    _bootstrap_postgres_roles_and_logins(settings, root)
    _bootstrap_opensearch_roles(settings, root)

    current_rev, head_rev, db_err = check_alembic_schema(settings, root)
    if db_err:
        print(f"Schema check failed: {db_err}", file=sys.stderr)
        return 1
    if current_rev != head_rev:
        if args.migrate:
            print(f"Applying migrations ({current_rev or 'empty'} -> {head_rev}) on {settings.compose_project}...")
            mig_env = dict(os.environ)
            mig_env.update({
                "RECURSION_POSTGRES_HOST": settings.database.host,
                "RECURSION_POSTGRES_PORT": str(settings.database.port),
                "RECURSION_POSTGRES_DB": settings.database.database,
                "RECURSION_MIGRATION_USER": settings.database.migration_user,
                "RECURSION_MIGRATION_PASSWORD": settings.database.migration_password,
            })
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=root,
                env=mig_env,
                check=True,
            )
        else:
            print(
                f"Database schema is at {current_rev or 'empty'} (head is {head_rev}). "
                "Run `uv run --locked --all-extras alembic upgrade head` or re-run with `--migrate`."
            )
    else:
        print(f"Database schema is up to date ({head_rev}).")

    print("Development setup complete.")
    return 0


def cmd_worker(args) -> int:
    root = repo_root()
    worker = resolve_worker(args.name)
    settings = load_dev_settings(root)
    workspace_id = (args.workspace_id or settings.worker_workspace_id).strip()
    project_id = (args.project_id or settings.worker_project_id).strip()
    shared = getattr(args, "shared_projects", False)
    if shared and (worker.name != "repository-fixture" or args.project_id):
        print("--shared-projects requires repository-fixture and a workspace ID, without an explicit project.",
              file=sys.stderr)
        return 2
    if not workspace_id or (not project_id and not shared):
        print(
            "Worker scope is required. Pass --workspace-id and --project-id or set "
            "RECURSION_WORKER_WORKSPACE_ID and RECURSION_WORKER_PROJECT_ID in .env.",
            file=sys.stderr,
        )
        return 2
    try:
        UUID(workspace_id)
        if not shared:
            UUID(project_id)
    except ValueError:
        print("Workspace and project IDs must be valid UUIDs.", file=sys.stderr)
        return 2

    worker_env = build_worker_process_environment(settings, worker.role)  # type: ignore[arg-type]
    # Validate prerequisites per worker role
    if worker.role == "knowledge":
        ok_db, msg = check_postgres_login(worker_env.get("RECURSION_KNOWLEDGE_DSN", ""), expected_role="ar_control")
        if not ok_db:
            print(f"Knowledge worker DB prerequisite failed: {msg}", file=sys.stderr)
            return 1
        ok_os, os_msg = check_opensearch_tls(
            worker_env.get("RECURSION_KNOWLEDGE_OPENSEARCH_URL", ""),
            worker_env.get("RECURSION_KNOWLEDGE_OPENSEARCH_USERNAME", ""),
            worker_env.get("RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD", ""),
            worker_env.get("RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE", ""),
            path="/",
        )
        if not ok_os:
            print(f"Knowledge worker OpenSearch prerequisite failed: {os_msg}", file=sys.stderr)
            return 1
        ok_s3, s3_msg = check_minio_storage(
            worker_env.get("RECURSION_API_S3_ENDPOINT", ""),
            worker_env.get("RECURSION_API_S3_ACCESS_KEY", ""),
            worker_env.get("RECURSION_API_S3_SECRET_KEY", ""),
            buckets=("ar-sources",),
        )
        if not ok_s3:
            print(f"Knowledge worker MinIO prerequisite failed: {s3_msg}", file=sys.stderr)
            return 1
    elif worker.role == "campaigns":
        ok_db, msg = check_postgres_login(worker_env.get("RECURSION_RANKING_DSN", ""), expected_role="ar_control")
        if not ok_db:
            print(f"Campaign ranking worker DB prerequisite failed: {msg}", file=sys.stderr)
            return 1
        ok_s3, s3_msg = check_minio_storage(
            worker_env.get("RECURSION_RANKING_S3_ENDPOINT", ""),
            worker_env.get("RECURSION_RANKING_S3_ACCESS_KEY", ""),
            worker_env.get("RECURSION_RANKING_S3_SECRET_KEY", ""),
            buckets=("ar-sources", "ar-artifacts"),
        )
        if not ok_s3:
            print(f"Campaign ranking worker MinIO prerequisite failed: {s3_msg}", file=sys.stderr)
            return 1
    elif worker.role == "reports":
        ok_db, msg = check_postgres_login(worker_env.get("RECURSION_REPORT_PUBLISHER_DSN", ""), expected_role="ar_control")
        if not ok_db:
            print(f"Report publisher DB prerequisite failed: {msg}", file=sys.stderr)
            return 1
        ok_s3, s3_msg = check_minio_storage(
            worker_env.get("RECURSION_REPORT_S3_ENDPOINT", ""),
            worker_env.get("RECURSION_REPORT_S3_ACCESS_KEY", ""),
            worker_env.get("RECURSION_REPORT_S3_SECRET_KEY", ""),
            buckets=("ar-artifacts", "ar-final-evidence", "ar-reports"),
        )
        if not ok_s3:
            print(f"Report publisher MinIO prerequisite failed: {s3_msg}", file=sys.stderr)
            return 1
    elif worker.role == "research":
        if not worker_env.get("RECURSION_API_MODEL_RUNTIME_CONFIG"):
            print("Research worker requires RECURSION_API_MODEL_RUNTIME_CONFIG or RECURSION_MODEL_RUNTIME_CONFIG.", file=sys.stderr)
            return 1
        ok_db, msg = check_postgres_login(worker_env.get("RECURSION_RESEARCH_DSN", ""), expected_role="ar_research")
        if not ok_db:
            print(f"Research worker DB prerequisite failed: {msg}", file=sys.stderr)
            return 1
        if worker_env.get("RECURSION_RESEARCH_OPENSEARCH_URL"):
            ok_os, os_msg = check_opensearch_tls(
                worker_env.get("RECURSION_RESEARCH_OPENSEARCH_URL", ""),
                "recursion_research",
                worker_env.get("RECURSION_RESEARCH_OPENSEARCH_PASSWORD", ""),
                worker_env.get("RECURSION_RESEARCH_OPENSEARCH_CA_FILE", ""),
                path="/",
            )
            if not ok_os:
                print(
                    f"Research worker OpenSearch prerequisite failed: {os_msg} "
                    "(ensure RECURSION_WORKER_WORKSPACE_ID/PROJECT_ID were set when running `research dev setup`)",
                    file=sys.stderr,
                )
                return 1
    elif worker.role == "repository-fixture":
        ok_db, msg = check_postgres_login(worker_env.get("RECURSION_API_REPORT_CATALOG_DSN", ""), expected_role="ar_control")
        if not ok_db:
            print(f"Repository fixture worker DB prerequisite failed: {msg}", file=sys.stderr)
            return 1

    cmd = [
        sys.executable,
        str(root / worker.script_relpath),
        *worker.args,
        "--workspace-id",
        workspace_id,
        *(["--shared-projects"] if shared else ["--project-id", project_id]),
    ]
    worker_scope = f"workspace {workspace_id}" if shared else f"{workspace_id}/{project_id}"
    print(f"Starting {worker.name} worker ({worker.description}) for {worker_scope}...")
    proc = subprocess.Popen(cmd, cwd=str(root), env=worker_env)
    try:
        return proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        try:
            return proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            return proc.wait()


def _wait_http_ready(url: str, *, timeout: float = 30.0) -> tuple[bool, int | None]:
    deadline = time.monotonic() + timeout
    last_status: int | None = None
    while time.monotonic() < deadline:
        status = probe_http_status(url, timeout=1.5)
        last_status = status
        if status is not None and 200 <= status < 400:
            return True, status
        time.sleep(0.4)
    return False, last_status


def _select_startup_workers(settings, requested: str | None, workspace_id: str, project_id: str) -> tuple[list[str], list[str]]:
    """Return (workers_to_start, blocked_notes)."""
    if requested == "none":
        return [], ["workers skipped by --workers=none"]
    if not workspace_id or not project_id:
        return [], ["workers not started (set RECURSION_WORKER_WORKSPACE_ID and RECURSION_WORKER_PROJECT_ID)"]

    if requested and requested != "all":
        names = [resolve_worker(part).name for part in requested.split(",") if part.strip()]
        return names, []

    chosen: list[str] = []
    notes: list[str] = []
    if settings.database.knowledge_dsn and settings.search.knowledge_password and Path(settings.search.ca_file).is_file():
        chosen.append("knowledge")
    else:
        notes.append("knowledge worker skipped (missing DSN, OpenSearch password, or CA cert)")
    if settings.database.report_publisher_dsn and settings.storage.report_access_key and settings.storage.report_secret_key:
        chosen.append("reports")
    else:
        notes.append("reports worker skipped (missing DSN or S3 credentials)")
    if settings.database.ranking_dsn and settings.search.ranking_password and Path(settings.search.ca_file).is_file():
        chosen.append("campaigns")
    else:
        notes.append("campaigns worker skipped (missing DSN, OpenSearch password, or CA cert)")
    if settings.repository_fixture_enabled and settings.database.report_catalog_dsn:
        chosen.append("repository-fixture")
    if (settings.models.api_runtime_config or settings.models.runtime_config) and settings.database.research_dsn:
        chosen.append("research")
    else:
        notes.append("research coordinator worker idle (model runtime config not set)")
    return chosen, notes


def _primary_worker_environment(name, configured, owner_env):
    """Project the opt-in local diagnostic onto the native execution worker only."""
    flag = "RECURSION_LOCAL_NATIVE_TIMING"
    if name == "execution" and owner_env.get(flag) == "1":
        return configured | {flag: "1"}
    return configured


def _research_startup_check(log_dir):
    """Only accept the first completed health sweep from this launch."""
    log = log_dir / "worker-research.log"
    start = log.stat().st_size if log.exists() else 0

    def ready():
        try:
            with log.open("rb") as stream:
                stream.seek(max(start, stream.seek(0, 2) - 65536))
                return b"Research health sweep completed." in stream.read().splitlines()
        except OSError:
            return False

    return ready


def _detach_owner_supervisor(root: Path, settings, args, log_dir: Path) -> int:
    """Let the existing foreground code supervise the app even after CLI exit."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "owner-supervisor.log"
    research_ready = _research_startup_check(log_dir)
    command = [sys.executable, "-B", "-m", "research.cli", "dev", "up"]
    if args.no_infra:
        command.append("--no-infra")
    if args.local_sign_in:
        command.append("--local-sign-in")
    with log_path.open("ab") as log:
        process = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    deadline = time.monotonic() + 135
    while time.monotonic() < deadline and process.poll() is None:
        api_status, _ = probe_http_json(f"http://127.0.0.1:{settings.api_port}/health/ready")
        if api_status == 200 and probe_http_status(f"http://127.0.0.1:{settings.web_port}/") == 200:
            managed = load_supervisor_state(state_dir(settings, root))
            expected = {"api", "web", "worker:knowledge", "worker:research", "worker:execution", "worker:evaluation"}
            if (set(managed) == expected and research_ready()
                    and all(is_owned_process_alive(record)[0] for record in managed.values())):
                print("Recursion is ready. The API, web app, and workers are running in the background.")
                return 0
        time.sleep(0.5)
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=10)
    print("The detached owner supervisor did not become ready. Inspect the owner-supervisor.log.", file=sys.stderr)
    return 1


def cmd_up(args) -> int:
    root = repo_root()
    settings = load_dev_settings(root)
    sup_dir = state_dir(settings, root)
    log_dir = sup_dir / "logs"

    existing = load_supervisor_state(sup_dir)
    for name, record in existing.items():
        alive, _ = is_owned_process_alive(record)
        if alive:
            print(
                f"Managed component {name!r} (PID {record.pid}) is already running. "
                "Run `research dev down` before starting again.",
                file=sys.stderr,
            )
            return 1
    # In particular, never start or reconcile a second Docker stack just to
    # discover that the running app already owns the usual local ports.
    for port_label, port in (("API", settings.api_port), ("Vite", settings.web_port)):
        if is_port_listening("127.0.0.1", port) or not can_bind_loopback(port):
            print(f"Port conflict: 127.0.0.1:{port} ({port_label}) is already in use.", file=sys.stderr)
            return 1

    if existing:
        save_supervisor_state(sup_dir, compose_project=settings.compose_project, records={})

    from . import primary_profile

    primary = None
    try:
        if primary_profile.selected(root):
            if (settings.api_port, settings.web_port) != (18000, 5175):
                raise RuntimeError("The promoted local profile requires the existing API and web ports (18000/5175).")
            if args.workspace_id or args.project_id or args.workers not in (None, "all"):
                raise RuntimeError("The promoted local profile starts its single scoped set of workers; remove worker/scope overrides.")
            if not (root / "apps" / "web" / "node_modules").is_dir():
                raise RuntimeError("Frontend dependencies are missing; no infrastructure changes were made.")
            if args.detach:
                from ..api.settings import merge_environment

                config = merge_environment()
                if (config.get("RECURSION_ENABLE_AUTOMATIC_PYTHON_ENROLLMENT") == "1"
                        and config.get("RECURSION_ENABLE_PYTHON_HOT_STORAGE") == "1"):
                    return _detach_owner_supervisor(root, settings, args, log_dir)
            primary = primary_profile.prepare(root, start_infra=not args.no_infra)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Primary database startup blocked: {error}", file=sys.stderr)
        return 1

    if primary is None:
        if not args.no_infra:
            _ensure_infra_running(settings, root, reconcile=True)
        current_rev, head_rev, db_err = check_alembic_schema(settings, root)
    else:
        current_rev = primary["PRIMARY_REVISION"]
        head_rev = primary_profile.REVISION
        db_err = None
    if db_err:
        print(f"Database check failed: {db_err}", file=sys.stderr)
        return 1
    if current_rev != head_rev:
        detail = ("Shared Python approval discovery is disabled. Stop the app and run research dev setup --migrate."
                  if primary is not None else
                  "Run `uv run --locked --all-extras alembic upgrade head` (or `research dev setup --migrate`).")
        print(f"Warning: database schema is at {current_rev or 'empty'}, head is {head_rev}. {detail}",
              file=sys.stderr)
        if primary is None and not args.allow_unmigrated:
            return 1

    web_dir = root / "apps" / "web"
    if not (web_dir / "node_modules").is_dir():
        print("Frontend dependencies missing in apps/web/node_modules. Run `research dev setup` first.", file=sys.stderr)
        return 1

    records: dict[str, ManagedProcessRecord] = {}
    children: dict[str, subprocess.Popen[bytes]] = {}
    job = None if args.detach else ForegroundProcessJob()
    cleaned_up = False

    def shutdown_all() -> None:
        nonlocal cleaned_up
        if cleaned_up:
            return
        cleaned_up = True
        for name in reversed(list(records)):
            stop_managed_process(records[name])
        save_supervisor_state(sup_dir, compose_project=settings.compose_project, records={})
        if job is not None:
            job.close()

    def _spawn(name: str, cmd: Sequence[str], *, cwd: Path, env: dict[str, str]) -> None:
        proc, rec = spawn_managed_process(name, cmd, cwd=cwd, env=env, log_dir=log_dir)
        children[name] = proc
        records[name] = rec
        if job is not None:
            job.assign(proc.pid)
        save_supervisor_state(sup_dir, compose_project=settings.compose_project, records=records)

    stop_requested = False
    storage_refresh_pool = None
    previous_handlers: dict[int, object] = {}

    def _request_stop(_signum, _frame) -> None:
        nonlocal stop_requested
        stop_requested = True

    if not args.detach:
        for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                previous_handlers[int(sig)] = signal.getsignal(sig)
                signal.signal(sig, _request_stop)

    try:
        api_cmd = [
            sys.executable,
            "-m",
            "research.development.api_reloader",
            "--app",
            "research.api.bootstrap:create_app_from_env",
            "--reload-dir",
            str(root / "src" / "research"),
            "--host",
            settings.api_host,
            "--port",
            str(settings.api_port),
        ]
        local_sign_in_enabled = settings.local_sign_in or getattr(args, "local_sign_in", False)
        api_env = build_api_process_environment(settings)
        if local_sign_in_enabled:
            api_env["RECURSION_LOCAL_SIGN_IN"] = "1"
        if primary is not None:
            api_cmd = [sys.executable, "-B", "-m", "uvicorn", primary["PRIMARY_API_APP"],
                       "--factory", "--host", "127.0.0.1", "--port", "18000", "--no-access-log"]
            api_env = primary["PRIMARY_API_ENV"]
            local_sign_in_enabled = True
        if os.environ.get("RECURSION_LOCAL_READINESS_TIMING") == "1":
            api_env["RECURSION_LOCAL_READINESS_TIMING"] = "1"
        _spawn("api", api_cmd, cwd=root, env=api_env)

        web_cmd = _web_dev_command(settings, web_dir)
        web_env = build_web_process_environment(settings)
        _spawn("web", web_cmd, cwd=web_dir, env=web_env)

        if primary is not None:
            worker_names, worker_notes = [], []
            research_ready = _research_startup_check(log_dir)
            for name, arguments, worker_env in primary["PRIMARY_WORKERS"]:
                _spawn(f"worker:{name}", [sys.executable, "-B", *arguments], cwd=root,
                       env=_primary_worker_environment(name, worker_env, os.environ))
                worker_names.append(name)
        else:
            ws_id = (args.workspace_id or settings.worker_workspace_id).strip()
            proj_id = (args.project_id or settings.worker_project_id).strip()
            worker_names, worker_notes = _select_startup_workers(settings, args.workers, ws_id, proj_id)
            shared_research = getattr(args, "shared_research_projects", False)
            if shared_research and ws_id and not proj_id and args.workers != "none":
                requested = (args.workers or "all").split(",")
                if ("all" in requested or "repository-fixture" in requested) and settings.repository_fixture_enabled and settings.database.report_catalog_dsn:
                    worker_names.append("repository-fixture")
            for name in worker_names:
                worker = resolve_worker(name)
                w_cmd = [
                    sys.executable,
                    str(root / worker.script_relpath),
                    *worker.args,
                    "--workspace-id",
                    ws_id,
                    *(["--shared-projects"] if shared_research and worker.name == "repository-fixture"
                      else ["--project-id", proj_id]),
                ]
                w_env = build_worker_process_environment(settings, worker.role)  # type: ignore[arg-type]
                _spawn(f"worker:{worker.name}", w_cmd, cwd=root, env=w_env)

        api_live, _ = _wait_http_ready(f"http://127.0.0.1:{settings.api_port}/health/live", timeout=30.0)
        if primary is not None and api_live:
            _wait_http_ready(f"http://127.0.0.1:{settings.api_port}/health/ready", timeout=25.0)
        api_ready_status, api_ready_body = probe_http_json(f"http://127.0.0.1:{settings.api_port}/health/ready")
        web_ready, _ = _wait_http_ready(f"http://127.0.0.1:{settings.web_port}/", timeout=30.0)

        if stop_requested:
            print("\nStopping Recursion development processes...")
            shutdown_all()
            return 0

        if primary is not None and api_ready_status == 200 and web_ready:
            deadline = time.monotonic() + 90
            while not research_ready():
                if (stop_requested or time.monotonic() >= deadline
                        or any(child.poll() is not None for child in children.values())):
                    stopped = [name for name, child in children.items() if child.poll() is not None]
                    print("Startup process exited: " + ", ".join(stopped) if stopped else
                          "The research worker did not complete its initial health check.", file=sys.stderr)
                    shutdown_all()
                    return 1
                time.sleep(0.5)
        dead_workers = [name for name, child in children.items() if name.startswith("worker:") and child.poll() is not None]
        if not api_live or not web_ready or (primary is not None and (api_ready_status != 200 or dead_workers)):
            if dead_workers:
                print("Required workers exited: " + ", ".join(dead_workers), file=sys.stderr)
            print("One or more core dev servers failed to become ready. Check `research dev logs`.", file=sys.stderr)
            shutdown_all()
            return 1

        print(f"\nRecursion local development stack ({settings.compose_project}):")
        print(f"  Frontend (Vite HMR):  http://{settings.web_host}:{settings.web_port}")
        print(f"  Backend (FastAPI):    http://{settings.api_host}:{settings.api_port} (ready={api_ready_status == 200})")
        if api_ready_status != 200 and api_ready_body:
            print(f"    API readiness note: {api_ready_body.get('detail', api_ready_status)}")
        target = (f"127.0.0.1:{primary['PRIMARY_DB_PORT']}/{primary_profile.DATABASE}" if primary is not None
                  else f"{settings.database.host}:{settings.database.port}/{settings.database.database}")
        print(f"  PostgreSQL:           {target} (schema={current_rev})")
        print(f"  OpenSearch:           https://127.0.0.1:{settings.search.port}")
        print(f"  MinIO:                {settings.storage.endpoint}")
        print(f"  Auth mode:            {'loopback dev session' if local_sign_in_enabled else 'manual HS256 bearer token'}")
        objective_mode = ("LiteLLM for local objectives" if api_env.get("RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS") == "1"
                          else settings.models.mode)
        print(f"  Model mode:           {objective_mode} (hosted_embeddings={settings.models.enable_hosted_embeddings})")
        if worker_names:
            print(f"  Workers running:      {', '.join(worker_names)}")
        for note in worker_notes:
            print(f"  Unavailable/skipped:  {note}")

        if args.detach:
            print("\nRunning detached. Inspect with `research dev status` or stop with `research dev down`.")
            return 0

        print("\nSupervising processes. Press Ctrl+C to stop gracefully.")
        reported_worker_exits: set[str] = set()
        storage_tick = primary.get("PRIMARY_PYTHON_STORAGE_TICK") if primary is not None else None
        next_storage_refresh = time.monotonic() + 10
        storage_refresh = None
        if callable(storage_tick):
            # One in-process task in the authenticated owner supervisor. Never
            # block its process health/stop loop on DB discovery or MinIO.
            storage_refresh_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recursion-owner-storage")
        while not stop_requested:
            if storage_refresh is not None and storage_refresh.done():
                try:
                    storage_refresh.result()
                except Exception:
                    print("Scoped Python storage refresh deferred.", file=sys.stderr)
                storage_refresh = None
                next_storage_refresh = time.monotonic() + 10
            if storage_refresh_pool is not None and storage_refresh is None and time.monotonic() >= next_storage_refresh:
                storage_refresh = storage_refresh_pool.submit(storage_tick)
            for core_name in ("api", "web"):
                code = children[core_name].poll()
                if code is not None:
                    print(f"\nCore process {core_name!r} exited unexpectedly with code {code}. Stopping stack.", file=sys.stderr)
                    shutdown_all()
                    return 1
            for child_name, child_proc in children.items():
                if child_name.startswith("worker:") and child_name not in reported_worker_exits:
                    w_code = child_proc.poll()
                    if w_code is not None:
                        reported_worker_exits.add(child_name)
                        print(
                            f"\nWorker {child_name} exited with code {w_code}. Inspect `research dev logs {child_name}`.",
                            file=sys.stderr,
                        )
            time.sleep(0.5)
        print("\nStopping Recursion development processes...")
        shutdown_all()
        return 0
    except KeyboardInterrupt:
        print("\nStopping Recursion development processes...")
        shutdown_all()
        return 0
    except Exception:
        shutdown_all()
        raise
    finally:
        if storage_refresh_pool is not None:
            storage_refresh_pool.shutdown(wait=False, cancel_futures=True)
        for sig_num, handler in previous_handlers.items():
            signal.signal(sig_num, handler)  # type: ignore[arg-type]


def cmd_status(_args) -> int:
    root = repo_root()
    settings = load_dev_settings(root)
    sup_dir = state_dir(settings, root)
    records = load_supervisor_state(sup_dir)
    ps = compose_ps_status(settings, root)

    print(f"Compose project: {settings.compose_project}")
    print("Infrastructure:")
    for svc in INFRA_SERVICES:
        info = ps.get(svc)
        if info:
            print(f"  - {svc}: {info.get('state')} ({info.get('health') or 'no healthcheck'})")
        else:
            print(f"  - {svc}: stopped / absent")

    live_code = probe_http_status(f"http://127.0.0.1:{settings.api_port}/health/live")
    ready_code, ready_body = probe_http_json(f"http://127.0.0.1:{settings.api_port}/health/ready")
    web_code = probe_http_status(f"http://127.0.0.1:{settings.web_port}/")
    print("Applications:")
    print(f"  - api (127.0.0.1:{settings.api_port}): live={live_code or 'down'}, ready={ready_code or 'down'}")
    if ready_code and ready_code != 200 and ready_body:
        print(f"      detail: {ready_body.get('detail')}")
    print(f"  - web (127.0.0.1:{settings.web_port}): http={web_code or 'down'}")
    if live_code == 200:
        snapshot = root / "docs" / "api" / "openapi.json"
        try:
            expected_contract = json.loads(snapshot.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print("API contract: checkout snapshot unavailable")
        else:
            code, served_contract = probe_http_json(f"http://127.0.0.1:{settings.api_port}/openapi.json")
            if code != 200 or not isinstance(served_contract, dict) or "openapi" not in served_contract:
                print("API contract: live OpenAPI unavailable")
            elif served_contract != expected_contract:
                print("API contract: live OpenAPI differs from the checkout. Check which version the server is running.")
            else:
                print("API contract: live OpenAPI matches the checkout")

    from . import primary_profile
    try:
        if primary_profile.selected(root):
            db_port, current_rev = primary_profile.inspect_database(root)
            print(f"Primary database: 127.0.0.1:{db_port}/{primary_profile.DATABASE}")
            head_rev, db_err = primary_profile.REVISION, None
        else:
            current_rev, head_rev, db_err = check_alembic_schema(settings, root)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        current_rev, head_rev, db_err = None, None, str(error)
    if db_err:
        print(f"Database schema: unavailable ({db_err})")
    else:
        compat = ("compatible" if current_rev == head_rev else
                  "compatible; shared Python resolver migration pending"
                  if primary_profile.selected(root) and current_rev in primary_profile.COMPATIBLE_REVISIONS
                  else "migration required")
        print(f"Database schema: {current_rev or 'empty'} / head={head_rev} ({compat})")

    print("Supervised host processes:")
    if not records:
        print("  (none recorded)")
    else:
        # A restricted status reader may be unable to inspect healthy processes.
        # Only the owner lifecycle commands should change the supervisor file.
        for name, record in records.items():
            _, reason = is_owned_process_alive(record)
            print(f"  - {name}: pid={record.pid} status={reason}")
    return 0


def cmd_doctor(_args) -> int:
    root = repo_root()
    from . import primary_profile
    try:
        if primary_profile.selected(root):
            try:
                port, revision = primary_profile.inspect_database(root)
            except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                print(f"[ERROR] primary database: {error}")
                return 1
            code, body = probe_http_json("http://127.0.0.1:18000/health/ready")
            web = probe_http_status("http://127.0.0.1:5175/")
            records = load_supervisor_state(state_dir(load_dev_settings(root), root))
            required = {"worker:knowledge", "worker:research", "worker:execution", "worker:evaluation"}
            running = {name for name, record in records.items() if is_owned_process_alive(record)[0]}
            print(f"[OK   ] primary database: 127.0.0.1:{port}/{primary_profile.DATABASE}, schema {revision}; historical fence verified")
            print(f"[{'OK   ' if code == 200 and web == 200 else 'ERROR'}] API ready={code or 'down'}, frontend={web or 'down'}")
            if required - running:
                print("[ERROR] required workers not running: " + ", ".join(sorted(required - running)))
            else:
                print("[OK   ] required worker processes are running (process check only)")
            print("[INFO ] Project-level worker readiness and heartbeat freshness were not checked.")
            return 0 if code == 200 and web == 200 and required <= running else 1
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"[ERROR] primary profile: {error}")
        return 1
    results = run_doctor(root)
    has_error = False
    for item in results:
        tag = item.status.upper()
        if item.status == "error":
            has_error = True
        print(f"[{tag:<5}] {item.name:<22} {item.detail}")
    return 1 if has_error else 0


def cmd_logs(args) -> int:
    root = repo_root()
    settings = load_dev_settings(root)
    log_dir = state_dir(settings, root) / "logs"

    if args.service in INFRA_SERVICES:
        cmd = [*compose_base_command(settings, root), "logs", "--tail", str(args.tail)]
        if args.follow:
            cmd.append("-f")
        cmd.append(args.service)
        return subprocess.run(cmd, cwd=root, env=compose_infra_environment(settings), check=False).returncode

    if args.service:
        safe = args.service.replace(":", "-").replace("/", "-")
        target = log_dir / f"{safe}.log"
        if not target.is_file():
            target = log_dir / f"worker-{safe}.log"
        if not target.is_file():
            print(f"No log file found for {args.service!r} in {log_dir}.", file=sys.stderr)
            return 1
        for line in tail_file(target, args.tail):
            print(line)
        return 0

    if not log_dir.is_dir():
        print("No supervised process logs found yet.")
        return 0
    for path in sorted(log_dir.glob("*.log")):
        print(f"=== {path.name} ===")
        for line in tail_file(path, args.tail):
            print(line)
    return 0


def cmd_down(args) -> int:
    root = repo_root()
    settings = load_dev_settings(root)
    sup_dir = state_dir(settings, root)
    records = load_supervisor_state(sup_dir)
    if not records:
        print("No supervised host processes recorded.")
    else:
        for name, record in reversed(list(records.items())):
            outcome = stop_managed_process(record)
            print(f"  - {name} (PID {record.pid}): {outcome}")
        save_supervisor_state(sup_dir, compose_project=settings.compose_project, records={})

    if args.infra:
        from . import primary_profile
        if primary_profile.selected(root):
            print("App stopped. Promoted database and shared storage/search left running; no legacy containers were touched.")
            return 0
        print(f"Stopping {settings.compose_project} Docker infrastructure (preserving volumes)...")
        _run_compose(settings, root, ["stop", *INFRA_SERVICES])
    return 0
