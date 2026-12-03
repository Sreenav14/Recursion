"""Reserve private holdouts before releasing their query references."""

from hashlib import sha256
import json
import logging
from uuid import uuid4

from botocore.exceptions import ClientError, ConnectionError, HTTPClientError

from .private_confirmation import store_versioned_json
from .private_validation import evaluator_cursor, frozen_inputs, read_frozen_inputs

logger = logging.getLogger(__name__)
RELEASE_BUCKET = "ar-holdout-queries"
MAX_RELEASE_BYTES = 2 * 1024 * 1024


def refresh_holdout_downloads(connection, s3, *, scope):
    """Mint short-lived, version-bound capabilities for still-active releases."""
    ids = scope.workspace_id, scope.project_id
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            SELECT r.campaign_id, r.finalization_id, r.sha256, r.object_version
            FROM vault.holdout_query_releases r
            JOIN ar.finalizations f ON (f.workspace_id, f.project_id, f.campaign_id, f.id) =
                (r.workspace_id, r.project_id, r.campaign_id, r.finalization_id)
            JOIN ar.campaigns c ON (c.workspace_id, c.project_id, c.id) =
                (r.workspace_id, r.project_id, r.campaign_id)
            WHERE (r.workspace_id, r.project_id) = (%s, %s) AND c.status = 'finalizing'
                AND f.status IN ('sealed', 'running')
                AND (r.download_until IS NULL OR r.download_until <= clock_timestamp() + interval '45 seconds')
            ORDER BY r.download_until NULLS FIRST, r.campaign_id LIMIT 32
        """, ids)
        releases = cursor.fetchall()
    for campaign, finalization, digest, version in releases:
        identity = (*ids, campaign, finalization)
        key = "/".join(map(str, (*identity, digest))) + ".json"
        url = s3.generate_presigned_url("get_object", Params={
            "Bucket": RELEASE_BUCKET, "Key": key, "VersionId": version,
        }, ExpiresIn=120)
        with evaluator_cursor(connection, scope) as cursor:
            cursor.execute("""
                UPDATE vault.holdout_query_releases SET download_url = %s,
                    download_until = clock_timestamp() + interval '90 seconds'
                WHERE (workspace_id, project_id, campaign_id, finalization_id) = (%s, %s, %s, %s)
                    AND object_version = %s
            """, (url, *identity, version))
    return bool(releases)
def reserve_pending_holdouts(connection, s3, *, scope, staging=None):
    ids = scope.workspace_id, scope.project_id
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            SELECT c.id, f.id, s.id, d.corpus_version_id, s.split_sha256, s.query_count
            FROM ar.campaigns c
            JOIN ar.finalizations f ON (f.workspace_id, f.project_id, f.campaign_id) =
                                        (c.workspace_id, c.project_id, c.id)
            JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                                               (c.workspace_id, c.project_id, c.protocol_id)
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
                                           (p.workspace_id, p.project_id, p.dataset_version_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id, s.id) =
                                           (d.workspace_id, d.project_id, d.id, f.holdout_split_id)
            WHERE (c.workspace_id, c.project_id) = (%s, %s)
                AND c.status = 'finalizing' AND f.status = 'sealed' AND s.split = 'holdout'
                AND d.status = 'frozen' AND ar.supports_retrieval_constraints(p.constraints)
                AND f.baseline_experiment_id = c.baseline_experiment_id
                AND f.candidate_experiment_id = c.best_experiment_id
                AND NOT EXISTS (SELECT FROM vault.holdout_release_claims claim WHERE
                    (claim.workspace_id, claim.project_id, claim.campaign_id, claim.finalization_id) =
                    (f.workspace_id, f.project_id, f.campaign_id, f.id)
                    AND claim.eligible_at > clock_timestamp())
                AND NOT EXISTS (SELECT FROM vault.holdout_query_releases r WHERE
                    (r.workspace_id, r.project_id, r.campaign_id, r.finalization_id) =
                    (f.workspace_id, f.project_id, f.campaign_id, f.id))
            ORDER BY c.updated_at, c.id LIMIT 32
        """, ids)
        pending = cursor.fetchall()
    advanced = False
    for campaign, finalization, split, corpus, digest, count in pending:
        identity = (*ids, campaign, finalization)
        token = uuid4()
        with evaluator_cursor(connection, scope) as cursor:
            attempt = _claim_release(cursor, identity, token)
        if attempt is None:
            continue
        try:
            with evaluator_cursor(connection, scope) as cursor:
                ref, document_ids = frozen_inputs(cursor, scope, split, corpus, "holdout")
            benchmark = read_frozen_inputs(s3, ref, document_ids, digest, count)
            query_bytes = json.dumps(dict(benchmark.queries), sort_keys=True, separators=(",", ":")).encode()
            if len(query_bytes) > MAX_RELEASE_BYTES:
                raise ValueError("Holdout queries exceed the ranking input limit.")
            with evaluator_cursor(connection, scope) as cursor:
                cursor.execute("""
                    INSERT INTO vault.holdout_consumptions
                      (workspace_id, project_id, campaign_id, finalization_id, holdout_sha256)
                    SELECT f.workspace_id, f.project_id, f.campaign_id, f.id, %s
                    FROM ar.finalizations f JOIN ar.campaigns c
                      ON (c.workspace_id, c.project_id, c.id) = (f.workspace_id, f.project_id, f.campaign_id)
                    WHERE (f.workspace_id, f.project_id, f.campaign_id, f.id) = (%s, %s, %s, %s)
                      AND f.status = 'sealed' AND c.status = 'finalizing'
                      AND EXISTS (SELECT FROM vault.holdout_release_claims claim
                          WHERE (claim.workspace_id, claim.project_id, claim.campaign_id, claim.finalization_id) =
                              (f.workspace_id, f.project_id, f.campaign_id, f.id)
                              AND claim.token = %s AND claim.eligible_at > clock_timestamp())
                    ON CONFLICT DO NOTHING RETURNING id
                """, (benchmark.exposure_digest, *identity, token))
                if cursor.fetchone() is None:
                    cursor.execute("""
                        SELECT 1 FROM vault.holdout_consumptions
                        WHERE (workspace_id, project_id, campaign_id, finalization_id) = (%s, %s, %s, %s)
                            AND holdout_sha256 = %s
                    """, (*ids, campaign, finalization, benchmark.exposure_digest))
                    if cursor.fetchone() is None:
                        _close_claim(cursor, identity, token, failed=True)
                        advanced = True
                        continue
            _publish_release(connection, s3, scope, campaign, finalization, benchmark.exposure_digest, query_bytes,
                             token, staging=staging)
        except ValueError:
            with evaluator_cursor(connection, scope) as cursor:
                _close_claim(cursor, identity, token, failed=True)
            advanced = True
        except (ClientError, ConnectionError, HTTPClientError, OSError) as error:
            status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode") if isinstance(error, ClientError) else None
            if attempt >= 3 or status in (400, 401, 403, 404):
                with evaluator_cursor(connection, scope) as cursor:
                    _close_claim(cursor, identity, token, failed=True)
                advanced = True
            else:
                with evaluator_cursor(connection, scope) as cursor:
                    _close_claim(cursor, identity, token, failed=False, retry_delay=15 * 2 ** (attempt - 1))
                logger.warning("Finalization %s release attempt %s deferred.", finalization, attempt)
        else:
            advanced = True
    return advanced


