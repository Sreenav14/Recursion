"""Independently score the exact validation artifacts produced by ranking workers."""

import json
import logging
from hashlib import sha256
from uuid import uuid4

from botocore.exceptions import ClientError, ConnectionError as S3ConnectionError, HTTPClientError

from ..kernel import fingerprint
from ..kernel.runtime_build import runtime_build_sha256
from .private_validation import evaluator_cursor, fetch_encrypted_version, score_private_validation
from .protocol_policy import RetrievalConstraints, read_rankings

logger = logging.getLogger(__name__)
MAX_RANKINGS_BYTES = 8 * 1024 * 1024


def score_pending_validation(connection, s3, *, scope):
    scope_ids = (scope.workspace_id, scope.project_id)
    token = uuid4()
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            SELECT t.campaign_id, t.experiment_id, t.id, c.protocol_id, s.id,
                   s.split_sha256, a.object_key, a.object_version, a.sha256, a.size_bytes, p.constraints, t.provider
            FROM ar.experiment_attempts t
            JOIN ar.campaigns c ON (c.workspace_id, c.project_id, c.id) =
                                  (t.workspace_id, t.project_id, t.campaign_id)
            JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                                             (c.workspace_id, c.project_id, c.protocol_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id) =
                                          (p.workspace_id, p.project_id, p.dataset_version_id)
            LEFT JOIN ar.attempt_artifacts link ON (link.workspace_id, link.project_id, link.campaign_id, link.attempt_id) =
                                               (t.workspace_id, t.project_id, t.campaign_id, t.id)
                                               AND link.kind = 'rankings'
            LEFT JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
                                   (link.workspace_id, link.project_id, link.artifact_id)
                                   AND a.bucket = 'ar-artifacts' AND a.status = 'ready'
            LEFT JOIN ar.validation_claims claim
                ON (claim.workspace_id, claim.project_id, claim.campaign_id, claim.attempt_id) =
                   (t.workspace_id, t.project_id, t.campaign_id, t.id)
            WHERE (t.workspace_id, t.project_id) = (%s, %s)
                AND c.status = 'running' AND t.status = 'succeeded' AND t.purpose = 'validation'
                AND s.split = 'validation'
                AND (claim.status IS NULL OR (claim.status IN ('leased', 'retry')
                                              AND claim.available_at <= clock_timestamp()))
                AND NOT EXISTS (
                    SELECT FROM ar.evaluations e WHERE
                        (e.workspace_id, e.project_id, e.campaign_id, e.attempt_id, e.stage) =
                        (t.workspace_id, t.project_id, t.campaign_id, t.id, 'validation'))
            ORDER BY t.created_at, t.id LIMIT 1
        """, scope_ids)
        row = cursor.fetchone()
        if row is None:
            return False
        identity = (*scope_ids, row[0], row[2])
        cursor.execute("""
            INSERT INTO ar.validation_claims AS claim
                (workspace_id, project_id, campaign_id, attempt_id, token, attempt_count, available_at, status)
            VALUES (%s, %s, %s, %s, %s, 1, clock_timestamp() + interval '5 minutes', 'leased')
            ON CONFLICT (workspace_id, project_id, campaign_id, attempt_id) DO UPDATE SET
                token = excluded.token, attempt_count = LEAST(claim.attempt_count + 1, 3),
                available_at = excluded.available_at,
                status = CASE WHEN claim.attempt_count >= 3 THEN 'failed' ELSE 'leased' END,
                last_error = CASE WHEN claim.attempt_count >= 3 THEN 'lease_expired' ELSE claim.last_error END
            WHERE claim.status IN ('leased', 'retry') AND claim.available_at <= clock_timestamp()
            RETURNING status, attempt_count
        """, (*identity, token))
        receipt = cursor.fetchone()
    if receipt is None:
        return False
    if receipt[0] == "failed":
        return True
    try:
        _score_registered(connection, s3, scope, row, claim=(token, receipt[1]))
    except (ValueError, ClientError, OSError, S3ConnectionError, HTTPClientError) as error:
        http_status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) if isinstance(error, ClientError) else 0
        permanent = isinstance(error, ValueError) or http_status in (400, 401, 403, 404)
        reason = "invalid_input" if permanent else "storage_unavailable"
        status = "failed" if permanent or receipt[1] >= 3 else "retry"
        logger.warning("Validation attempt %s %s (%s).", row[2], status, reason)
        with evaluator_cursor(connection, scope) as cursor:
            _finish_claim(cursor, identity, token, status, reason, 15 * 2 ** (receipt[1] - 1))
    return True


def _finish_claim(cursor, identity, token, status, reason=None, delay=0):
    cursor.execute("""
        UPDATE ar.validation_claims
        SET status = %s, last_error = %s, available_at = clock_timestamp() + make_interval(secs => %s)
        WHERE (workspace_id, project_id, campaign_id, attempt_id) = (%s, %s, %s, %s)
            AND token = %s AND status = 'leased' AND available_at > clock_timestamp()
    """, (status, reason, delay, *identity, token))
    return cursor.rowcount == 1


def _score_registered(connection, s3, scope, row, *, claim=None):
    campaign, experiment, attempt, protocol, split, split_digest, key, version, digest, size, *details = row
    if size is None or not 0 < size <= MAX_RANKINGS_BYTES:
        raise ValueError("Invalid validation ranking artifact size.")
    obj = fetch_encrypted_version(s3, "ar-artifacts", key, version, size)
    if obj.version != version or len(obj.data) != size or sha256(obj.data).hexdigest() != digest:
        raise ValueError("Validation ranking artifact integrity check failed.")
    policy = details[0] if details else {}
    backend = details[1] if len(details) > 1 else None
    rule = RetrievalConstraints.model_validate(policy)
    rankings, evidence = read_rankings(json.loads(obj.data), rule, backend=backend)
    identity = (scope.workspace_id, scope.project_id, campaign)
    if claim is not None:
        with evaluator_cursor(connection, scope) as cursor:
            cursor.execute("""
                UPDATE ar.validation_claims SET available_at = clock_timestamp() + interval '5 minutes'
                WHERE (workspace_id, project_id, campaign_id, attempt_id) = (%s, %s, %s, %s)
                    AND status = 'leased' AND token = %s AND available_at > clock_timestamp()
            """, (*identity, attempt, claim[0]))
            if cursor.rowcount != 1:
                return
    metrics = score_private_validation(connection, s3, scope=scope, protocol_id=protocol, rankings=rankings)
    constraints = rule.evaluate(metrics.question_count, **evidence)
    passed = all(result["passed"] for result in constraints.values())
    with evaluator_cursor(connection, scope) as cursor:
        if claim is not None:
            cursor.execute("""
                SELECT 1 FROM ar.campaigns WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                    AND status = 'running'
            """, identity)
            if cursor.fetchone() is None or not _finish_claim(cursor, (*identity, attempt), claim[0], "scored"):
                return
        cursor.execute("""
            INSERT INTO ar.evaluations (workspace_id, project_id, campaign_id, experiment_id, attempt_id,
                split_id, stage, evaluation_key, evaluator_build, input_sha256, passed, constraint_results)
            VALUES (%s, %s, %s, %s, %s, %s, 'validation', %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (workspace_id, project_id, campaign_id, attempt_id, stage) DO NOTHING RETURNING id
        """, (*identity, experiment, attempt, split, f"validation:{attempt}", f"private-validation-v1:{runtime_build_sha256()}",
              fingerprint([split_digest, digest, policy] if constraints else [split_digest, digest]),
              passed, json.dumps(constraints)))
        evaluation = cursor.fetchone()
        if evaluation is None:
            return
        cursor.executemany("""
            INSERT INTO ar.metrics (workspace_id, project_id, campaign_id, evaluation_id,
                metric_name, value, unit, sample_count)
            VALUES (%s, %s, %s, %s, %s, %s, 'ratio', %s)
        """, [(*identity, evaluation[0], name, value, metrics.question_count)
              for name, value in (("recall_at_10", metrics.recall_at_10), ("mrr_at_10", metrics.mrr_at_10))])
