"""Read-only gate for a fresh scratch DB before object-revision fault QA.

This does not provision, seed, run workers, or connect to a model provider.
Never use the historical acceptance database or the live primary for this test.
"""
import os
import re

import psycopg
from psycopg.conninfo import conninfo_to_dict


_ID = re.compile(r"[a-f0-9]{12}")
_PORT = "25432"
_REVISION = "0113_registered_cancel"
_PG_REDIRECT = frozenset({"PGHOST", "PGPORT", "PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE",
                          "PGDATABASE", "PGUSER", "PGOPTIONS"})


def verified_dsn(dsn, nonce, environ):
    if not isinstance(nonce, str) or not _ID.fullmatch(nonce):
        raise ValueError("Expected the exact scratch nonce")
    settings = conninfo_to_dict(dsn)
    name, user = f"recursion_object_revision_repro_{nonce}", f"recursion_objrev_{nonce}"
    if (set(settings) - {"host", "port", "dbname", "user", "password", "sslmode"}
            or (settings.get("host"), settings.get("port"), settings.get("dbname"), settings.get("user"))
            != ("127.0.0.1", _PORT, name, user)
            or _PG_REDIRECT.intersection(environ)):
        raise PermissionError("Unexpected disposable object-revision database connection")
    return name, user


def check_fresh_database(dsn, nonce, *, environ=None, connect=psycopg.connect):
    name, user = verified_dsn(dsn, nonce, os.environ if environ is None else environ)
    with connect(dsn, connect_timeout=3, autocommit=True,
                 options="-c default_transaction_read_only=on -c statement_timeout=3000 -c lock_timeout=1000") as conn:
        with conn.transaction(), conn.cursor() as cursor:
            cursor.execute("SELECT current_database(), session_user, current_setting('transaction_read_only')")
            if cursor.fetchone() != (name, user, "on"):
                raise PermissionError("Wrong scratch database or non-read-only transaction")
            cursor.execute("""
                SELECT NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication OR rolinherit)
                FROM pg_catalog.pg_roles WHERE rolname=session_user
            """)
            if cursor.fetchone() != (True,):
                raise PermissionError("The scratch login must have no elevated or inheritable privileges")
            cursor.execute("SELECT version_num FROM migration_meta.alembic_version")
            if cursor.fetchall() != [(_REVISION,)]:
                raise PermissionError("Unexpected schema revision in scratch database")
            # If row-level policy could hide an existing job, error rather
            # than accepting a false empty result from this scratch login.
            cursor.execute("SET LOCAL row_security = off")
            cursor.execute("SELECT EXISTS (SELECT 1 FROM ar.jobs), EXISTS (SELECT 1 FROM ar.research_runs)")
            if cursor.fetchone() != (False, False):
                raise PermissionError("Scratch database contains pre-existing research state")


if __name__ == "__main__":
    try:
        check_fresh_database(os.environ["RECURSION_OBJECT_REVISION_REPRO_DSN"],
                             os.environ["RECURSION_OBJECT_REVISION_REPRO_NONCE"])
    except (OSError, psycopg.Error, TypeError, ValueError, KeyError):
        raise SystemExit("Object revision scratch identity/freshness preflight failed.") from None
    print("Verified fresh, migrated, read-only object revision scratch.")
