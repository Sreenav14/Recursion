"""Guarded migration of an externally provisioned, empty A6 PostgreSQL fixture.

Never starts, stops or creates containers; never dispatches a model or claims
a persisted two-round acceptance result. Cleanup belongs to the provisioner.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from research.development.primary_profile import _LOCAL_RUNTIME_LEGACY_OWNER_BINDINGS


ROOT = Path(__file__).resolve().parents[2]
DOCKER = ("docker", "--context", "desktop-linux")
APPROVED_REPO = "postgres@sha256:3a5d537cf82c9dc297fe985add4a7e1111b5c9ec52439073968d0fec9cf1ed08"
HEAD = "0113_registered_cancel"
BOUNDARY = "-- Running upgrade 0111_exact_runtime_project -> 0112_exact_runtime_rls"
LABEL = "recursion.qa.a6"
DATABASE = "recursion_a6_fixture"


def _run(args, payload=None, *, timeout=60):
    result = subprocess.run(args, cwd=ROOT, input=payload, text=True,
                            capture_output=True, timeout=timeout, check=False)
    if result.returncode:
        # PostgreSQL error details may include temporary credentials or SQL.
        state = None
        if "psql" in args:
            match = re.search(r"^(?:psql:<stdin>:[0-9]+:\s+)?(?:ERROR|FATAL):\s+([0-9A-Z]{5}):",
                              result.stderr, re.MULTILINE)
            state = match.group(1) if match else None
        suffix = f" SQLSTATE {state}." if state else ""
        raise RuntimeError("Disposable fixture command failed." + suffix)
    return result.stdout.strip()


def _validate_container_identity(item, *, container_id, nonce, image_id):
    """Common identity, immutable image and ephemeral storage checks."""
    if not (re.fullmatch(r"[0-9a-f]{64}", container_id) and re.fullmatch(r"[0-9a-f]{32}", nonce)):
        raise PermissionError("Expected exact disposable ID and approval nonce.")
    config = item.get("Config") or {}
    host = item.get("HostConfig") or {}
    matches = (
        item.get("Id") == container_id
        and item.get("Name") == f"/recursion-a6-{nonce}"
        and item.get("Image") == image_id
        and (item.get("State") or {}).get("Running") is True
        and (config.get("Labels") or {}).get(LABEL) == nonce
        and (host.get("Memory") or 0) in range(1, 512 * 1024 * 1024 + 1)
        and "/var/lib/postgresql/data" in (host.get("Tmpfs") or {})
        and all(mount.get("Type") == "tmpfs" for mount in item.get("Mounts", []))
        and not host.get("Privileged")
    )
    if not matches:
        raise PermissionError("PostgreSQL target is not the exact unexposed disposable fixture.")


def validate_target(item, *, container_id, nonce, image_id):
    """Fail before any exec unless the SQL target has no network or ports."""
    _validate_container_identity(item, container_id=container_id, nonce=nonce, image_id=image_id)
    host = item.get("HostConfig") or {}
    ports = (item.get("NetworkSettings") or {}).get("Ports") or {}
    if host.get("NetworkMode") != "none" or (host.get("PortBindings") or {}) or any(ports.values()):
        raise PermissionError("PostgreSQL target is not the exact unexposed disposable fixture.")


def migration_stream(sql):
    # Preserve the deployment's exact versioned owner bindings; SQL emitted
    # for DBAPI pyformat uses escaped percent signs, unlike direct psql.
    sql = sql.replace("%%", "%")
    if sql.count(BOUNDARY) != 1 or not sql.strip().startswith("BEGIN;") or not sql.strip().endswith("COMMIT;"):
        raise ValueError("Expected one transactional 0112 migration boundary.")
    return sql.replace(BOUNDARY, _LOCAL_RUNTIME_LEGACY_OWNER_BINDINGS + "\n" + BOUNDARY)


def rehearse(container_id, nonce, *, run=_run):
    if not (re.fullmatch(r"[0-9a-f]{64}", container_id) and re.fullmatch(r"[0-9a-f]{32}", nonce)):
        raise PermissionError("Expected exact disposable ID and approval nonce.")
    item = json.loads(run((*DOCKER, "inspect", "--type", "container", container_id)))
    if not isinstance(item, list) or len(item) != 1 or not isinstance(item[0], dict):
        raise PermissionError("Expected one disposable container.")
    image = run((*DOCKER, "image", "inspect", APPROVED_REPO, "--format", "{{.Id}}|{{json .RepoDigests}}"))
    try:
        image_id, aliases = image.split("|", 1)
        aliases = json.loads(aliases)
    except (TypeError, ValueError):
        raise PermissionError("Cannot verify the cached PostgreSQL image.") from None
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id) or type(aliases) is not list or APPROVED_REPO not in aliases:
        raise PermissionError("Cached PostgreSQL image does not match the approved repository digest.")
    validate_target(item[0], container_id=container_id, nonce=nonce, image_id=image_id)

    psql = (*DOCKER, "exec", "-i", "--user", "postgres", "-e", "LC_ALL=C", container_id,
            "psql", "-XqAt", "-U", "recursion_admin", "-d", DATABASE, "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=verbose")
    empty = ("BEGIN READ ONLY; SELECT current_database() = 'recursion_a6_fixture' AND "
             "to_regnamespace('ar') IS NULL AND "
             "to_regnamespace('migration_meta') IS NULL; ROLLBACK;")
    if run(psql, empty) != "t":
        raise PermissionError("Fixture database is not empty or not selected.")
    rendered = migration_stream(run((sys.executable, "-B", "-m", "alembic", "upgrade", HEAD, "--sql")))
    # Fresh scratch has no shared legacy roles. The existing bootstrap script
    # expects the local database name 'recursion'; replace its one literal
    # target only with the fixed disposable fixture name.
    bootstrap = (ROOT / "migrations/bootstrap_roles.sql").read_text(encoding="utf-8")
    grant = "GRANT CREATE ON DATABASE recursion TO recursion_migrator;"
    if bootstrap.count(grant) != 1:
        raise ValueError("Unexpected bootstrap database-grant boundary.")
    run(psql, bootstrap.replace(grant, f"GRANT CREATE ON DATABASE {DATABASE} TO recursion_migrator;"))
    # Fresh-mode mirrors migrations/env.py: schema and SECURITY DEFINER
    # functions must belong to the non-superuser migrator, not scratch admin.
    psql_start = psql.index("psql")
    migrator = (*psql[:psql_start], "sh", "-c",
                'PGPASSWORD="$RECURSION_MIGRATION_PASSWORD" exec "$@"', "sh",
                *("recursion_migrator" if arg == "recursion_admin" else arg for arg in psql[psql_start:]))
    run(migrator, rendered, timeout=120)
    if run(psql, "SELECT version_num FROM migration_meta.alembic_version;") != HEAD:
        raise RuntimeError("Unexpected disposable database head.")
    ownership = ("SELECT r.rolname = 'recursion_migrator' AND NOT r.rolsuper AND NOT r.rolbypassrls "
                 "FROM pg_class c JOIN pg_roles r ON r.oid=c.relowner "
                 "WHERE c.oid='ar.runtime_revisions'::regclass;")
    if run(psql, ownership) != "t":
        raise RuntimeError("Scratch runtime tables were not created by the restricted migration owner.")
    for name in ("postgres_jobs.sql", "postgres_durable_v1.sql"):
        print(f"Scratch SQL fixture: {name}", flush=True)
        run(psql, (ROOT / "tests/integration" / name).read_text(encoding="utf-8"))
    return HEAD


if __name__ == "__main__":
    if os.getenv("RECURSION_A6_DISPOSABLE_APPROVED") != "1":
        raise SystemExit("Explicit disposable rehearsal opt-in required.")
    print(rehearse(os.environ["RECURSION_A6_CONTAINER_ID"], os.environ["RECURSION_A6_NONCE"]))