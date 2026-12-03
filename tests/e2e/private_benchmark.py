"""Verify the private importer against a disposable PostgreSQL and MinIO stack."""

import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import boto3
import psycopg
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError
from psycopg import sql
from psycopg.conninfo import make_conninfo

from research.evaluation.benchmark import FrozenSplitRef, SplitObjectRef, VersionedObject, load_frozen_split
from research.evaluation.private_import import import_private_benchmark, process_queued_import
from research.evaluation.private_validation import score_private_validation
from research.evaluation.private_validation import evaluator_cursor
from research.kernel import Scope
from research.persistence.campaigns import PostgresCampaignCommands

BUCKET = "ar-benchmarks"
ENDPOINT = "http://object-store:9000"


def s3(access=None, secret=None):
    return boto3.client(
        "s3", endpoint_url=ENDPOINT, region_name="us-east-1",
        aws_access_key_id=access, aws_secret_access_key=secret,
        config=Config(signature_version="s3v4" if access else UNSIGNED,
                      connect_timeout=5, read_timeout=10, s3={"addressing_style": "path"}),
    )


def database(user, password):
    return psycopg.connect(host="postgres", dbname="recursion", user=user, password=password,
                           autocommit=True, connect_timeout=10)


def operator_identity(admin, role):
    login = f"audit_{uuid4().hex}"
    password = secrets.token_urlsafe(24)
    admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(
        sql.Identifier(login), sql.Literal(password)))
    admin.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(role), sql.Identifier(login)))
    return database(login, password)


def storage_identity(credentials, statements):
    username = f"audit-{uuid4().hex[:14]}"
    password = secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory() as directory:
        policy = Path(directory) / "policy.json"
        policy.write_text(json.dumps({"Version": "2012-10-17", "Statement": statements}), encoding="utf-8")
        commands = (
            ("alias", "set", "audit", ENDPOINT, *credentials, "--api", "S3v4", "--path", "on"),
            ("admin", "user", "add", "audit", username, password),
            ("admin", "policy", "create", "audit", username, str(policy)),
            ("admin", "policy", "attach", "audit", username, "--user", username),
        )
        config = Path(directory) / "mc"
        for command in commands:
            result = subprocess.run(
                ["mc", "--config-dir", str(config), *command], capture_output=True, text=True,
                timeout=20, check=False,
            )
            if result.returncode:
                detail = result.stderr.strip()
                for secret in (*credentials, password):
                    detail = detail.replace(secret, "[redacted]")
                raise RuntimeError(f"MinIO fixture provisioning failed at {command[0]} {command[1]}: {detail}")
    return username, password


def allow(actions, resource):
    return {"Effect": "Allow", "Action": actions, "Resource": resource}


def fixture(admin):
    workspace, project, corpus, source, source_version, manifest, raw = (uuid4() for _ in range(7))
    scope = (workspace, project)
    with admin.transaction():
        admin.execute("INSERT INTO ar.workspaces(id,name,status) VALUES (%s,'Private audit','active')", (workspace,))
        admin.execute("INSERT INTO ar.projects(workspace_id,id,name,status) VALUES (%s,%s,'Private audit','active')", scope)
        for key, kind, digest in ((manifest, "manifest", "a" * 64), (raw, "raw", "b" * 64)):
            admin.execute("""
                INSERT INTO ar.artifacts(workspace_id,project_id,id,kind,bucket,object_key,object_version,sha256,
                    size_bytes,media_type,status)
                VALUES (%s,%s,%s,%s,'ar-sources',%s,'fixture-v1',%s,1,'application/json','ready')
            """, (*scope, key, kind, str(key), digest))
        admin.execute("""
            INSERT INTO ar.sources(workspace_id,project_id,id,name,kind,status)
            VALUES (%s,%s,%s,'Synthetic source','document','active')
        """, (*scope, source))
        admin.execute("""
            INSERT INTO ar.source_versions(workspace_id,project_id,id,source_id,revision,raw_artifact_id,
                parsed_artifact_id,content_sha256,parser_version,status,ready_at)
            VALUES (%s,%s,%s,%s,1,%s,%s,%s,'test-v1','ready',now())
        """, (*scope, source_version, source, raw, raw, "b" * 64))
        admin.execute("""
            INSERT INTO ar.corpus_versions(workspace_id,project_id,id,name,manifest_sha256,manifest_artifact_id,status)
            VALUES (%s,%s,%s,'Frozen fixture',%s,%s,'draft')
        """, (*scope, corpus, "a" * 64, manifest))
        admin.execute("""
            INSERT INTO ar.corpus_documents(workspace_id,project_id,corpus_version_id,source_id,source_version_id)
            VALUES (%s,%s,%s,%s,%s)
        """, (*scope, corpus, source, source_version))
        admin.execute("UPDATE ar.corpus_versions SET status='frozen', frozen_at=now() WHERE id=%s", (corpus,))
    return scope, corpus, source


