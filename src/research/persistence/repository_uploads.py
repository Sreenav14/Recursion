"""Inspect exact, staged archives outside the HTTP request and publish with the job fence."""

import json
from uuid import UUID

from ..api.object_storage import ObjectRef, ObjectStorageError, sha256_hex
from ..knowledge.repository_snapshot import InvalidRepository, inspect_zip
from .jobs import PostgresJobs


def work_repository_intake(connect, scope, owner, objects):
    ids = (scope.workspace_id, scope.project_id)
    queue = PostgresJobs(connect, scope)
    with queue._transaction() as cursor:
        cursor.execute("SELECT ar.requeue_repository_intake(%s, %s)", ids)
        job = queue._claim(cursor, owner, ("repository_intake",), lease_seconds=120)
    if job is None:
        return False
    payload = job.payload
    digest = payload["archive_sha256"]
    key = f"{ids[0]}/{ids[1]}/repository/{digest}"
    version = payload["version"]
    reference = ObjectRef("ar-artifacts", key, version, digest, payload["size"])
    result, error, outcome = None, None, "succeeded"
    try:
        content = objects.read(reference)
        if len(content) != reference.size_bytes or sha256_hex(content) != digest:
            raise ObjectStorageError("The source archive did not match its recorded checksum and size.")
        result = inspect_zip(content)
    except InvalidRepository:
        outcome, error = "failed", "invalid_repository"
    except ObjectStorageError:
        outcome = "reconciling" if job.attempt_count < job.max_attempts else "failed"
        error = "archive_unavailable"
    with queue._transaction() as cursor:
        cursor.execute("SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s) FOR SHARE", ids)
        if cursor.fetchone() != ("active",):
            outcome, error = "failed", "project_unavailable"
        cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, %s, %s)",
                       (*ids, job.id, owner, job.fencing_token, outcome, error))
        if not cursor.fetchone()[0]:
            return True
        if outcome == "succeeded":
            cursor.execute("""
                INSERT INTO ar.repository_snapshots (workspace_id, project_id, id, created_by, archive_sha256,
                     archive_size, object_key, object_version, manifest_sha256, analysis)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb) ON CONFLICT (workspace_id, project_id, id) DO NOTHING
            """, (*ids, UUID(payload["snapshot_id"]), UUID(payload["created_by"]), digest, reference.size_bytes,
                  key, version, result["manifest_sha256"], json.dumps(result, allow_nan=False)))
        elif outcome == "failed":
            cursor.execute("""
                UPDATE ar.staged_assets SET state = 'staging', expires_at = clock_timestamp()
                WHERE (workspace_id, project_id, bucket, object_key, object_version) = (%s, %s, 'ar-artifacts', %s, %s)
                    AND NOT EXISTS (SELECT 1 FROM ar.repository_snapshots
                        WHERE (workspace_id, project_id, archive_sha256) = (%s, %s, %s))
            """, (*ids, key, version, *ids, digest))
    return True
