"""Score a frozen private validation protocol from a rankings JSON file."""

import argparse
import json
import logging
import os
import time
from functools import partial
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import boto3
import psycopg
from botocore.config import Config

from research.evaluation.confirmation_worker import work_confirmation
from research.evaluation.development_review import work_development_review
from research.evaluation.holdout_reservation import refresh_holdout_downloads, reserve_pending_holdouts
from research.evaluation.private_confirmation import confirm_private_campaign
from research.evaluation.private_validation import evaluator_cursor, score_private_validation
from research.persistence.worker_health import WorkerHealth, worker_stop_event
from research.persistence.experiment_slot import experiment_slot
from research.persistence.staged_assets import StagedAssets
from research.evaluation.registered_validation import score_pending_validation
from research.evaluation.repository_confirmation import work_repository_confirmation
from research.experiments.candidate import OpenSearchCandidateRanker
from research.experiments.local_word_vectors import load_local_word_vectors
from research.experiments.opensearch import OpenSearchOperator
from research.kernel import Scope

MAX_RANKINGS_BYTES = 8 * 1024 * 1024


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for identifier in ("workspace", "project"):
        parser.add_argument(f"--{identifier}-id", type=UUID, required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--protocol-id", type=UUID)
    selection.add_argument("--campaign-id", type=UUID)
    selection.add_argument("--worker", action="store_true", help="Poll for validation artifacts and confirmation jobs.")
    parser.add_argument("--local-compose", action="store_true")
    parser.add_argument("rankings", type=Path, nargs="?")
    args = parser.parse_args()
    if (args.protocol_id is not None) != (args.rankings is not None):
        parser.error("Validation requires a rankings file. Confirmation reads registered campaign artifacts.")
    try:
        endpoint = os.environ["RECURSION_EVALUATOR_S3_ENDPOINT"]
        origin = urlsplit(endpoint)
        if (not origin.hostname or origin.username is not None or origin.password is not None
                or origin.path not in ("", "/") or origin.query or origin.fragment
                or (origin.scheme != "https" and not (
                    args.local_compose and endpoint == "http://object-store:9000"))):
            raise ValueError("invalid evaluator storage origin")
        if args.rankings is not None:
            with args.rankings.open("rb") as stream:
                raw = stream.read(MAX_RANKINGS_BYTES + 1)
            if len(raw) > MAX_RANKINGS_BYTES:
                raise ValueError("rankings file exceeds size limit")
            rankings = json.loads(raw)
            if not isinstance(rankings, dict) or any(not isinstance(ids, list) for ids in rankings.values()):
                raise ValueError("rankings must be a JSON object of question IDs to ordered document IDs")
        s3 = boto3.client(
            "s3", endpoint_url=endpoint, region_name="us-east-1",
            aws_access_key_id=os.environ["RECURSION_EVALUATOR_S3_ACCESS_KEY"],
            aws_secret_access_key=os.environ["RECURSION_EVALUATOR_S3_SECRET_KEY"],
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          connect_timeout=5, read_timeout=20),
        )
        with psycopg.connect(os.environ["RECURSION_PRIVATE_EVALUATOR_DSN"], autocommit=True,
                             connect_timeout=10) as connection:
            scope = Scope(workspace_id=args.workspace_id, project_id=args.project_id)
            staging = StagedAssets(lambda: evaluator_cursor(connection, scope), scope)
            if args.worker:
                worker_id = f"private-evaluator:{uuid4()}"
                source_key = os.environ.get("RECURSION_EVALUATOR_SOURCE_ACCESS_KEY")
                source_secret = os.environ.get("RECURSION_EVALUATOR_SOURCE_SECRET_KEY")
                if bool(source_key) != bool(source_secret):
                    raise ValueError("Configure both scoped source reader credentials.")
                source_s3 = boto3.client(
                    "s3", endpoint_url=endpoint, region_name="us-east-1",
                    aws_access_key_id=source_key, aws_secret_access_key=source_secret,
                    config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                  connect_timeout=5, read_timeout=20),
                ) if source_key else None
                development_ranker = None
                if source_s3 is not None:
                    development_ranker = OpenSearchCandidateRanker(OpenSearchOperator(
                        os.environ["RECURSION_EVALUATOR_OPENSEARCH_URL"],
                        os.environ["RECURSION_EVALUATOR_OPENSEARCH_USERNAME"],
                        os.environ["RECURSION_EVALUATOR_OPENSEARCH_PASSWORD"],
                        ca_file=os.environ.get("RECURSION_EVALUATOR_OPENSEARCH_CA_FILE") or None,
                        development_review=True,
                        track_temporary_index=staging.temporary_index, temporary_index_scope=scope,
                    ), embedding=load_local_word_vectors(os.environ))
                health = WorkerHealth(lambda: evaluator_cursor(connection, scope), scope, "evaluation")
                operations = {
                    "holdout reservation": partial(reserve_pending_holdouts, connection, s3, scope=scope, staging=staging),
                    "holdout access": partial(refresh_holdout_downloads, connection, s3, scope=scope),
                    "confirmation": partial(work_confirmation, connection, s3, scope=scope, worker_id=worker_id,
                                            staging=staging),
                    "validation": partial(score_pending_validation, connection, s3, scope=scope),
                }
                if os.environ.get("RECURSION_ENABLE_RESTRICTED_EVALUATION") == "1":
                    from research.evaluation.restricted_execution_worker import RestrictedEvaluationPoller
                    from research.experiments.python_workspace import validate_python_image
                    from research.persistence.restricted_transport import RestrictedTransport

                    python_image = os.environ.get("RECURSION_RESTRICTED_PYTHON_IMAGE")
                    python_digest = validate_python_image(python_image) if python_image else None
                    restricted = RestrictedTransport(partial(
                        psycopg.connect, os.environ["RECURSION_PRIVATE_EVALUATOR_DSN"],
                        autocommit=True, connect_timeout=10,
                    ), scope)
                    operations["restricted comparison"] = RestrictedEvaluationPoller(
                        restricted, scope=scope, worker_id=worker_id, python_image_digest=python_digest,
                    )
                if os.environ.get("RECURSION_ENABLE_NUMERIC_RESEARCH") == "1":
                    from research.evaluation.numeric_execution_worker import work_numeric_evaluation
                    from research.experiments.python_workspace import validate_python_image
                    from research.persistence.numeric_execution import NumericTransport

                    if "restricted comparison" not in operations:
                        raise ValueError("Numeric research requires the explicitly enabled restricted evaluator")
                    approved_digest = validate_python_image(os.environ["RECURSION_RESTRICTED_PYTHON_IMAGE"])
                    numeric = NumericTransport(partial(
                        psycopg.connect, os.environ["RECURSION_PRIVATE_EVALUATOR_DSN"],
                        autocommit=True, connect_timeout=10,
                    ), scope)
                    operations["numeric research"] = partial(
                        work_numeric_evaluation, numeric, scope=scope, worker_id=worker_id, python_image_digest=approved_digest,
                    )
                if os.environ.get("RECURSION_ENABLE_OBJECT_RESEARCH") == "1":
                    from research.api.bootstrap import build_s3_client
                    from research.api.object_storage import MinioObjectStorage
                    from research.evaluation.object_research_worker import work_object_evaluation
                    from research.experiments.python_workspace import validate_python_image
                    from research.persistence.object_result_transport import ObjectResultTransport

                    if "restricted comparison" not in operations:
                        raise ValueError("Object research requires the explicitly enabled restricted evaluator")
                    prediction_key = os.environ["RECURSION_OBJECT_PREDICTION_ACCESS_KEY"]
                    prediction_secret = os.environ["RECURSION_OBJECT_PREDICTION_SECRET_KEY"]
                    if (not prediction_key or not prediction_secret or
                            prediction_key in (os.environ["RECURSION_EVALUATOR_S3_ACCESS_KEY"], source_key)):
                        raise ValueError("Object predictions require a separate scoped read identity")
                    prediction_store = MinioObjectStorage(build_s3_client(
                        endpoint, prediction_key, prediction_secret, read_timeout=4, max_attempts=1))
                    objects = ObjectResultTransport(partial(
                        psycopg.connect, os.environ["RECURSION_PRIVATE_EVALUATOR_DSN"],
                        autocommit=True, connect_timeout=10), scope)
                    from research.experiments.microsandbox_local import _VERSION

                    approved_digest = validate_python_image(os.environ["RECURSION_RESTRICTED_PYTHON_IMAGE"])
                    object_eval = partial(work_object_evaluation, objects, scope=scope,
                        worker_id=worker_id, prediction_store=prediction_store, case_store=MinioObjectStorage(s3),
                        python_image_digest=approved_digest)
                    v2_ready_until = 0.0

                    def poll_object_evaluation():
                        nonlocal v2_ready_until
                        now = time.monotonic()
                        if now >= v2_ready_until:
                            ready = prediction_store.service_ready()
                            wrote = objects.record_object_readiness(evaluating=True, ready=ready,
                                              runtime_version=_VERSION, image_digest=approved_digest)
                            if not ready or wrote is not True:
                                return False
                            v2_ready_until = now + 5
                        try:
                            return object_eval()
                        except Exception:
                            v2_ready_until = 0.0
                            objects.record_object_readiness(evaluating=True, ready=False,
                                              runtime_version=_VERSION, image_digest=approved_digest)
                            raise

                    operations["object research"] = poll_object_evaluation
                if os.environ.get("RECURSION_ENABLE_REPOSITORY_FIXTURE") == "1":
                    def confirm_repository():
                        with experiment_slot(connection) as acquired:
                            return acquired and work_repository_confirmation(connection, scope=scope, worker_id=worker_id)
                    operations["repository confirmation"] = confirm_repository
                if source_s3 is not None:
                    operations["development"] = partial(work_development_review, connection, s3, source_s3, scope,
                                                         ranker=development_ranker)
                failures = {}
                retry_at = {}
                stop = worker_stop_event()
                while not stop.is_set():
                    worked = False
                    for name, operation in operations.items():
                        if time.monotonic() < retry_at.get(name, 0):
                            continue
                        try:
                            worked = operation() or worked
                        except psycopg.OperationalError:
                            raise
                        except Exception as error:
                            failures[name] = min(5, failures.get(name, 0) + 1)
                            retry_at[name] = time.monotonic() + 2 ** failures[name]
                            logging.warning("Evaluator %s deferred (%s).", name, type(error).__name__)
                        else:
                            failures.pop(name, None)
                            retry_at.pop(name, None)
                    health.record("degraded" if failures else "ready")
                    if not worked:
                        stop.wait(1)
                if "object research" in operations:
                    objects.record_object_readiness(evaluating=True, ready=False,
                                                     runtime_version=_VERSION, image_digest=approved_digest)
                return
            elif args.campaign_id is not None:
                finalization = confirm_private_campaign(connection, s3, scope=scope, campaign_id=args.campaign_id,
                                                        staging=staging)
                output = {"finalization_id": str(finalization), "status": "scores_recorded"}
            else:
                metrics = score_private_validation(connection, s3, scope=scope,
                                                   protocol_id=args.protocol_id, rankings=rankings)
                output = {"protocol_id": str(args.protocol_id), "split": "validation", "metrics": asdict(metrics)}
    except KeyboardInterrupt:
        return
    except KeyError:
        parser.exit(1, "Set the evaluator database and object-store configuration.\n")
    except Exception as error:
        parser.exit(1, f"Private evaluation failed ({type(error).__name__}). Check the inputs and scoped credentials.\n")
    print(json.dumps(output))


if __name__ == "__main__":
    main()
