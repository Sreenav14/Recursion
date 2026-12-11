"""Publish an operator-imported benchmark through the existing PostgreSQL vault."""

import hashlib
import json
from uuid import UUID, uuid4, uuid5

from botocore.exceptions import ClientError, ConnectionError as S3ConnectionError, HTTPClientError

from ..api.object_storage import ObjectStorageError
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


def process_queued_import(connection, s3, *, workspace_id: UUID, project_id: UUID, staging=None,
                          numeric_publisher=None, on_numeric_storage_outcome=None) -> bool:
    """Claim one submission and commit publication and its acknowledgement together.

    The optional observer is notified after a verified numeric registration or
    a caught storage failure, never for an empty poll or merely parsed input.
    """
    scope = workspace_id, project_id
    token = uuid4()
    # Read old schemas unchanged and never claim a numeric import unless
    # a trusted publisher is configured for this worker.
    spec_column = ", numeric_spec" if numeric_publisher is not None else ", NULL"
    if s3 is None and numeric_publisher is None:
        return False
    kind_filter = ("AND numeric_spec IS NOT NULL" if s3 is None
                   else "" if numeric_publisher is not None else "AND corpus_id IS NOT NULL")
    with connection.transaction(), connection.cursor() as cursor:
        _importer_scope(cursor, workspace_id)
        cursor.execute(f"""
            SELECT id, corpus_id, dataset_id, name, content, attempts{spec_column} FROM ar.benchmark_imports
            WHERE {SCOPE} AND status = 'queued' AND eligible_at <= clock_timestamp() {kind_filter}
            ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
        """, scope)
        row = cursor.fetchone()
        if row is None:
            return False
        ident, corpus_id, dataset_id, name, content, attempts, spec = row
        if attempts >= 3:
            cursor.execute(f"""UPDATE ar.benchmark_imports SET status = 'failed', content = NULL, claim_token = NULL
                WHERE {SCOPE} AND id = %s""", (*scope, ident))
            return True
        cursor.execute(f"""
            UPDATE ar.benchmark_imports SET claim_token = %s, attempts = attempts + 1,
                eligible_at = clock_timestamp() + interval '10 minutes'
            WHERE {SCOPE} AND id = %s
        """, (token, *scope, ident))
    verified = False
    storage_failed = False
    try:
        if spec is not None:
            from .numeric_dataset_registration import publish_queued_development

            publish_queued_development(connection, scope, dataset_id=dataset_id, version_id=ident,
                                    name=name, content=bytes(content), spec=spec, token=token,
                                    publisher=numeric_publisher)
            verified = True
        else:
            import_private_benchmark(connection, s3, workspace_id=workspace_id, project_id=project_id,
                                     corpus_id=corpus_id, dataset_id=dataset_id, version_id=ident,
                                     name=name, content=bytes(content), claim_token=token, staging=staging)
    except (ValueError, ClientError, OSError, S3ConnectionError, HTTPClientError, ObjectStorageError) as error:
        storage_failed = spec is not None and not isinstance(error, ValueError)
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode") if isinstance(error, ClientError) else None
        failed = isinstance(error, ValueError) or status in (400, 401, 403, 404) or attempts >= 2
        with connection.transaction(), connection.cursor() as cursor:
            _importer_scope(cursor, workspace_id)
            cursor.execute(f"""
                UPDATE ar.benchmark_imports SET status = %s, content = CASE WHEN %s THEN NULL ELSE content END,
                    claim_token = NULL, eligible_at = clock_timestamp() + make_interval(secs => %s)
                WHERE {SCOPE} AND id = %s AND claim_token = %s AND eligible_at > clock_timestamp()
            """, ("failed" if failed else "queued", failed, 15 * 2 ** attempts, *scope, ident, token))
    if on_numeric_storage_outcome is not None and (verified or storage_failed):
        on_numeric_storage_outcome(verified)
    return True


def _acknowledge_import(cursor, scope, version, token):
    if token is None:
        return
    cursor.execute(f"""
        UPDATE ar.benchmark_imports SET status = 'ready', content = NULL, claim_token = NULL
        WHERE {SCOPE} AND id = %s AND claim_token = %s AND status = 'queued'
            AND eligible_at > clock_timestamp()
    """, (*scope, version, token))
    if cursor.rowcount != 1:
        raise InvalidBenchmarkImport("The import claim expired before publication.")


