"""Score a sealed pair using evaluator-only holdout inputs."""

import hashlib
import json
from dataclasses import asdict
from decimal import Decimal
from uuid import UUID

from ..kernel import Scope, fingerprint
from ..kernel.runtime_build import runtime_build_sha256
from .metrics import score_rankings
from .private_validation import evaluator_cursor, fetch_encrypted_version, frozen_inputs, read_frozen_inputs
from .protocol_policy import RetrievalConstraints, read_rankings

EVIDENCE_BUCKET = "ar-final-evidence"
MAX_RANKINGS_BYTES = 8 * 1024 * 1024


def confirm_private_campaign(connection, s3, *, scope: Scope, campaign_id: UUID,
                             check_lease=None, keep_lease=None, staging=None) -> UUID:
    """Persist a sealed pair's private scores and return its finalization ID."""
    scoped_campaign = (scope.workspace_id, scope.project_id, campaign_id)
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            SELECT f.id, f.baseline_experiment_id, f.candidate_experiment_id, s.id,
                   d.corpus_version_id, s.split_sha256, s.query_count, p.minimum_gain, p.constraints
            FROM ar.finalizations f
            JOIN ar.campaigns c ON (c.workspace_id, c.project_id, c.id) =
                                  (f.workspace_id, f.project_id, f.campaign_id)
            JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                                             (c.workspace_id, c.project_id, c.protocol_id)
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
                                         (p.workspace_id, p.project_id, p.dataset_version_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.id) =
                                          (f.workspace_id, f.project_id, f.holdout_split_id)
            JOIN ar.corpus_versions corpus ON (corpus.workspace_id, corpus.project_id, corpus.id) =
                                              (d.workspace_id, d.project_id, d.corpus_version_id)
            WHERE (f.workspace_id, f.project_id, f.campaign_id) = (%s, %s, %s)
              AND c.status = 'finalizing' AND f.status IN ('sealed', 'running')
              AND f.baseline_experiment_id = c.baseline_experiment_id
              AND f.candidate_experiment_id = c.best_experiment_id
              AND s.dataset_version_id = d.id AND s.split = 'holdout'
              AND d.status = 'frozen' AND corpus.status = 'frozen'
              AND p.reporting_cutoff = 10 AND p.primary_metric = 'recall_at_10'
              AND p.direction = 'maximize' AND ar.supports_retrieval_constraints(p.constraints)
        """, scoped_campaign)
        selected = cursor.fetchone()
        if selected is None:
            raise ValueError("No supported sealed finalization exists for this campaign.")
        finalization_id, baseline, candidate, split_id, corpus_id, digest, count, minimum_gain, *policy = selected
        eligibility = RetrievalConstraints.model_validate(policy[0] if policy else {})
        ref, document_ids = frozen_inputs(cursor, scope, split_id, corpus_id, "holdout")
        cursor.execute("""
            SELECT t.experiment_id, t.id, a.object_key, a.object_version, a.sha256, a.size_bytes, t.provider
            FROM ar.experiment_attempts t
            JOIN ar.attempt_artifacts link ON (link.workspace_id, link.project_id, link.campaign_id, link.attempt_id) =
                                             (t.workspace_id, t.project_id, t.campaign_id, t.id)
            JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
                                   (link.workspace_id, link.project_id, link.artifact_id)
            WHERE (t.workspace_id, t.project_id, t.campaign_id) = (%s, %s, %s)
              AND t.experiment_id IN (%s, %s) AND t.purpose = 'confirmation' AND t.status = 'succeeded'
              AND link.kind = 'rankings' AND a.bucket = 'ar-artifacts' AND a.status = 'ready'
        """, (*scoped_campaign, baseline, candidate))
        artifacts = cursor.fetchall()
    if len(artifacts) != 2 or {row[0] for row in artifacts} != {baseline, candidate}:
        raise ValueError("A sealed experiment pair needs one ready confirmation ranking artifact per side.")
    by_experiment = {row[0]: row[1:] for row in artifacts}
    identity = (*scoped_campaign, finalization_id)
    input_digest = fingerprint([digest, str(minimum_gain), by_experiment[baseline][:5], by_experiment[candidate][:5],
                                *(policy if eligibility.model_dump(exclude_none=True) else ())],
                               default=str)
    if keep_lease is not None:
        keep_lease()
    benchmark = read_frozen_inputs(s3, ref, document_ids, digest, count)

    with evaluator_cursor(connection, scope) as cursor:
        if check_lease is not None:
            check_lease(cursor)
        cursor.execute("""
            INSERT INTO vault.holdout_consumptions
              (workspace_id, project_id, campaign_id, finalization_id, holdout_sha256, input_sha256)
            VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
        """, (*identity, benchmark.exposure_digest, input_digest))
        cursor.execute("""
            UPDATE vault.holdout_consumptions SET input_sha256 = %s
            WHERE (workspace_id, project_id, campaign_id, finalization_id) = (%s, %s, %s, %s)
                AND holdout_sha256 = %s AND input_sha256 IS NULL
        """, (input_digest, *identity, benchmark.exposure_digest))
        cursor.execute("""
            SELECT project_id, campaign_id, finalization_id, input_sha256
            FROM vault.holdout_consumptions WHERE workspace_id = %s AND holdout_sha256 = %s
        """, (scope.workspace_id, benchmark.exposure_digest))
        if cursor.fetchone() != (scope.project_id, campaign_id, finalization_id, input_digest):
            raise ValueError("The holdout was consumed by a different evaluation or its inputs changed.")
        if _scores_exist(cursor, identity):
            return finalization_id

    scores = {}
    results = {}
    for experiment in (baseline, candidate):
        if keep_lease is not None:
            keep_lease()
        _, key, version, expected_hash, size, *backend = by_experiment[experiment]
        if not 0 < size <= MAX_RANKINGS_BYTES:
            raise ValueError("Invalid confirmation ranking artifact size.")
        artifact = fetch_encrypted_version(s3, "ar-artifacts", key, version, size)
        if (artifact.version != version or len(artifact.data) != size
                or hashlib.sha256(artifact.data).hexdigest() != expected_hash):
            raise ValueError("Confirmation ranking artifact integrity check failed.")
        rankings, measurements = read_rankings(json.loads(artifact.data), eligibility,
                                               backend=backend[0] if backend else None)
        scores[experiment] = score_rankings(benchmark.labels, rankings, document_ids=document_ids)
        results[experiment] = eligibility.evaluate(scores[experiment].question_count, **measurements)

    eligible = {experiment: all(result["passed"] for result in details.values())
                for experiment, details in results.items()}
    improved = (all(eligible.values()) and Decimal(str(scores[candidate].recall_at_10)) >
                Decimal(str(scores[baseline].recall_at_10)) + Decimal(str(minimum_gain)))
    rows = []
    for side, experiment in (("baseline", baseline), ("candidate", candidate)):
        attempt = by_experiment[experiment][0]
        metrics = {**asdict(scores[experiment]), "runtime_build_sha256": runtime_build_sha256()}
        constraints = results[experiment]
        evidence = json.dumps({"inputs_sha256": input_digest, "attempt_id": str(attempt),
                               "metrics": metrics, **({"constraints": constraints} if constraints else {})},
                              sort_keys=True).encode()
        evidence_digest = hashlib.sha256(evidence).hexdigest()
        key = f"w/{scope.workspace_id}/p/{scope.project_id}/final/{finalization_id}/{side}/{evidence_digest}"
        if keep_lease is not None:
            keep_lease()
        if staging is not None:
            staging.begin(EVIDENCE_BUCKET, key)
        object_version = _store_evidence(s3, key, evidence)
        if staging is not None:
            staging.written(EVIDENCE_BUCKET, key, object_version)
        rows.append((*identity, experiment, attempt, side, json.dumps(metrics),
                     eligible[experiment] if side == "baseline" else improved,
                     evidence_digest, key, object_version, json.dumps(constraints)))
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(finalization_id),))
        if check_lease is not None:
            check_lease(cursor)
        if not _scores_exist(cursor, identity):
            cursor.executemany("""
                INSERT INTO vault.final_scores
                  (workspace_id, project_id, campaign_id, finalization_id, experiment_id, attempt_id,
                   side, metrics, passed, evidence_sha256, private_object_key, private_object_version, constraints)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s::jsonb)
            """, rows)
            if staging is not None:
                for row in rows:
                    staging.registered(cursor, EVIDENCE_BUCKET, row[10], row[11])
    return finalization_id


def _store_evidence(s3, key, content):
    return store_versioned_json(s3, EVIDENCE_BUCKET, key, content)


def store_versioned_json(s3, bucket, key, content):
    from botocore.exceptions import ClientError

    try:
        response = s3.put_object(Bucket=bucket, Key=key, Body=content,
                                 IfNoneMatch="*", ServerSideEncryption="AES256",
                                 ContentType="application/json")
    except ClientError as error:
        if error.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
            raise
        response = s3.head_object(Bucket=bucket, Key=key)
    version = response.get("VersionId")
    if not version or version == "null":
        raise ValueError("Private score evidence must have an exact object version.")
    stored = fetch_encrypted_version(s3, bucket, key, version, len(content))
    if stored.version != version or stored.data != content:
        raise ValueError("Private score evidence integrity check failed.")
    return version


def _scores_exist(cursor, identity) -> bool:
    cursor.execute("""
        SELECT count(*) FROM vault.final_scores
        WHERE (workspace_id, project_id, campaign_id, finalization_id) = (%s, %s, %s, %s)
    """, identity)
    count = cursor.fetchone()[0]
    if count not in (0, 2):
        raise RuntimeError("Private confirmation has an incomplete score pair.")
    return count == 2
