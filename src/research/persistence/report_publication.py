"""Publish approved aggregate confirmation results using the control role."""

import json
from decimal import Decimal
from hashlib import sha256
from uuid import UUID

from ..campaigns.reporting import (
    CampaignReport, FrozenProvenance, ProviderUsageProvenance, RankingProvenance, ReproducibilityManifest,
    ValidationAggregate, make_report,
)
from ..evaluation.private_confirmation import store_versioned_json
from ..experiments.config import CandidateConfig
from ..kernel import fingerprint
from ..kernel.runtime_build import runtime_build_sha256
from .jobs import PostgresJobs
from .validation_selection import choose_candidate, validation_scores

REPORT_BUCKET = "ar-reports"


def ready_report_campaigns(connect, scope) -> list[UUID]:
    """Return finalizing campaigns whose aggregate score pair is available."""
    db = PostgresJobs(connect, scope)
    with db._transaction() as cursor:
        cursor.execute("""
            SELECT campaign.id FROM ar.campaigns campaign
            WHERE (campaign.workspace_id, campaign.project_id) = (%s, %s)
                AND campaign.status IN ('running', 'finalizing')
                AND EXISTS (SELECT FROM ar.jobs j
                    WHERE (j.workspace_id, j.project_id, j.campaign_id) =
                        (campaign.workspace_id, campaign.project_id, campaign.id)
                        AND j.job_type = 'campaign_run' AND j.status = 'succeeded')
            ORDER BY campaign.updated_at, campaign.id
        """, (scope.workspace_id, scope.project_id))
        pending = cursor.fetchall()
        return [row[0] for row in pending
                if _projection(cursor, (scope.workspace_id, scope.project_id, row[0])) is not None]


def _projection(cursor, identity):
    cursor.execute("SELECT * FROM ar.confirmation_report_evidence(%s, %s, %s)", identity)
    confirmed = cursor.fetchone()
    if confirmed is not None:
        return confirmed, "confirmation", "finalizing"
    cursor.execute("""
        SELECT c.status, c.row_version, c.protocol_id, p.dataset_version_id, p.minimum_gain, c.spent_micros,
               f.id, f.status, EXISTS (
                   SELECT FROM ar.jobs j
                   WHERE (j.workspace_id, j.project_id, j.campaign_id) = (c.workspace_id, c.project_id, c.id)
                     AND j.job_type IN ('holdout_rank', 'private_confirmation') AND j.status = 'failed')
        FROM ar.campaigns c JOIN ar.evaluation_protocols p
            ON (p.workspace_id, p.project_id, p.id) = (c.workspace_id, c.project_id, c.protocol_id)
        LEFT JOIN ar.finalizations f ON (f.workspace_id, f.project_id, f.campaign_id) =
                                        (c.workspace_id, c.project_id, c.id)
        WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
          AND c.status IN ('running', 'finalizing') AND ar.supports_retrieval_constraints(p.constraints)
    """, identity)
    row = cursor.fetchone()
    if row is None:
        return None
    status, revision, protocol, dataset, gain, spent, finalization, finalization_status, failed = row
    if status == "finalizing" and finalization_status != "inconclusive" and not failed:
        return None
    decision = choose_candidate(validation_scores(cursor, identity[:2], identity[2]), gain)
    if decision is None or (status == "running" and decision.improved):
        return None
    cursor.execute("""
        SELECT base.configuration, candidate.configuration
        FROM ar.experiments base LEFT JOIN ar.experiments candidate
          ON (candidate.workspace_id, candidate.project_id, candidate.campaign_id) =
             (base.workspace_id, base.project_id, base.campaign_id)
          AND candidate.id = %s
        WHERE (base.workspace_id, base.project_id, base.campaign_id, base.id) = (%s, %s, %s, %s)
    """, (decision.candidate, *identity, decision.baseline))
    configs = cursor.fetchone()
    return (
        (finalization, revision, protocol, dataset, float(gain), spent,
         decision.baseline_recall, decision.candidate_recall, *configs),
        "inconclusive" if status == "finalizing" or decision.inconclusive else "validation", status,
    )


