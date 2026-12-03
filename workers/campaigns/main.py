"""Run the campaign worker using the configured queue."""

import argparse
import logging
import os
import time
from uuid import uuid4

from research.campaigns.worker_loop import main as development_main


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--durable", action="store_true")
    parser.add_argument("--workspace-id")
    parser.add_argument("--project-id")
    args = parser.parse_args()
    if not args.durable:
        development_main()
        return
    if not args.workspace_id or not args.project_id:
        parser.error("The durable worker requires a workspace and project.")

    import boto3
    import psycopg
    from botocore.config import Config

    from research.experiments.candidate import OpenSearchCandidateRanker
    from research.experiments.local_word_vectors import load_local_word_vectors
    from research.experiments.opensearch import OpenSearchOperator
    from research.kernel import Scope
    from research.persistence.validation_ranking import work_validation_ranking
    from research.persistence.validation_selection import enqueue_reserved_pairs, seal_ready_candidates

    scope = Scope.parse(args.workspace_id, args.project_id)
    dsn = os.environ["RECURSION_RANKING_DSN"]
    endpoint = os.environ.get("RECURSION_RANKING_OPENSEARCH_URL")
    if not endpoint:
        parser.error("Configure the scoped OpenSearch operator before starting the durable ranking worker.")
    s3 = boto3.client(
        "s3", endpoint_url="http://object-store:9000", region_name="us-east-1",
        aws_access_key_id=os.environ["RECURSION_RANKING_S3_ACCESS_KEY"],
        aws_secret_access_key=os.environ["RECURSION_RANKING_S3_SECRET_KEY"],
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      connect_timeout=5, read_timeout=20),
    )
    ranker = OpenSearchCandidateRanker(OpenSearchOperator(
        endpoint, os.environ["RECURSION_RANKING_OPENSEARCH_USERNAME"],
        os.environ["RECURSION_RANKING_OPENSEARCH_PASSWORD"],
        ca_file=os.environ.get("RECURSION_RANKING_OPENSEARCH_CA_FILE") or None),
        embedding=load_local_word_vectors(os.environ))

    def connect():
        connection = psycopg.connect(dsn, autocommit=True, connect_timeout=10,
                                     options="-c statement_timeout=20000 -c lock_timeout=5000")
        try:
            if connection.execute("""
                SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
                FROM pg_roles WHERE rolname = session_user
            """).fetchone() != (False,):
                raise PermissionError("Use a scoped ranking database login.")
            connection.execute("SET ROLE ar_control")
        except BaseException:
            connection.close()
            raise
        return connection

    owner = f"campaign-ranking:{uuid4()}"
    try:
        while True:
            try:
                sealed = seal_ready_candidates(connect, scope)
                queued = enqueue_reserved_pairs(connect, scope)
                ranked = work_validation_ranking(connect, s3, scope=scope, ranker=ranker, owner=owner)
                if sealed or queued or ranked:
                    continue
            except Exception as error:
                logging.warning("Durable ranking needs recovery (%s).", type(error).__name__)
            time.sleep(2)
    except KeyboardInterrupt:
        return

if __name__ == "__main__":
    main()
