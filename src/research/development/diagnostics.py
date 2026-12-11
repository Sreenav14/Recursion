"""Secret-free diagnostics for local Recursion development."""

from __future__ import annotations

import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.client import HTTPSConnection
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from ..api.settings import RuntimeSettings, validate_api_settings
from .configuration import INFRA_SERVICES, compose_base_command, compose_infra_environment, load_dev_settings, repo_root

CheckLevel = Literal["ok", "warn", "error"]


@dataclass(frozen=True)
class DiagnosticResult:
    name: str
    status: CheckLevel
    detail: str


def is_port_listening(host: str, port: int, *, timeout: float = 0.5) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def can_bind_loopback(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def compose_ps_status(settings: RuntimeSettings, root: Path | None = None) -> dict[str, dict[str, str]]:
    """Return service -> {state, health} for the configured Compose project."""
    resolved_root = root if root is not None else repo_root()
    cmd = [*compose_base_command(settings, resolved_root), "ps", "--format", "json"]
    try:
        result = subprocess.run(
            cmd,
            cwd=resolved_root,
            env=compose_infra_environment(settings),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if result.returncode != 0:
        return {}
    rows: list[dict] = []
    raw = result.stdout.strip()
    if not raw:
        return {}
    if raw.startswith("["):
        try:
            rows = json.loads(raw)
        except ValueError:
            rows = []
    else:
        for line in raw.splitlines():
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    status_map: dict[str, dict[str, str]] = {}
    for row in rows:
        service = str(row.get("Service", ""))
        if service:
            status_map[service] = {
                "state": str(row.get("State", "")),
                "health": str(row.get("Health", "")),
                "publishers": str(row.get("Publishers", "")),
            }
    return status_map


def probe_http_json(url: str, *, timeout: float = 2.0) -> tuple[int | None, dict | None]:
    try:
        request = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            try:
                return response.status, json.loads(body)
            except ValueError:
                return response.status, None
    except urllib.error.HTTPError as error:
        return error.code, None
    except (urllib.error.URLError, OSError, TimeoutError):
        return None, None


def probe_http_status(url: str, *, timeout: float = 2.0) -> int | None:
    try:
        request = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except (urllib.error.URLError, OSError, TimeoutError):
        return None


def check_alembic_schema(settings: RuntimeSettings, root: Path | None = None) -> tuple[str | None, str | None, str | None]:
    """Return (current_rev, head_rev, error_message) without exposing credentials."""
    resolved_root = root if root is not None else repo_root()
    try:
        from alembic.config import Config
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory
        from sqlalchemy import URL, create_engine, pool
    except ImportError as error:
        return None, None, f"alembic/sqlalchemy not installed ({error.name})"

    cfg = Config(str(resolved_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(resolved_root / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    head_rev = script.get_current_head()

    if not settings.database.migration_password:
        return None, head_rev, "RECURSION_MIGRATION_PASSWORD is not set"

    url = URL.create(
        "postgresql+psycopg",
        username=settings.database.migration_user,
        password=settings.database.migration_password,
        host=settings.database.host,
        port=settings.database.port,
        database=settings.database.database,
    )
    engine = create_engine(url, poolclass=pool.NullPool, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as conn:
            context = MigrationContext.configure(
                conn,
                opts={"version_table_schema": "migration_meta"},
            )
            current_rev = context.get_current_revision()
        return current_rev, head_rev, None
    except Exception as error:
        return None, head_rev, f"PostgreSQL unreachable or auth failed ({type(error).__name__})"
    finally:
        engine.dispose()


def check_postgres_login(dsn: str, *, expected_role: str | None = None) -> tuple[bool, str]:
    if not dsn:
        return False, "DSN not configured"
    try:
        import psycopg
    except ImportError:
        return False, "psycopg is not installed"
    try:
        with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as conn:
            priv = conn.execute("""
                SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
                FROM pg_roles WHERE rolname = session_user
            """).fetchone()
            if priv != (False,):
                return False, "login has disallowed superuser/bypassrls privileges"
            if expected_role:
                conn.execute(f"SET ROLE {expected_role}")
        return True, "ok"
    except Exception as error:
        return False, f"connection/role check failed ({type(error).__name__})"


def check_opensearch_tls(
    url: str,
    username: str,
    password: str,
    ca_file: str,
    *,
    path: str = "/_cluster/health",
) -> tuple[bool, str]:
    if not url:
        return False, "OpenSearch URL not configured"
    if not ca_file or not Path(ca_file).is_file():
        return False, f"CA certificate missing ({ca_file or 'unset'})"
    if not username or not password:
        return False, "OpenSearch credentials not configured"
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return False, "OpenSearch URL must use HTTPS"
    from base64 import b64encode

    ctx = ssl.create_default_context(cafile=ca_file)
    auth = "Basic " + b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    conn = HTTPSConnection(parsed.hostname, parsed.port or 9200, context=ctx, timeout=5)
    try:
        conn.request("GET", path, headers={"Authorization": auth})
        resp = conn.getresponse()
        if 200 <= resp.status < 300:
            return True, f"HTTPS verified ({resp.status})"
        return False, f"HTTP {resp.status} from OpenSearch (check user/password)"
    except ssl.SSLCertVerificationError as error:
        return False, f"TLS verification/hostname mismatch ({error.verify_message})"
    except Exception as error:
        return False, f"OpenSearch TLS probe failed ({type(error).__name__})"
    finally:
        conn.close()


def check_minio_storage(endpoint: str, access_key: str, secret_key: str, *, buckets: tuple[str, ...]) -> tuple[bool, str]:
    if not endpoint or not access_key or not secret_key:
        return False, "S3 endpoint or credentials not configured"
    try:
        from ..api.bootstrap import build_s3_client
    except ImportError as error:
        return False, f"boto3 unavailable ({error.name})"
    s3 = build_s3_client(endpoint, access_key, secret_key, read_timeout=5)
    try:
        for bucket in buckets:
            status = s3.get_bucket_versioning(Bucket=bucket).get("Status")
            if status != "Enabled":
                return False, f"bucket {bucket} versioning is {status!r} (expected Enabled)"
        return True, f"verified versioning for {len(buckets)} bucket(s)"
    except Exception as error:
        return False, f"MinIO check failed ({type(error).__name__})"
    finally:
        close = getattr(s3, "close", None)
        if callable(close):
            close()


def run_doctor(root: Path | None = None) -> list[DiagnosticResult]:
    """Run non-destructive environment, infra, TLS, DB, storage, and worker scope checks."""
    resolved_root = root if root is not None else repo_root()
    results: list[DiagnosticResult] = []

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info[:2] == (3, 13):
        results.append(DiagnosticResult("python", "ok", f"Python {py_ver}"))
    elif sys.version_info >= (3, 11):
        results.append(DiagnosticResult("python", "warn", f"Python {py_ver} (Dockerfile uses 3.13.x)"))
    else:
        results.append(DiagnosticResult("python", "error", f"Python {py_ver} is below >=3.11"))

    for binary in ("uv", "node", "npm", "docker"):
        found = shutil.which(binary)
        if found:
            results.append(DiagnosticResult(binary, "ok", found))
        else:
            results.append(DiagnosticResult(binary, "error", f"{binary} not found in PATH"))

    if shutil.which("docker"):
        comp = subprocess.run(["docker", "compose", "version"], capture_output=True, text=True, check=False)
        if comp.returncode == 0:
            results.append(DiagnosticResult("docker-compose", "ok", comp.stdout.strip()))
        else:
            results.append(DiagnosticResult("docker-compose", "error", "docker compose plugin unavailable"))

        eng = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True, check=False)
        if eng.returncode == 0:
            results.append(DiagnosticResult("docker-engine", "ok", f"Docker Engine {eng.stdout.strip()}"))
        else:
            results.append(DiagnosticResult("docker-engine", "error", "Docker Desktop engine is unreachable"))

    web_modules = resolved_root / "apps" / "web" / "node_modules"
    if web_modules.is_dir():
        results.append(DiagnosticResult("web-deps", "ok", "apps/web/node_modules installed"))
    else:
        results.append(DiagnosticResult("web-deps", "warn", "apps/web/node_modules missing (run `research dev setup`)"))

    env_path = resolved_root / ".env"
    if env_path.is_file():
        results.append(DiagnosticResult("dotenv", "ok", ".env present"))
    else:
        results.append(DiagnosticResult("dotenv", "warn", ".env missing (copy .env.example to .env)"))

    try:
        settings = load_dev_settings(resolved_root)
        validate_api_settings(settings)
        results.append(DiagnosticResult("settings", "ok", f"project={settings.compose_project} mode={settings.api_mode.value}"))
    except Exception as error:
        results.append(DiagnosticResult("settings", "error", str(error)))
        return results

    if settings.database.host == "postgres":
        results.append(DiagnosticResult("postgres-host", "error", "RECURSION_POSTGRES_HOST is 'postgres' in host dev mode; use 127.0.0.1"))
    if settings.models.mode != "fake":
        results.append(DiagnosticResult("model-mode", "warn", f"RECURSION_MODEL_MODE={settings.models.mode} (paid calls require explicit approval)"))
    else:
        results.append(DiagnosticResult("model-mode", "ok", "fake (deterministic zero-spend default)"))
    if settings.models.enable_hosted_embeddings:
        results.append(DiagnosticResult("hosted-embeddings", "warn", "enabled (requires approved zero-cost route)"))
    else:
        results.append(DiagnosticResult("hosted-embeddings", "ok", "disabled by default"))

    if settings.worker_workspace_id or settings.worker_project_id:
        try:
            UUID(settings.worker_workspace_id)
            UUID(settings.worker_project_id)
            results.append(DiagnosticResult("worker-scope", "ok", f"{settings.worker_workspace_id}/{settings.worker_project_id}"))
        except ValueError:
            results.append(DiagnosticResult("worker-scope", "error", "RECURSION_WORKER_WORKSPACE_ID / PROJECT_ID must be valid UUIDs"))
    else:
        results.append(DiagnosticResult("worker-scope", "warn", "worker scope unset (scoped workers will stay idle/unstarted)"))

    ps = compose_ps_status(settings, resolved_root)
    for svc in INFRA_SERVICES:
        info = ps.get(svc)
        if not info:
            results.append(DiagnosticResult(f"infra:{svc}", "warn", f"not running in project {settings.compose_project}"))
        elif info.get("state") == "running" and info.get("health") in ("", "healthy"):
            results.append(DiagnosticResult(f"infra:{svc}", "ok", f"{info['state']} ({info.get('health') or 'no healthcheck'})"))
        else:
            results.append(DiagnosticResult(f"infra:{svc}", "warn", f"state={info.get('state')} health={info.get('health')}"))

    from .configuration import state_dir
    from .supervisor import is_owned_process_alive, load_supervisor_state

    owned_records = load_supervisor_state(state_dir(settings, resolved_root))
    owned_alive = {
        name: is_owned_process_alive(rec)[0]
        for name, rec in owned_records.items()
    }

    # Port checks
    port_targets = (
        ("postgres", settings.database.port, "infra:postgres", None),
        ("opensearch", settings.search.port, "infra:opensearch", None),
        ("object-store", settings.storage.port, "infra:object-store", None),
        ("api", settings.api_port, None, "api"),
        ("web", settings.web_port, None, "web"),
    )
    for label, port, infra_key, sup_key in port_targets:
        listening = is_port_listening("127.0.0.1", port)
        if infra_key and ps.get(label, {}).get("state") == "running":
            results.append(DiagnosticResult(f"port:{label}", "ok" if listening else "error", f"127.0.0.1:{port} ({'listening' if listening else 'not reachable from host'})"))
        elif sup_key and owned_alive.get(sup_key):
            results.append(DiagnosticResult(f"port:{label}", "ok" if listening else "warn", f"127.0.0.1:{port} (owned by supervisor)"))
        elif listening or not can_bind_loopback(port):
            results.append(DiagnosticResult(f"port:{label}", "error", f"127.0.0.1:{port} port conflict (in use by another process)"))
        else:
            results.append(DiagnosticResult(f"port:{label}", "ok", f"127.0.0.1:{port} available"))

    # Postgres + Alembic + scoped API role
    current_rev, head_rev, db_err = check_alembic_schema(settings, resolved_root)
    if db_err:
        results.append(DiagnosticResult("postgres-migration", "error", db_err))
    elif current_rev != head_rev:
        results.append(DiagnosticResult("postgres-schema", "warn", f"schema at {current_rev or 'empty'}, head is {head_rev} (run `uv run --locked --all-extras alembic upgrade head`)"))
    else:
        results.append(DiagnosticResult("postgres-schema", "ok", f"at head {head_rev}"))

    ok_api_db, api_db_msg = check_postgres_login(settings.database.report_catalog_dsn, expected_role="ar_control")
    results.append(DiagnosticResult("postgres-api-login", "ok" if ok_api_db else "error", api_db_msg))

    # OpenSearch TLS
    os_url = f"https://127.0.0.1:{settings.search.port}"
    if settings.search.admin_password:
        ok_os, os_msg = check_opensearch_tls(os_url, "admin", settings.search.admin_password, settings.search.ca_file)
        results.append(DiagnosticResult("opensearch-tls", "ok" if ok_os else "error", os_msg))
    else:
        results.append(DiagnosticResult("opensearch-tls", "warn", "RECURSION_OPENSEARCH_PASSWORD unset; skipped TLS auth probe"))

    # MinIO storage & scoped API policy
    ok_s3, s3_msg = check_minio_storage(
        settings.storage.endpoint,
        settings.storage.api_access_key,
        settings.storage.api_secret_key,
        buckets=("ar-sources", "ar-artifacts", "ar-reports"),
    )
    results.append(DiagnosticResult("minio-api-storage", "ok" if ok_s3 else "error", s3_msg))

    return results