def publish_confirmed_report(connect, s3, *, scope, campaign_id: UUID, staging=None):
    """Stage two versioned objects, then publish both references atomically."""
    db = PostgresJobs(connect, scope)
    identity = (scope.workspace_id, scope.project_id, campaign_id)
    with db._transaction() as cursor:
        previous = _published(cursor, identity)
        if previous is not None:
            return previous
        projection = _projection(cursor, identity)
        if projection is None:
            raise ValueError("The campaign has no publishable confirmation pair.")
        values, stage, expected_status = projection
        (finalization, revision, protocol, dataset, gain, spend,
         base_recall, candidate_recall, baseline, candidate, *confirmation_evidence) = values
        cursor.execute("""
            SELECT doc.source_id, doc.source_version_id, artifact.sha256
            FROM ar.corpus_documents doc JOIN ar.dataset_versions dataset
                ON (doc.workspace_id, doc.project_id, doc.corpus_version_id) =
                   (dataset.workspace_id, dataset.project_id, dataset.corpus_version_id)
            LEFT JOIN ar.source_versions version ON (version.workspace_id, version.project_id, version.id) =
                (doc.workspace_id, doc.project_id, doc.source_version_id)
            LEFT JOIN ar.artifacts artifact ON (artifact.workspace_id, artifact.project_id, artifact.id) =
                (version.workspace_id, version.project_id, version.parsed_artifact_id)
            WHERE (dataset.workspace_id, dataset.project_id, dataset.id) = (%s, %s, %s)
        """, (*identity[:2], dataset))
        sources = cursor.fetchall()
        source_versions = {str(source): version for source, version, _ in sources}
        source_digests = {str(source): digest for source, _, digest in sources if digest is not None}
        cursor.execute("""
            SELECT DISTINCT provider FROM ar.experiment_attempts
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
              AND purpose = %s AND status = 'succeeded' ORDER BY provider LIMIT 2
        """, (*identity, "confirmation" if stage == "confirmation" else "validation"))
        providers = cursor.fetchall()
        retrieval_backend = providers[0][0] if len(providers) == 1 else None
        cursor.execute("""
            SELECT corpus.id, corpus.manifest_sha256, d.manifest_sha256, p.protocol_sha256,
                p.operator_version, p.evaluator_version,
                jsonb_object_agg(split.split, split.split_sha256 ORDER BY split.split)
            FROM ar.evaluation_protocols p
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
                (p.workspace_id, p.project_id, p.dataset_version_id)
            JOIN ar.corpus_versions corpus ON (corpus.workspace_id, corpus.project_id, corpus.id) =
                (d.workspace_id, d.project_id, d.corpus_version_id)
            JOIN ar.benchmark_splits split ON (split.workspace_id, split.project_id, split.dataset_version_id) =
                (d.workspace_id, d.project_id, d.id)
            WHERE (p.workspace_id, p.project_id, p.id, d.id) = (%s, %s, %s, %s)
            GROUP BY corpus.id, corpus.manifest_sha256, d.manifest_sha256, p.protocol_sha256,
                p.operator_version, p.evaluator_version
        """, (*identity[:2], protocol, dataset))
        frozen = cursor.fetchone()
        if frozen is None:
            raise ValueError("The report is missing frozen protocol provenance.")
        cursor.execute("""
            SELECT t.experiment_id, t.id, t.purpose, t.provider, t.environment->>'opensearch_version',
                t.environment->>'runtime_build_sha256',
                ARRAY(SELECT a.sha256::text FROM ar.attempt_artifacts link JOIN ar.artifacts a
                      ON (a.workspace_id, a.project_id, a.id) = (link.workspace_id, link.project_id, link.artifact_id)
                      WHERE (link.workspace_id, link.project_id, link.campaign_id, link.attempt_id) =
                            (t.workspace_id, t.project_id, t.campaign_id, t.id)
                          AND link.kind = 'rankings' AND a.status = 'ready' ORDER BY a.sha256)
            FROM ar.experiment_attempts t
            WHERE (t.workspace_id, t.project_id, t.campaign_id) = (%s, %s, %s)
              AND t.purpose IN ('validation', 'confirmation') AND t.status = 'succeeded'
            ORDER BY t.purpose, t.experiment_id, t.attempt_no, t.id
        """, identity)
        attempts = [RankingProvenance(experiment_id=experiment, attempt_id=attempt, stage=purpose,
                                      backend=provider, engine_version=engine, runtime_build_sha256=build,
                                      ranking_artifact_sha256=hashes)
                    for experiment, attempt, purpose, provider, engine, build, hashes in cursor.fetchall()]
        cursor.execute("""
            SELECT DISTINCT evaluator_build FROM ar.evaluations
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND stage = 'validation'
            ORDER BY evaluator_build
        """, identity)
        validation_builds = [row[0] for row in cursor.fetchall()]
        confirmation_builds = []
        if stage == "confirmation":
            cursor.execute("SELECT * FROM ar.confirmation_runtime_builds(%s, %s, %s)", identity)
            confirmation_builds = [row[0] for row in cursor.fetchall()]
        cursor.execute("""
            SELECT route_id, rate_card_id, pricing_version, count(*),
                coalesce(sum((usage->>'total_tokens')::bigint), 0),
                count(*) FILTER (WHERE status IN ('dispatching', 'uncertain')),
                coalesce(sum((usage->>'cost_micros')::bigint), 0)
            FROM ar.provider_quota_operations
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
            GROUP BY route_id, rate_card_id, pricing_version ORDER BY route_id, rate_card_id, pricing_version
        """, identity)
        provider_usage = [
            ProviderUsageProvenance(route_id=route, rate_card_id=rate, pricing_version=pricing, attempts=count,
                                    known_tokens=tokens, unresolved_attempts=unresolved, recorded_cost_micros=cost)
            for route, rate, pricing, count, tokens, unresolved, cost in cursor.fetchall()
        ]
        cursor.execute("""
            SELECT DISTINCT ON (t.experiment_id) t.experiment_id, t.id, config.kind,
                m.value, m.sample_count, e.passed
            FROM ar.experiment_attempts t
            JOIN ar.experiments config ON (config.workspace_id, config.project_id, config.campaign_id, config.id) =
                (t.workspace_id, t.project_id, t.campaign_id, t.experiment_id)
            JOIN ar.evaluations e ON (e.workspace_id, e.project_id, e.campaign_id, e.attempt_id) =
                (t.workspace_id, t.project_id, t.campaign_id, t.id)
            JOIN ar.metrics m ON (m.workspace_id, m.project_id, m.campaign_id, m.evaluation_id) =
                (e.workspace_id, e.project_id, e.campaign_id, e.id)
            WHERE (t.workspace_id, t.project_id, t.campaign_id) = (%s, %s, %s)
                AND t.status = 'succeeded' AND e.stage = 'validation' AND m.metric_name = 'recall_at_10'
            ORDER BY t.experiment_id, t.attempt_no DESC, t.finished_at DESC NULLS LAST, t.id DESC
        """, identity)
        validation = [ValidationAggregate(experiment_id=experiment, attempt_id=attempt, kind=kind,
                                           recall_at_10=recall, sample_count=count, eligible=eligible)
                      for experiment, attempt, kind, recall, count, eligible in cursor.fetchall()]
        constraint_failures = {}
        if stage == "confirmation":
            cursor.execute("SELECT * FROM ar.confirmation_constraint_failures(%s, %s, %s)", identity)
            for side, constraint in cursor.fetchall():
                constraint_failures.setdefault(side, []).append(constraint)
    if (not source_versions or (base_recall is None and stage != "inconclusive")
            or (base_recall is not None and not 0 <= base_recall <= 1)
            or candidate_recall is None and (stage == "confirmation" or candidate is not None)
            or candidate_recall is not None and (candidate is None or not 0 <= candidate_recall <= 1)):
        raise ValueError("The confirmation summary has invalid scores or corpus references.")
    baseline_config = CandidateConfig.model_validate(baseline)
    candidate_config = CandidateConfig.model_validate(candidate) if candidate is not None else None
    corpus_id, corpus_digest, dataset_digest, protocol_digest, operator, evaluator, splits = frozen
    config_digests = {"baseline": baseline_config.fingerprint()}
    if candidate_config is not None:
        config_digests["candidate"] = candidate_config.fingerprint()
    provenance = FrozenProvenance(
        corpus_version_id=corpus_id, corpus_sha256=corpus_digest, dataset_sha256=dataset_digest,
        protocol_sha256=protocol_digest, operator_version=operator, evaluator_version=evaluator,
        split_digests=splits, source_digests=source_digests, configuration_digests=config_digests,
        ranking_attempts=attempts, validation_evaluator_builds=validation_builds,
        confirmation_runtime_builds=confirmation_builds, report_runtime_build_sha256=runtime_build_sha256(),
        provider_usage=provider_usage,
        validation_aggregates=validation, confirmation_failed_constraints=constraint_failures,
    )
    confirmed = stage == "confirmation"
    baseline_eligible, candidate_eligible, baseline_count, candidate_count = (
        confirmation_evidence if confirmed else (None, None, None, None))
    ineligible = confirmed and (baseline_eligible is not True or candidate_eligible is not True)
    improved = (confirmed and not ineligible and
                Decimal(str(candidate_recall)) > Decimal(str(base_recall)) + Decimal(str(gain)))
    outcome = ("verified_improvement" if improved else
               "inconclusive" if ineligible or stage == "inconclusive" else "no_verified_improvement")
    if improved:
        reason = "confirmed_gain"
    elif ineligible:
        reason = "confirmation_constraints_failed"
    elif confirmed:
        reason = "confirmation_gain_below_threshold"
    elif stage == "validation":
        reason = "validation_did_not_select_candidate"
    else:
        reason = "evaluation_inconclusive"
    manifest = ReproducibilityManifest(
        frozen_fingerprint=fingerprint([protocol, dataset, source_versions, baseline, candidate], default=str),
        protocol_id=protocol, dataset_version_id=dataset, source_versions=source_versions,
        baseline_config=baseline_config, evaluator_build="private-confirmation-v1" if confirmed else "private-validation-v1",
        provenance=provenance)
    report = make_report(
        campaign_id=campaign_id, outcome=outcome,
        minimum_gain=gain, spent_micros=spend, baseline_recall_at_10=base_recall,
        baseline_holdout_recall_at_10=base_recall if confirmed else None,
        winner_holdout_recall_at_10=candidate_recall if confirmed else None,
        baseline_validation_recall_at_10=base_recall if not confirmed else None,
        winner_validation_recall_at_10=candidate_recall if not confirmed else None,
        winner_config=candidate_config.model_dump(mode="json") if candidate_config else None,
        recommended_config=candidate_config if improved else baseline_config,
        evaluation_stage=stage, outcome_reason=reason,
        confirmation_eligible={"baseline": baseline_eligible, "candidate": candidate_eligible} if confirmed else None,
        confirmation_sample_counts={"baseline": baseline_count, "candidate": candidate_count}
        if confirmed and baseline_count is not None and candidate_count is not None else None,
        verification_status="independently_evaluated",
        revision=revision + 1, reproducibility=manifest, retrieval_backend=retrieval_backend)
    staged = []
    for kind, body in (("report", report.model_dump_json()), ("report_manifest", manifest.model_dump_json())):
        content = body.encode()
        digest = sha256(content).hexdigest()
        key = f"{scope.workspace_id}/{scope.project_id}/{campaign_id}/{kind}/{digest}.json"
        if staging is not None:
            staging.begin(REPORT_BUCKET, key)
        version = store_versioned_json(s3, REPORT_BUCKET, key, content)
        if staging is not None:
            staging.written(REPORT_BUCKET, key, version)
        staged.append((kind, key, version, digest, len(content)))
    with db._transaction() as cursor:
        cursor.execute("""
            SELECT status, row_version FROM ar.campaigns
            WHERE (workspace_id, project_id, id) = (%s, %s, %s) FOR UPDATE
        """, identity)
        current = cursor.fetchone()
        previous = _published(cursor, identity)
        if previous is not None:
            return previous
        if current != (expected_status, revision):
            raise ValueError("The campaign changed during report staging.")
        if _projection(cursor, identity) != projection:
            raise ValueError("The finalization changed during report staging.")
        ids = []
        for kind, key, version, digest, size in staged:
            cursor.execute("""
                INSERT INTO ar.artifacts (workspace_id, project_id, kind, bucket, object_key,
                  object_version, sha256, size_bytes, media_type, status)
                VALUES (%s, %s, %s, 'ar-reports', %s, %s, %s, %s, 'application/json', 'ready') RETURNING id
            """, (*identity[:2], kind, key, version, digest, size))
            ids.append(cursor.fetchone()[0])
            if staging is not None:
                staging.registered(cursor, REPORT_BUCKET, key, version)
        cursor.execute("""
            INSERT INTO ar.reports (workspace_id, project_id, campaign_id, report_artifact_id,
                manifest_artifact_id, finalization_id, revision, outcome, published_summary)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
        """, (*identity, *ids, finalization, report.revision, report.outcome, report.model_dump_json()))
        cursor.execute("""
            UPDATE ar.finalizations SET status = %s
            WHERE (workspace_id, project_id, campaign_id, id) = (%s, %s, %s, %s)
        """, ("inconclusive" if outcome == "inconclusive" else "completed", *identity, finalization))
        cursor.execute("""
            UPDATE ar.campaigns SET status = 'completed', outcome = %s, row_version = %s,
                event_sequence = event_sequence + 2, updated_at = clock_timestamp(), finished_at = clock_timestamp()
            WHERE (workspace_id, project_id, id) = (%s, %s, %s) RETURNING event_sequence
        """, (report.outcome, report.revision, *identity))
        sequence = cursor.fetchone()[0]
        cursor.executemany("""
            INSERT INTO ar.campaign_events (workspace_id, project_id, campaign_id, sequence,
                                          event_type, schema_version, payload)
            VALUES (%s, %s, %s, %s, %s, 1, %s::jsonb)
        """, [
            (*identity, sequence - 1, "campaign.completed", json.dumps({"status": "completed", "outcome": report.outcome})),
            (*identity, sequence, "report.published", json.dumps({"report_fingerprint": report.fingerprint, "outcome": report.outcome})),
        ])
    return report


def _published(cursor, identity):
    cursor.execute("""
        SELECT published_summary FROM ar.reports
        WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
          AND published_summary->>'verification_status' = 'independently_evaluated'
        ORDER BY revision DESC LIMIT 1
    """, identity)
    row = cursor.fetchone()
    if row is None:
        return None
    report = CampaignReport.model_validate_json(json.dumps(row[0]))
    if report.campaign_id != identity[-1] or not report.verify_fingerprint():
        raise ValueError("The published report failed its integrity check.")
    return report
