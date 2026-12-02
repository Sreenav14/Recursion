"""Independently score the exact validation artifacts produced by ranking workers."""

import json
import logging
from hashlib import sha256

from ..kernel import fingerprint
from .private_validation import evaluator_cursor, fetch_encrypted_version, score_private_validation

logger = logging.getLogger(__name__)
MAX_RANKINGS_BYTES = 8 * 1024 * 1024


def score_pending_validation(connection, s3, *, scope):
    scope_ids = (scope.workspace_id, scope.project_id)
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            SELECT t.campaign_id, t.experiment_id, t.id, c.protocol_id, s.id,
                   s.split_sha256, a.object_key, a.object_version, a.sha256, a.size_bytes
            FROM ar.experiment_attempts t
            JOIN ar.campaigns c ON (c.workspace_id, c.project_id, c.id) =
                                  (t.workspace_id, t.project_id, t.campaign_id)
            JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                                             (c.workspace_id, c.project_id, c.protocol_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id) =
                                          (p.workspace_id, p.project_id, p.dataset_version_id)
            JOIN ar.attempt_artifacts link ON (link.workspace_id, link.project_id, link.campaign_id, link.attempt_id) =
                                               (t.workspace_id, t.project_id, t.campaign_id, t.id)
            JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
                                   (link.workspace_id, link.project_id, link.artifact_id)
            WHERE (t.workspace_id, t.project_id) = (%s, %s)
                AND c.status = 'running' AND t.status = 'succeeded' AND t.purpose = 'validation'
                AND s.split = 'validation' AND link.kind = 'rankings'
                AND a.bucket = 'ar-artifacts' AND a.status = 'ready'
                AND NOT EXISTS (
                    SELECT FROM ar.evaluations e WHERE
                        (e.workspace_id, e.project_id, e.campaign_id, e.attempt_id, e.stage) =
                        (t.workspace_id, t.project_id, t.campaign_id, t.id, 'validation'))
            ORDER BY t.created_at, t.id
        """, scope_ids)
        pending = cursor.fetchall()
    completed = False
    for row in pending:
        try:
            _score_registered(connection, s3, scope, row)
        except Exception as error:
            logger.warning("Validation attempt %s deferred (%s).", row[2], type(error).__name__)
        else:
            completed = True
    return completed


def _score_registered(connection, s3, scope, row):
    campaign, experiment, attempt, protocol, split, split_digest, key, version, digest, size = row
    if not 0 < size <= MAX_RANKINGS_BYTES:
        raise ValueError("Invalid validation ranking artifact size.")
    obj = fetch_encrypted_version(s3, "ar-artifacts", key, version, size)
    if obj.version != version or len(obj.data) != size or sha256(obj.data).hexdigest() != digest:
        raise ValueError("Validation ranking artifact integrity check failed.")
    rankings = json.loads(obj.data)
    if not isinstance(rankings, dict):
        raise ValueError("Validation rankings must map questions to ordered document IDs.")
    metrics = score_private_validation(connection, s3, scope=scope, protocol_id=protocol, rankings=rankings)
    identity = (scope.workspace_id, scope.project_id, campaign)
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            INSERT INTO ar.evaluations (workspace_id, project_id, campaign_id, experiment_id, attempt_id,
                split_id, stage, evaluation_key, evaluator_build, input_sha256, passed)
            VALUES (%s, %s, %s, %s, %s, %s, 'validation', %s, 'private-validation-v1', %s, true)
            ON CONFLICT (workspace_id, project_id, campaign_id, attempt_id, stage) DO NOTHING RETURNING id
        """, (*identity, experiment, attempt, split, f"validation:{attempt}", fingerprint([split_digest, digest])))
        evaluation = cursor.fetchone()
        if evaluation is None:
            return
        cursor.executemany("""
            INSERT INTO ar.metrics (workspace_id, project_id, campaign_id, evaluation_id,
                metric_name, value, unit, sample_count)
            VALUES (%s, %s, %s, %s, %s, %s, 'ratio', %s)
        """, [(*identity, evaluation[0], name, value, metrics.question_count)
              for name, value in (("recall_at_10", metrics.recall_at_10), ("mrr_at_10", metrics.mrr_at_10))])
