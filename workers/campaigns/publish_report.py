"""Publish a completed private confirmation through the control role."""

import argparse
import json
import logging
import os
from uuid import UUID

import boto3
import psycopg
from botocore.config import Config

from research.kernel import Scope
from research.persistence.report_publication import publish_confirmed_report, ready_report_campaigns
from research.persistence.jobs import PostgresJobs
from research.persistence.staged_assets import StagedAssets
from research.persistence.worker_health import WorkerHealth, worker_stop_event


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("workspace", "project"):
        parser.add_argument(f"--{name}-id", type=UUID, required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--campaign-id", type=UUID)
    selection.add_argument("--worker", action="store_true")
    args = parser.parse_args()

    def connect():
        connection = psycopg.connect(os.environ["RECURSION_REPORT_PUBLISHER_DSN"],
                                     autocommit=True, connect_timeout=10)
        try:
            if connection.execute("""
                SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
                FROM pg_roles WHERE rolname = session_user
            """).fetchone() != (False,):
                raise PermissionError("Use a scoped control login.")
            connection.execute("SET ROLE ar_control")
        except BaseException:
            connection.close()
            raise
        return connection

    try:
        s3 = boto3.client(
            "s3", endpoint_url="http://object-store:9000", region_name="us-east-1",
            aws_access_key_id=os.environ["RECURSION_REPORT_S3_ACCESS_KEY"],
            aws_secret_access_key=os.environ["RECURSION_REPORT_S3_SECRET_KEY"],
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          connect_timeout=5, read_timeout=20),
        )
        scope = Scope.parse(args.workspace_id, args.project_id)
        transaction = PostgresJobs(connect, scope)._transaction
        staging = StagedAssets(transaction, scope)
        if args.worker:
            health = WorkerHealth(transaction, scope, "reports")
            stop = worker_stop_event()
            while not stop.is_set():
                degraded = False
                for campaign_id in ready_report_campaigns(connect, scope):
                    try:
                        publish_confirmed_report(connect, s3, scope=scope, campaign_id=campaign_id, staging=staging)
                    except Exception as error:
                        degraded = True
                        logging.warning("Report publication for %s deferred (%s).", campaign_id, type(error).__name__)
                health.record("degraded" if degraded else "ready")
                stop.wait(5)
            return
        report = publish_confirmed_report(connect, s3, scope=scope, campaign_id=args.campaign_id, staging=staging)
    except KeyboardInterrupt:
        return
    except Exception as error:
        parser.exit(1, f"Report publication failed ({type(error).__name__}). Check scope and service readiness.\n")
    print(json.dumps({"campaign_id": str(report.campaign_id), "report_fingerprint": report.fingerprint,
                      "outcome": report.outcome}))


if __name__ == "__main__":
    main()