class InterruptedUpload:
    def __init__(self, storage):
        self.storage = storage
        self.calls = 0

    def __getattr__(self, name):
        return getattr(self.storage, name)

    def put_object(self, **kwargs):
        self.calls += 1
        if self.calls == 2:
            raise ConnectionError("synthetic interruption")
        return self.storage.put_object(**kwargs)


class PrivateBenchmarkTest(unittest.TestCase):
    def test_importer_retry_and_role_isolation(self):
        admin = database("recursion_admin", os.environ["RECURSION_TEST_POSTGRES_PASSWORD"])
        self.addCleanup(admin.close)
        credentials = (os.environ["RECURSION_TEST_S3_ACCESS_KEY"], os.environ["RECURSION_TEST_S3_SECRET_KEY"])
        admin_s3 = s3(*credentials)
        scope, corpus_id, source = fixture(admin)
        other_scope, other_corpus, _ = fixture(admin)
        importer = operator_identity(admin, "ar_benchmark_importer")
        evaluator = operator_identity(admin, "ar_evaluator")
        control = operator_identity(admin, "ar_control")
        execution = operator_identity(admin, "ar_execution")
        for connection in (importer, evaluator, control, execution):
            self.addCleanup(connection.close)
        prefix = f"private/{scope[0]}/{scope[1]}"
        arn = f"arn:aws:s3:::{BUCKET}/{prefix}/*"
        reader = s3(*storage_identity(credentials, [allow(["s3:GetObjectVersion"], arn)]))
        writer_credentials = storage_identity(credentials, [
            allow(["s3:GetBucketVersioning"], f"arn:aws:s3:::{BUCKET}"),
            allow(["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"], arn),
        ])
        writer = s3(*writer_credentials)
        unrelated = s3(*storage_identity(
            credentials, [allow(["s3:GetObject", "s3:PutObject"], "arn:aws:s3:::ar-artifacts/*")],
        ))
        content = "\n".join(json.dumps({"id": split, "split": split, "query": query,
                                        "relevant_document_ids": [str(source)]}) for split, query in (
            ("development", "orchid propagation"), ("validation", "seedling care"),
            ("holdout", "garden watering frequency"))).encode()
        args = dict(workspace_id=scope[0], project_id=scope[1], corpus_id=corpus_id,
                    dataset_id=uuid4(), version_id=uuid4(), name="Private fixture", content=content)
        with self.assertRaises(PermissionError):
            import_private_benchmark(admin, writer, **args)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            import_private_benchmark(control, writer, **args)
        with self.assertRaisesRegex(ValueError, "frozen corpus"):
            import_private_benchmark(importer, writer, **{**args, "corpus_id": other_corpus})
        with self.assertRaises(ConnectionError):
            import_private_benchmark(importer, InterruptedUpload(writer), **args)
        self.assertIsNone(admin.execute(
            "SELECT 1 FROM ar.dataset_versions WHERE id=%s", (args["version_id"],)).fetchone())
        objects = admin_s3.list_object_versions(Bucket=BUCKET, Prefix=f"{prefix}/{args['version_id']}/")
        first = objects["Versions"][0]
        result = import_private_benchmark(importer, writer, **args)
        self.assertEqual(import_private_benchmark(importer, writer, **args), result)
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "private.jsonl"
            input_path.write_bytes(content)
            worker = Path(__file__).resolve().parents[2] / "workers" / "evaluation" / "import_private.py"
            cli = subprocess.run([
                sys.executable, str(worker), "--local-compose",
                "--workspace-id", str(scope[0]), "--project-id", str(scope[1]),
                "--corpus-id", str(corpus_id), "--dataset-id", str(args["dataset_id"]),
                "--version-id", str(args["version_id"]), "--name", args["name"], str(input_path),
            ], env={
                **os.environ,
                "RECURSION_PRIVATE_IMPORT_DSN": make_conninfo(importer.info.dsn, password=importer.info.password),
                "RECURSION_PRIVATE_S3_ENDPOINT": ENDPOINT,
                "RECURSION_PRIVATE_S3_ACCESS_KEY": writer_credentials[0],
                "RECURSION_PRIVATE_S3_SECRET_KEY": writer_credentials[1],
            }, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertEqual(json.loads(cli.stdout)["version_id"], str(args["version_id"]))
        protocol_id = uuid4()
        admin.execute("""
            INSERT INTO ar.evaluation_protocols
                (workspace_id, project_id, id, dataset_version_id, name, operator_version, evaluator_version,
                 primary_metric, direction, reporting_cutoff, minimum_gain, protocol_sha256)
            VALUES (%s, %s, %s, %s, 'Private validation fixture', 'bm25-v1', 'eval-v1',
                    'recall_at_10', 'maximize', 10, 0, %s)
        """, (*scope, protocol_id, result.id, "d" * 64))
        evaluation = dict(scope=Scope.parse(*scope), protocol_id=protocol_id, rankings={"validation": [str(source)]})
        scores = score_private_validation(evaluator, reader, **evaluation)
        self.assertEqual((scores.recall_at_10, scores.mrr_at_10, scores.question_count), (1, 1, 1))
        with self.assertRaises(ValueError):
            score_private_validation(evaluator, reader, **{**evaluation, "scope": Scope.parse(*other_scope)})
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            score_private_validation(execution, reader, **evaluation)
        campaign_id, baseline_id, candidate_id = (uuid4() for _ in range(3))
        with admin.transaction():
            admin.execute("""
                INSERT INTO ar.campaigns
                    (workspace_id, project_id, id, protocol_id, objective, status, graph_version,
                     max_experiments, max_parallel_experiments, experiments_admitted, row_version)
                VALUES (%s, %s, %s, %s, 'Compare retrieval', 'draft', 'test-v1', 2, 1, 2, 7)
            """, (*scope, campaign_id, protocol_id))
            admin.execute("""
                INSERT INTO ar.experiments
                    (workspace_id, project_id, campaign_id, id, kind, config_schema_version, fingerprint, status)
                VALUES (%s, %s, %s, %s, 'baseline', 1, %s, 'validated')
            """, (*scope, campaign_id, baseline_id, "e" * 64))
            admin.execute("""
                INSERT INTO ar.experiments
                    (workspace_id, project_id, campaign_id, id, parent_experiment_id, kind, operator_provenance,
                     config_schema_version, fingerprint, status)
                VALUES (%s, %s, %s, %s, %s, 'candidate',
                       '{"kind":"registered_operator","operator_version":"bm25-v1"}', 1, %s, 'validated')
            """, (*scope, campaign_id, candidate_id, baseline_id, "f" * 64))
            admin.execute("UPDATE ar.campaigns SET baseline_experiment_id = %s WHERE id = %s",
                          (baseline_id, campaign_id))

        def connect_control():
            connection = database(control.info.user, control.info.password)
            connection.execute("SET ROLE ar_control")
            return connection

        commands = PostgresCampaignCommands(connect_control, Scope.parse(*scope))
        receipt = commands.start(campaign_id, expected_revision=7)
        self.assertEqual(commands.start(campaign_id, expected_revision=7), receipt)
        job = commands.jobs.claim("evaluator-audit", ["campaign.run"])
        self.assertEqual(job.id, receipt.job_id)
        self.assertEqual(job.payload["candidate_experiment_ids"], [str(candidate_id)])
        self.assertEqual(admin.execute("""
            SELECT status, row_version, event_sequence FROM ar.campaigns WHERE id = %s
        """, (campaign_id,)).fetchone(), ("queued", 8, 1))
        self.assertTrue(commands.begin(job))
        self.assertTrue(commands.begin(job))
        self.assertEqual(admin.execute("""
            SELECT status, row_version, event_sequence FROM ar.campaigns WHERE id = %s
        """, (campaign_id,)).fetchone(), ("running", 9, 2))
        confirmation = commands.jobs.enqueue(
            f"audit-confirmation:{campaign_id}", "private_confirmation", campaign_id=campaign_id)
        other_job = commands.jobs.enqueue("audit-other", "evaluate", campaign_id=campaign_id, priority=99)
        with evaluator_cursor(evaluator, Scope.parse(*scope)) as cursor:
            cursor.execute("SELECT * FROM ar.claim_confirmation_job(%s, %s, %s)", (*scope, "audit-private"))
            leased_id, job_campaign, fence = cursor.fetchone()
            self.assertEqual((leased_id, job_campaign), (confirmation.id, campaign_id))
            cursor.execute("SELECT ar.finish_confirmation_job(%s, %s, %s, %s, %s, true)",
                           (*scope, other_job.id, "audit-private", fence))
            self.assertEqual(cursor.fetchone(), (False,))
            cursor.execute("SELECT ar.finish_confirmation_job(%s, %s, %s, %s, %s, true)",
                           (*scope, confirmation.id, "audit-private", fence))
            self.assertEqual(cursor.fetchone(), (True,))
        self.assertEqual(commands.jobs.get(other_job.id).status, "queued")

        objects = admin_s3.list_object_versions(Bucket=BUCKET, Prefix=f"{prefix}/{args['version_id']}/")
        self.assertEqual(len(objects["Versions"]), 6)
        self.assertIn(first["VersionId"], {entry["VersionId"] for entry in objects["Versions"]})
        with self.assertRaisesRegex(ValueError, "different import"):
            import_private_benchmark(importer, writer, **{**args, "content": content.replace(b"seedling care", b"sprout care")})
        for connection, role in ((control, "ar_control"), (execution, "ar_execution")):
            with connection.transaction():
                connection.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    connection.execute("SELECT object_key FROM vault.split_objects")
        with evaluator.transaction():
            evaluator.execute("SET LOCAL ROLE ar_evaluator")
            evaluator.execute("SELECT set_config('app.workspace_id', %s, true)", (str(other_scope[0]),))
            self.assertEqual(evaluator.execute("SELECT count(*) FROM vault.split_objects").fetchone(), (0,))
            evaluator.execute("SELECT set_config('app.workspace_id', %s, true)", (str(scope[0]),))
            rows = evaluator.execute("""
                SELECT o.kind,o.bucket,o.object_key,o.object_version,o.sha256,o.size_bytes,o.split_id
                FROM vault.split_objects o JOIN ar.benchmark_splits s
                  ON (o.workspace_id,o.project_id,o.split_id)=(s.workspace_id,s.project_id,s.id)
                WHERE s.dataset_version_id=%s AND s.split='holdout'
            """, (result.id,)).fetchall()
        refs = tuple(SplitObjectRef(*row[:6]) for row in rows)
        ref = FrozenSplitRef(*scope, rows[0][6], "holdout", refs)

        def fetch(bucket, key, version):
            response = reader.get_object(Bucket=bucket, Key=key, VersionId=version)
            with response["Body"] as body:
                self.assertEqual(response.get("ServerSideEncryption"), "AES256")
                return VersionedObject(response["VersionId"], body.read())

        self.assertEqual(load_frozen_split(ref, fetch), (
            {"holdout": "garden watering frequency"}, {"holdout": {str(source)}}))
        label = ref.object("qrels")
        for client in (unrelated, s3()):
            with self.assertRaises(ClientError) as denied:
                client.get_object(Bucket=BUCKET, Key=label.object_key, VersionId=label.object_version)
            self.assertEqual(denied.exception.response["ResponseMetadata"]["HTTPStatusCode"], 403)
        with self.assertRaises(ClientError) as denied:
            reader.put_object(Bucket=BUCKET, Key=label.object_key, Body=b"unauthorized")
        self.assertEqual(denied.exception.response["ResponseMetadata"]["HTTPStatusCode"], 403)

        queued_id = uuid4()
        with control.transaction():
            control.execute("SET LOCAL ROLE ar_control")
            control.execute("SELECT set_config('app.workspace_id', %s, true)", (str(scope[0]),))
            control.execute("""
                INSERT INTO ar.benchmark_imports (workspace_id, project_id, id, corpus_id, dataset_id, name, content)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (*scope, queued_id, corpus_id, args["dataset_id"], args["name"], content))
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), control.transaction():
            control.execute("SET LOCAL ROLE ar_control")
            control.execute("SELECT content FROM ar.benchmark_imports")
        worker_scope = dict(workspace_id=scope[0], project_id=scope[1])
        self.assertTrue(process_queued_import(importer, InterruptedUpload(writer), **worker_scope))
        self.assertEqual(admin.execute("SELECT status FROM ar.benchmark_imports WHERE id=%s", (queued_id,)).fetchone(),
                         ("queued",))
        self.assertIsNone(admin.execute("SELECT 1 FROM ar.dataset_versions WHERE id=%s", (queued_id,)).fetchone())
        self.assertFalse(process_queued_import(importer, writer, **worker_scope))
        admin.execute("""
            UPDATE ar.benchmark_imports SET eligible_at = clock_timestamp()
            WHERE (workspace_id, project_id, id) = (%s, %s, %s)
        """, (*scope, queued_id))
        self.assertTrue(process_queued_import(importer, writer, **worker_scope))
        self.assertFalse(process_queued_import(importer, writer, **worker_scope))
        self.assertEqual(admin.execute("SELECT status, content FROM ar.benchmark_imports WHERE id=%s",
                                       (queued_id,)).fetchone(), ("ready", None))
        self.assertEqual(admin.execute("SELECT status FROM ar.dataset_versions WHERE id=%s", (queued_id,)).fetchone(),
                         ("frozen",))
        versions = admin_s3.list_object_versions(Bucket=BUCKET, Prefix=f"{prefix}/{queued_id}/")
        self.assertEqual(len(versions["Versions"]), 6)


if __name__ == "__main__":
    unittest.main()
