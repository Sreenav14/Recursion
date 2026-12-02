"""Apply the local schema and run database acceptance checks in Compose."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], cwd=ROOT, check=True)
    if not os.environ.get("RECURSION_MIGRATION_PASSWORD"):
        raise ValueError("set RECURSION_MIGRATION_PASSWORD in the current shell")

    def compose(*args: str, script: str | None = None) -> None:
        subprocess.run(
            ["docker", "compose", *args], cwd=ROOT, check=True,
            input=(ROOT / script).read_bytes() if script else None,
        )

    compose("up", "-d", "--wait", "--wait-timeout", "120", "postgres")
    bootstrap = ("exec", "-T", "-e", "RECURSION_MIGRATION_PASSWORD", "postgres")
    psql = ("psql", "-X", "-U", "recursion_admin", "-d", "recursion")
    for _ in range(2):
        compose(*bootstrap, *psql, script="migrations/bootstrap_roles.sql")
    compose("run", "--rm", "--build", "migrate", "upgrade", "head")

    for milestone in ("m1", "m2", "jobs", "m3", "m4", "m5", "m6", "durable_v1"):
        compose("exec", "-T", "postgres", *psql, script=f"tests/integration/postgres_{milestone}.sql")
    compose("restart", "postgres")
    compose("up", "-d", "--wait", "--wait-timeout", "120", "postgres")
    compose("exec", "-T", "postgres", *psql, script="tests/integration/postgres_m2.sql")
    print("PostgreSQL schema checks passed")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"PostgreSQL schema checks failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