def _registration_state(cursor, scope, version_id, dataset_id, corpus_id, manifest, name):
    cursor.execute(f"SELECT name FROM ar.datasets WHERE {SCOPE} AND id = %s", (*scope, dataset_id))
    dataset = cursor.fetchone()
    if dataset is not None and dataset != (name,):
        raise InvalidBenchmarkImport("The dataset already has a different name.")
    cursor.execute(f"""
        SELECT dataset_id, corpus_version_id, manifest_sha256, status
        FROM ar.dataset_versions WHERE {SCOPE} AND id = %s
    """, (*scope, version_id))
    current = cursor.fetchone()
    if current is not None and current != (dataset_id, corpus_id, manifest, "frozen"):
        raise InvalidBenchmarkImport("This version ID already refers to a different import.")
    return dataset, current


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
    dataset_id: UUID, version_id: UUID, name: str, content: bytes, claim_token=None, staging=None,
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
        cursor.execute("SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s)", scope)
        if cursor.fetchone() != ("active",):
            raise InvalidBenchmarkImport("The project is no longer active.")
        cursor.execute(f"SELECT status FROM ar.corpus_versions WHERE {SCOPE} AND id = %s", (*scope, corpus_id))
        if cursor.fetchone() != ("frozen",):
            raise InvalidBenchmarkImport("The selected project must contain the frozen corpus.")
        cursor.execute(f"SELECT source_id FROM ar.corpus_documents WHERE {SCOPE} AND corpus_version_id = %s",
                       (*scope, corpus_id))
        document_ids = {str(row[0]) for row in cursor.fetchall()}
    try:
        splits = parse_benchmark_jsonl(content, document_ids)
    except ValueError as error:
        raise InvalidBenchmarkImport(str(error)) from error
    summaries = tuple((split, len(inputs.queries), inputs.content_digest) for split, inputs in splits.items())
    manifest = fingerprint({"corpus_version_id": str(corpus_id), "splits": summaries})
    result = DatasetVersion(version_id, dataset_id, name, scope, corpus_id, summaries)
    with connection.transaction(), connection.cursor() as cursor:
        _importer_scope(cursor, workspace_id)
        _, current = _registration_state(cursor, scope, version_id, dataset_id, corpus_id, manifest, name)
        if current is not None:
            _acknowledge_import(cursor, scope, version_id, claim_token)
            return result
    if s3.get_bucket_versioning(Bucket=BENCHMARK_BUCKET).get("Status") != "Enabled":
        raise ValueError("Versioning must be enabled on the benchmark bucket.")
    staged = {}
    for split, inputs in splits.items():
        staged[split] = []
        for kind, values in (("queries", dict(inputs.queries)),
                             ("qrels", {key: sorted(ids) for key, ids in inputs.labels.items()})):
            body = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
            sha = hashlib.sha256(body).hexdigest()
            key = f"private/{workspace_id}/{project_id}/{version_id}/{split}/{kind}-{sha}.json"
            if staging is not None:
                staging.begin(BENCHMARK_BUCKET, key)
            saved = _write_object(s3, key, kind, body)
            if staging is not None:
                staging.written(BENCHMARK_BUCKET, key, saved.object_version)
            staged[split].append(saved)
    with connection.transaction(), connection.cursor() as cursor:
        _importer_scope(cursor, workspace_id)
        for key in (f"private-version:{version_id}", f"private-dataset:{dataset_id}"):
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{workspace_id}/{project_id}/{key}",))
        cursor.execute("SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s)", scope)
        if cursor.fetchone() != ("active",):
            raise InvalidBenchmarkImport("The project is no longer active.")
        dataset, current = _registration_state(cursor, scope, version_id, dataset_id, corpus_id, manifest, name)
        if current is not None:
            _acknowledge_import(cursor, scope, version_id, claim_token)
            return result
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
            for ref in staged[split]:
                cursor.execute("""
                    INSERT INTO vault.split_objects
                      (workspace_id, project_id, split_id, kind, bucket, object_key, object_version, sha256, size_bytes)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """, (*scope, split_id, ref.kind, ref.bucket, ref.object_key, ref.object_version,
                      ref.sha256, ref.size_bytes))
                if staging is not None:
                    staging.registered(cursor, ref.bucket, ref.object_key, ref.object_version)
        cursor.execute(f"UPDATE ar.dataset_versions SET status = 'frozen', frozen_at = now() WHERE {SCOPE} AND id = %s",
                       (*scope, version_id))
        _acknowledge_import(cursor, scope, version_id, claim_token)
        return result
