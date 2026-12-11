"""Independently verify a completed Recursion development sandbox fixture."""

import argparse
import os
from uuid import UUID

import psycopg
from psycopg.conninfo import conninfo_to_dict

from research.evaluation.sandbox_fixture import verify_attempt
from research.kernel import Scope


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("workspace", "project", "plan", "attempt"):
        parser.add_argument(argument, type=UUID)
    parser.add_argument("--verify-retained-artifact", action="store_true")
    args = parser.parse_args()
    dsn = os.environ["RECURSION_PRIVATE_EVALUATOR_DSN"]
    settings = conninfo_to_dict(dsn)
    if (set(settings) - {"host", "port", "dbname", "user", "password", "sslmode"}
            or (settings.get("host"), settings.get("port"), settings.get("dbname")) != ("127.0.0.1", "15432", "recursion")
            or not settings.get("user")):
        parser.error("Use the dedicated evaluator login for 127.0.0.1:15432/recursion")
    artifact_store = None
    if args.verify_retained_artifact:
        from research.api.bootstrap import build_s3_client
        from research.api.object_storage import MinioObjectStorage
        from research.api.settings import load_settings, merge_environment

        configured = load_settings(merge_environment())
        storage = configured.storage
        if (configured.compose_project != "recursion-dev" or storage.port != 19000 or
                not storage.report_access_key or not storage.report_secret_key or
                storage.report_access_key in (storage.root_access_key, storage.ranking_access_key)):
            parser.error("Use the existing read-only recursion-dev artifact credentials")
        artifact_store = MinioObjectStorage(build_s3_client(
            "http://127.0.0.1:19000", storage.report_access_key, storage.report_secret_key,
            read_timeout=3, max_attempts=1,
        ))
    with psycopg.connect(dsn, hostaddr="127.0.0.1", connect_timeout=3) as connection:
        passed = verify_attempt(connection, Scope(workspace_id=args.workspace, project_id=args.project), args.plan,
                                args.attempt, artifact_store=artifact_store)
    print("Fixture verification passed" if passed else "Fixture verification failed")
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
