"""Score private validation rankings using evaluator-only benchmark objects."""

from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from uuid import UUID

from ..kernel import Scope
from .benchmark import BenchmarkInputs, FrozenSplitRef, SplitObjectRef, VersionedObject, load_frozen_split
from .metrics import Metrics, score_rankings


@contextmanager
def evaluator_cursor(connection, scope: Scope):
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("""
            SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
            FROM pg_roles WHERE rolname = session_user
        """)
        if cursor.fetchone() != (False,):
            raise PermissionError("Use a dedicated evaluator database login.")
        cursor.execute("SET LOCAL ROLE ar_evaluator")
        cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(scope.workspace_id),))
        yield cursor


def score_private_validation(
    connection, s3, *, scope: Scope, protocol_id: UUID, rankings: Mapping[str, Sequence[str]],
) -> Metrics:
    """Read the protocol's frozen validation split and return aggregate scores."""
    scope_ids = (scope.workspace_id, scope.project_id)
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            SELECT split.id, dataset.corpus_version_id, split.split_sha256, split.query_count
            FROM ar.evaluation_protocols AS protocol
            JOIN ar.dataset_versions AS dataset
                ON (dataset.workspace_id, dataset.project_id, dataset.id) =
                   (protocol.workspace_id, protocol.project_id, protocol.dataset_version_id)
            JOIN ar.benchmark_splits AS split
                ON (split.workspace_id, split.project_id, split.dataset_version_id) =
                   (dataset.workspace_id, dataset.project_id, dataset.id)
            JOIN ar.corpus_versions AS corpus
                ON (corpus.workspace_id, corpus.project_id, corpus.id) =
                   (dataset.workspace_id, dataset.project_id, dataset.corpus_version_id)
            WHERE (protocol.workspace_id, protocol.project_id, protocol.id) = (%s, %s, %s)
                AND protocol.reporting_cutoff = 10 AND protocol.primary_metric = 'recall_at_10'
                AND protocol.direction = 'maximize' AND split.split = 'validation'
                AND dataset.status = 'frozen' AND corpus.status = 'frozen'
        """, (*scope_ids, protocol_id))
        selected = cursor.fetchone()
        if selected is None:
            raise ValueError("No supported frozen validation protocol exists in this project.")
        split_id, corpus_id, digest, query_count = selected
        ref, document_ids = frozen_inputs(cursor, scope, split_id, corpus_id, "validation")

    benchmark = read_frozen_inputs(s3, ref, document_ids, digest, query_count)
    return score_rankings(benchmark.labels, rankings, document_ids=document_ids)


def frozen_inputs(cursor, scope, split_id, corpus_id, split):
    scope_ids = (scope.workspace_id, scope.project_id)
    cursor.execute("""
        SELECT kind, bucket, object_key, object_version, sha256, size_bytes
        FROM vault.split_objects WHERE (workspace_id, project_id, split_id) = (%s, %s, %s)
    """, (*scope_ids, split_id))
    objects = tuple(SplitObjectRef(*row) for row in cursor.fetchall())
    cursor.execute("""
        SELECT source_id FROM ar.corpus_documents
        WHERE (workspace_id, project_id, corpus_version_id) = (%s, %s, %s)
    """, (*scope_ids, corpus_id))
    return FrozenSplitRef(*scope_ids, split_id, split, objects), {str(row[0]) for row in cursor.fetchall()}


def read_frozen_inputs(s3, ref, document_ids, digest, query_count):
    sizes = {(item.bucket, item.object_key, item.object_version): item.size_bytes for item in ref.objects}

    def fetch(bucket: str, key: str, version: str) -> VersionedObject:
        return fetch_encrypted_version(s3, bucket, key, version, sizes[bucket, key, version])

    queries, labels = load_frozen_split(ref, fetch)
    benchmark = BenchmarkInputs.freeze(ref.split, queries, labels, document_ids)
    if len(queries) != query_count or benchmark.content_digest != digest:
        raise ValueError("Private benchmark inputs do not match their frozen manifest.")
    return benchmark


def fetch_encrypted_version(s3, bucket, key, version, size):
    response = s3.get_object(Bucket=bucket, Key=key, VersionId=version)
    with response["Body"] as stream:
        if response.get("ServerSideEncryption") != "AES256":
            raise ValueError("Private benchmark objects must use server-side encryption.")
        return VersionedObject(response.get("VersionId") or "", stream.read(size + 1))
