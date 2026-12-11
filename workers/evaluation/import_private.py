"""Import a private JSONL benchmark from the evaluator's trusted host."""

import argparse
import json
import os
import sys
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import urlsplit
from uuid import UUID

import boto3
import psycopg
from botocore.config import Config

from research.evaluation.private_import import MAX_BENCHMARK_BYTES, _importer_scope, import_private_benchmark, process_queued_import
from research.kernel import Scope
from research.persistence.worker_health import WorkerHealth, worker_stop_event
from research.persistence.staged_assets import StagedAssets


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for identifier in ("workspace", "project"):
        parser.add_argument(f"--{identifier}-id", type=UUID, required=True)
    for identifier in ("corpus", "dataset", "version"):
        parser.add_argument(f"--{identifier}-id", type=UUID)
    parser.add_argument("--name")
    parser.add_argument("--serve", action="store_true", help="Poll browser submissions in the selected project.")
    parser.add_argument("--local-compose", action="store_true",
                        help="Allow the fixed MinIO endpoint on the private Compose storage network.")
    parser.add_argument("jsonl", type=Path, nargs="?")
    args = parser.parse_args()
    file_options = (args.corpus_id, args.dataset_id, args.version_id, args.name, args.jsonl)
    if (args.serve and any(file_options)) or (not args.serve and not all(file_options)):
        parser.error("Use --serve alone, or supply the corpus, dataset, version, name and JSONL file.")
    try:
        endpoint = os.environ["RECURSION_PRIVATE_S3_ENDPOINT"]
        parsed = urlsplit(endpoint)
        private_compose = args.local_compose and endpoint == "http://object-store:9000"
        loopback = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.username or parsed.password or not parsed.hostname:
            raise ValueError("The S3 endpoint must have a host and must omit credentials.")
        if not (parsed.scheme == "https" or loopback or private_compose):
            raise ValueError("Use an HTTPS S3 endpoint or a local loopback endpoint.")
        s3 = boto3.client(
            "s3", endpoint_url=endpoint, region_name=os.environ.get("RECURSION_PRIVATE_S3_REGION", "us-east-1"),
            aws_access_key_id=os.environ["RECURSION_PRIVATE_S3_ACCESS_KEY"],
            aws_secret_access_key=os.environ["RECURSION_PRIVATE_S3_SECRET_KEY"],
            aws_session_token=os.environ.get("RECURSION_PRIVATE_S3_SESSION_TOKEN") or None,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          connect_timeout=5, read_timeout=20),
        )
        with psycopg.connect(os.environ["RECURSION_PRIVATE_IMPORT_DSN"], autocommit=True,
                             connect_timeout=10) as connection:
            @contextmanager
            def transaction():
                with connection.transaction(), connection.cursor() as cursor:
                    _importer_scope(cursor, args.workspace_id)
                    yield cursor

            scope = Scope.parse(args.workspace_id, args.project_id)
            health = WorkerHealth(transaction, scope, "import")
            staging = StagedAssets(transaction, scope)
            numeric_publisher = None
            if args.serve and os.environ.get("RECURSION_ENABLE_NUMERIC_IMPORT") == "1":
                from research.development.scoped_lab_python import _scoped_store
                from research.api.bootstrap import build_s3_client
                from research.evaluation.numeric_dataset_registration import ScopedDevelopmentPublisher

                feature_creds = (os.environ["RECURSION_NUMERIC_FEATURE_ACCESS_KEY"],
                                 os.environ["RECURSION_NUMERIC_FEATURE_SECRET_KEY"])
                case_creds = (os.environ["RECURSION_NUMERIC_CASE_ACCESS_KEY"],
                              os.environ["RECURSION_NUMERIC_CASE_SECRET_KEY"])
                if not all((*feature_creds, *case_creds)) or feature_creds[0] == case_creds[0]:
                    raise PermissionError("Configure separate feature and case import identities.")
                numeric_publisher = ScopedDevelopmentPublisher(
                    scope, _scoped_store("feature-import", scope, feature_creds, build_s3_client),
                    _scoped_store("case-import", scope, case_creds, build_s3_client), staging)
            numeric_health = WorkerHealth(transaction, scope, "numeric_import") if numeric_publisher else None
            stop = worker_stop_event() if args.serve else None
            while stop is not None and not stop.is_set():
                try:
                    health.record("ready")
                    if numeric_health:
                        numeric_health.record("ready")
                    if process_queued_import(connection, s3, workspace_id=args.workspace_id, project_id=args.project_id,
                                             staging=staging, numeric_publisher=numeric_publisher):
                        continue
                except (psycopg.OperationalError, PermissionError):
                    raise
                except Exception as error:
                    health.record("degraded")
                    if numeric_health:
                        numeric_health.record("degraded")
                    print(f"Benchmark queue attempt failed ({type(error).__name__}).", file=sys.stderr)
                    stop.wait(10)
                    continue
                stop.wait(2)
            if args.serve:
                return
            with args.jsonl.open("rb") as stream:
                content = stream.read(MAX_BENCHMARK_BYTES + 1)
            result = import_private_benchmark(
                connection, s3, workspace_id=args.workspace_id, project_id=args.project_id,
                corpus_id=args.corpus_id, dataset_id=args.dataset_id, version_id=args.version_id,
                name=args.name, content=content, staging=staging,
            )
    except KeyError:
        parser.exit(1, "Private import credentials and endpoint must be set in the importer environment.\n")
    except (ValueError, PermissionError) as error:
        parser.exit(1, f"Private benchmark rejected: {error}\n")
    except Exception as error:
        parser.exit(1, f"Private benchmark import failed ({type(error).__name__}). Check the scoped services and retry with the same version ID.\n")
    print(json.dumps({
        "dataset_id": str(result.dataset_id), "version_id": str(result.id),
        "splits": [{"split": split, "question_count": count, "sha256": digest}
                   for split, count, digest in result.splits],
    }))


if __name__ == "__main__":
    main()
