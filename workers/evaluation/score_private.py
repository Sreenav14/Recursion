"""Score a frozen private validation protocol from a rankings JSON file."""

import argparse
import json
import logging
import os
import time
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import boto3
import psycopg
from botocore.config import Config

from research.evaluation.confirmation_worker import work_confirmation
from research.evaluation.development_review import work_development_review
from research.evaluation.holdout_reservation import reserve_pending_holdouts
from research.evaluation.private_confirmation import confirm_private_campaign
from research.evaluation.private_validation import score_private_validation
from research.evaluation.registered_validation import score_pending_validation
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
                    ), embedding=load_local_word_vectors(os.environ))
                while True:
                    reserved = reserve_pending_holdouts(connection, s3, scope=scope)
                    confirmed = work_confirmation(connection, s3, scope=scope, worker_id=worker_id)
                    validated = score_pending_validation(connection, s3, scope=scope)
                    reviewed = False
                    if source_s3 is not None:
                        try:
                            reviewed = work_development_review(connection, s3, source_s3, scope,
                                                               ranker=development_ranker)
                        except psycopg.OperationalError:
                            raise
                        except Exception as error:
                            logging.warning("Development review will retry (%s).", type(error).__name__)
                    if not reserved and not confirmed and not validated and not reviewed:
                        time.sleep(1)
            elif args.campaign_id is not None:
                finalization = confirm_private_campaign(connection, s3, scope=scope, campaign_id=args.campaign_id)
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
