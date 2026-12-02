"""Connect Alembic with migration-owner credentials only."""

import os

from alembic import context
from sqlalchemy import URL, create_engine, pool


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", transactional_ddl=True, version_table_schema="migration_meta")
    with context.begin_transaction():
        context.run_migrations()
else:
    url = URL.create(
        "postgresql+psycopg",
        username=os.environ["RECURSION_MIGRATION_USER"],
        password=os.environ["RECURSION_MIGRATION_PASSWORD"],
        host=os.environ["RECURSION_POSTGRES_HOST"],
        database=os.environ.get("RECURSION_POSTGRES_DB", "recursion"),
    )
    engine = create_engine(url, poolclass=pool.NullPool, connect_args={"connect_timeout": 10})
    with engine.connect() as connection:
        context.configure(connection=connection, transactional_ddl=True, version_table_schema="migration_meta")
        with context.begin_transaction():
            context.run_migrations()
