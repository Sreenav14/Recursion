"""Publish an operator-imported benchmark through the existing PostgreSQL vault."""

import hashlib
import json
from uuid import UUID, uuid5

from botocore.exceptions import ClientError

from ..kernel import fingerprint
from .benchmark import BENCHMARK_BUCKET, SplitObjectRef, VersionedObject, load_versioned_object
from .datasets import DatasetVersion, parse_benchmark_jsonl

MAX_BENCHMARK_BYTES = 2 * 1024 * 1024
SCOPE = "workspace_id = %s AND project_id = %s"


class InvalidBenchmarkImport(ValueError):
    """Reject bad benchmark inputs without treating service errors as terminal."""


def _importer_scope(cursor, workspace_id: UUID) -> None:
    cursor.execute("""
        SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
        FROM pg_roles WHERE rolname = session_user
    """)
    if cursor.fetchone() != (False,):
        raise PermissionError("Use a dedicated benchmark importer database login.")
    cursor.execute("SET LOCAL ROLE ar_benchmark_importer")
    cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(workspace_id),))


def process_queued_import(connection, s3, *, workspace_id: UUID, project_id: UUID) -> bool:
    """Claim one submission and commit publication and its acknowledgement together."""
    scope = workspace_id, project_id
    with connection.transaction(), connection.cursor() as cursor:
        _importer_scope(cursor, workspace_id)
        cursor.execute(f"""
            SELECT id, corpus_id, dataset_id, name, content FROM ar.benchmark_imports
            WHERE {SCOPE} AND status = 'queued'
            ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
        """, scope)
        row = cursor.fetchone()
        if row is None:
            return False
        ident, corpus_id, dataset_id, name, content = row
        cursor.execute("SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s)", scope)
        status = "failed"
        if cursor.fetchone() == ("active",):
            try:
                import_private_benchmark(
                    connection, s3, workspace_id=workspace_id, project_id=project_id, corpus_id=corpus_id,
                    dataset_id=dataset_id, version_id=ident, name=name, content=bytes(content),
                )
            except InvalidBenchmarkImport:
                # The nested transaction rolls back incomplete catalog rows.
                # Parser errors can contain input values and stay inside this role.
                pass
            else:
                status = "ready"
        cursor.execute(f"UPDATE ar.benchmark_imports SET status = %s, content = NULL WHERE {SCOPE} AND id = %s",
                       (status, *scope, ident))
        return True


def _write_object(s3, key: str, kind: str, body: bytes) -> SplitObjectRef:
    digest = hashlib.sha256(body).hexdigest()
    try:
        result = s3.put_object(
            Bucket=BENCHMARK_BUCKET, Key=key, Body=body, ContentType="application/json",
            IfNoneMatch="*", ServerSideEncryption="AES256",
        )
    except ClientError as error:
        if error.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
            raise
        result = s3.head_object(Bucket=BENCHMARK_BUCKET, Key=key)
    ref = SplitObjectRef(kind, BENCHMARK_BUCKET, key, result.get("VersionId") or "",
                         digest, len(body))

    def fetch(bucket: str, object_key: str, version: str) -> VersionedObject:
        response = s3.get_object(Bucket=bucket, Key=object_key, VersionId=version)
        with response["Body"] as stream:
            if response.get("ServerSideEncryption") != "AES256":
                raise ValueError("The private benchmark object is missing verified server-side encryption.")
            return VersionedObject(response.get("VersionId") or "", stream.read(len(body) + 1))

    load_versioned_object(ref, fetch)
    return ref


