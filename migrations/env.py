"""Connect Alembic with migration-owner credentials only."""

import os
from pathlib import Path

from alembic import context
from sqlalchemy import URL, create_engine, pool


def _load_local_env() -> dict[str, str]:
    """Read missing keys from repository .env on host without mutating os.environ."""
    merged = dict(os.environ)
    if Path("/.dockerenv").exists():
        return merged
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if not env_file.is_file():
        return merged
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key and (key not in merged or merged[key] == ""):
            merged[key] = value
    return merged


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", transactional_ddl=True, version_table_schema="migration_meta")
    with context.begin_transaction():
        context.run_migrations()
else:
    env = _load_local_env()
    in_container = Path("/.dockerenv").exists()
    host = env.get("RECURSION_POSTGRES_HOST", "").strip()
    if not host:
        if in_container:
            raise KeyError("RECURSION_POSTGRES_HOST")
        host = "127.0.0.1"
    username = env.get("RECURSION_MIGRATION_USER", "").strip()
    if not username:
        if in_container:
            raise KeyError("RECURSION_MIGRATION_USER")
        username = "recursion_migrator"
    password = env.get("RECURSION_MIGRATION_PASSWORD", "")
    if not password:
        raise KeyError("RECURSION_MIGRATION_PASSWORD")
    default_port = "5432" if in_container else "15432"
    port = int(env.get("RECURSION_POSTGRES_PORT", "").strip() or default_port)
    database = env.get("RECURSION_POSTGRES_DB", "").strip() or "recursion"
    url = URL.create(
        "postgresql+psycopg",
        username=username,
        password=password,
        host=host,
        port=port,
        database=database,
    )
    engine = create_engine(url, poolclass=pool.NullPool, connect_args={"connect_timeout": 10})
    with engine.connect() as connection:
        context.configure(connection=connection, transactional_ddl=True, version_table_schema="migration_meta")
        with context.begin_transaction():
            context.run_migrations()