def _claim_release(cursor, identity, token):
    cursor.execute("""
        INSERT INTO vault.holdout_release_claims AS claim
            (workspace_id, project_id, campaign_id, finalization_id, token, attempt_count, eligible_at)
        VALUES (%s, %s, %s, %s, %s, 1, clock_timestamp() + interval '5 minutes')
        ON CONFLICT (workspace_id, project_id, campaign_id, finalization_id) DO UPDATE
        SET token = excluded.token, attempt_count = LEAST(claim.attempt_count + 1, 3),
            eligible_at = excluded.eligible_at
        WHERE claim.eligible_at <= clock_timestamp() AND claim.attempt_count < 3
        RETURNING attempt_count
    """, (*identity, token))
    result = cursor.fetchone()
    if result is None:
        cursor.execute("""
            SELECT 1 FROM vault.holdout_release_claims
            WHERE (workspace_id, project_id, campaign_id, finalization_id) = (%s, %s, %s, %s)
                AND attempt_count = 3 AND eligible_at <= clock_timestamp()
        """, identity)
        if cursor.fetchone() is not None:
            cursor.execute("SELECT ar.mark_holdout_release_failed(%s, %s, %s, %s)", identity)
        return None
    return result[0]


def _close_claim(cursor, identity, token, *, failed, retry_delay=0):
    cursor.execute("""
        UPDATE vault.holdout_release_claims SET eligible_at = clock_timestamp() + make_interval(secs => %s)
        WHERE (workspace_id, project_id, campaign_id, finalization_id) = (%s, %s, %s, %s)
            AND token = %s AND eligible_at > clock_timestamp() RETURNING token
    """, (retry_delay, *identity, token))
    if cursor.fetchone() is not None and failed:
        cursor.execute("SELECT ar.mark_holdout_release_failed(%s, %s, %s, %s)", identity)


def _publish_release(connection, s3, scope, campaign, finalization, exposure_digest, content, token, *, staging=None):
    identity = (scope.workspace_id, scope.project_id, campaign, finalization)
    digest = sha256(content).hexdigest()
    key = "/".join(map(str, (*identity, digest))) + ".json"
    if staging is not None:
        staging.begin(RELEASE_BUCKET, key)
    version = store_versioned_json(s3, RELEASE_BUCKET, key, content)
    if staging is not None:
        staging.written(RELEASE_BUCKET, key, version)
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            INSERT INTO vault.holdout_query_releases
                (workspace_id, project_id, campaign_id, finalization_id, object_version, sha256, size_bytes)
            SELECT r.workspace_id, r.project_id, r.campaign_id, r.finalization_id, %s, %s, %s
            FROM vault.holdout_consumptions r
            JOIN ar.finalizations f ON (f.workspace_id, f.project_id, f.campaign_id, f.id) =
                (r.workspace_id, r.project_id, r.campaign_id, r.finalization_id)
            JOIN ar.campaigns c ON (c.workspace_id, c.project_id, c.id) =
                (f.workspace_id, f.project_id, f.campaign_id)
            JOIN vault.holdout_release_claims claim ON
                (claim.workspace_id, claim.project_id, claim.campaign_id, claim.finalization_id) =
                (r.workspace_id, r.project_id, r.campaign_id, r.finalization_id)
            WHERE (r.workspace_id, r.project_id, r.campaign_id, r.finalization_id) = (%s, %s, %s, %s)
                AND r.holdout_sha256 = %s AND f.status = 'sealed' AND c.status = 'finalizing'
                AND f.baseline_experiment_id = c.baseline_experiment_id
                AND f.candidate_experiment_id = c.best_experiment_id
                AND claim.token = %s AND claim.eligible_at > clock_timestamp()
            ON CONFLICT DO NOTHING
        """, (version, digest, len(content), *identity, exposure_digest, token))
        if staging is not None and cursor.rowcount == 1:
            staging.registered(cursor, RELEASE_BUCKET, key, version)