def import_private_benchmark(
    connection, s3, *, workspace_id: UUID, project_id: UUID, corpus_id: UUID,
    dataset_id: UUID, version_id: UUID, name: str, content: bytes,
) -> DatasetVersion:
    """Validate, write six exact S3 versions, then freeze in one DB transaction.

    The caller supplies a dedicated database login and a scoped S3 client.
    Reusing the version ID is a retry of the same publication.
    """
    name = name.strip()
    if not name or len(name) > 120:
        raise InvalidBenchmarkImport("Dataset name must be 1–120 characters.")
    if not content or len(content) > MAX_BENCHMARK_BYTES:
        raise InvalidBenchmarkImport("Benchmark JSONL must be nonempty and no larger than 2 MiB.")
    scope = (workspace_id, project_id)
    with connection.transaction(), connection.cursor() as cursor:
        _importer_scope(cursor, workspace_id)
        for key in (f"private-version:{version_id}", f"private-dataset:{dataset_id}"):
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                           (f"{workspace_id}/{project_id}/{key}",))
        cursor.execute(f"SELECT status FROM ar.corpus_versions WHERE {SCOPE} AND id = %s", (*scope, corpus_id))
        if cursor.fetchone() != ("frozen",):
            raise InvalidBenchmarkImport("The selected project must contain the frozen corpus.")
        cursor.execute(f"SELECT source_id FROM ar.corpus_documents WHERE {SCOPE} AND corpus_version_id = %s",
                       (*scope, corpus_id))
        try:
            splits = parse_benchmark_jsonl(content, {str(row[0]) for row in cursor.fetchall()})
        except ValueError as error:
            raise InvalidBenchmarkImport(str(error)) from error
        summaries = tuple((split, len(inputs.queries), inputs.content_digest) for split, inputs in splits.items())
        manifest = fingerprint({"corpus_version_id": str(corpus_id), "splits": summaries})
        result = DatasetVersion(version_id, dataset_id, name, scope, corpus_id, summaries)
        cursor.execute(f"SELECT name FROM ar.datasets WHERE {SCOPE} AND id = %s", (*scope, dataset_id))
        dataset = cursor.fetchone()
        if dataset is not None and dataset != (name,):
            raise InvalidBenchmarkImport("The dataset already has a different name.")
        cursor.execute(f"""
            SELECT dataset_id, corpus_version_id, manifest_sha256, status
            FROM ar.dataset_versions WHERE {SCOPE} AND id = %s
        """, (*scope, version_id))
        current = cursor.fetchone()
        if current is not None:
            if current != (dataset_id, corpus_id, manifest, "frozen"):
                raise InvalidBenchmarkImport("This version ID already refers to a different import.")
            return result
        if s3.get_bucket_versioning(Bucket=BENCHMARK_BUCKET).get("Status") != "Enabled":
            raise ValueError("Versioning must be enabled on the benchmark bucket.")
        if dataset is None:
            cursor.execute("INSERT INTO ar.datasets (workspace_id, project_id, id, name) VALUES (%s,%s,%s,%s)",
                           (*scope, dataset_id, name))
        cursor.execute(f"SELECT coalesce(max(revision), 0) + 1 FROM ar.dataset_versions WHERE {SCOPE} AND dataset_id = %s",
                       (*scope, dataset_id))
        revision = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO ar.dataset_versions
              (workspace_id, project_id, id, dataset_id, corpus_version_id, revision, manifest_sha256, status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'draft')
        """, (*scope, version_id, dataset_id, corpus_id, revision, manifest))
        for split, inputs in splits.items():
            split_id = uuid5(version_id, split)
            cursor.execute("""
                INSERT INTO ar.benchmark_splits
                  (workspace_id, project_id, id, dataset_version_id, split, split_sha256, query_count)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
            """, (*scope, split_id, version_id, split, inputs.content_digest, len(inputs.queries)))
            for kind, values in (("queries", dict(inputs.queries)),
                                 ("qrels", {key: sorted(ids) for key, ids in inputs.labels.items()})):
                body = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
                sha = hashlib.sha256(body).hexdigest()
                key = f"private/{workspace_id}/{project_id}/{version_id}/{split}/{kind}-{sha}.json"
                ref = _write_object(s3, key, kind, body)
                cursor.execute("""
                    INSERT INTO vault.split_objects
                      (workspace_id, project_id, split_id, kind, bucket, object_key, object_version, sha256, size_bytes)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """, (*scope, split_id, kind, ref.bucket, ref.object_key, ref.object_version,
                      ref.sha256, ref.size_bytes))
        cursor.execute(f"UPDATE ar.dataset_versions SET status = 'frozen', frozen_at = now() WHERE {SCOPE} AND id = %s",
                       (*scope, version_id))
        return result
