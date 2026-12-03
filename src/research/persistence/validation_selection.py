"""Select the sealed pair using complete durable validation scores."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from uuid import UUID, uuid5

from ..knowledge.durable_findings import enqueue_finding
from .campaigns import PostgresCampaignCommands


@dataclass(frozen=True)
class ValidationDecision:
    baseline: UUID
    candidate: UUID | None
    baseline_recall: float | None
    candidate_recall: float | None
    improved: bool
    inconclusive: bool = False


def choose_candidate(rows, minimum_gain) -> ValidationDecision | None:
    """Rank eligible candidates by recall, reciprocal rank, then experiment ID."""
    baselines = [row for row in rows if row[1] == "baseline"]
    if len(baselines) != 1:
        return None
    baseline = baselines[0]
    terminal_failure = any(len(row) > 5 and row[5] == "failed" for row in rows)
    if any(row[2] is None and row[3] is None and (len(row) <= 5 or row[5] != "failed") for row in rows):
        return None
    def valid_ratio(value):
        return value is not None and isfinite(value) and 0 <= value <= 1

    malformed = any(not valid_ratio(row[2]) or (
        len(row) > 4 and row[4] is not None and not valid_ratio(row[4])
    ) for row in rows)
    if terminal_failure or not baseline[3] or malformed:
        return ValidationDecision(baseline[0], None, float(baseline[2]) if valid_ratio(baseline[2]) else None,
                                  None, False, inconclusive=True)
    candidates = [row for row in rows if row[1] == "candidate" and row[3]]
    if not candidates:
        return ValidationDecision(baseline[0], None, float(baseline[2]), None, False)
    candidate = min(candidates, key=lambda row: (
        -row[2], -(row[4] if len(row) > 4 and row[4] is not None else 0), str(row[0])))
    improved = Decimal(str(candidate[2])) > Decimal(str(baseline[2])) + Decimal(str(minimum_gain))
    return ValidationDecision(baseline[0], candidate[0], float(baseline[2]), float(candidate[2]), improved)


def validation_scores(cursor, scope_ids, campaign_id):
    cursor.execute("""
        SELECT experiment.id, experiment.kind, metric.value, evaluation.passed, secondary.value, scoring.status
        FROM (
            SELECT * FROM ar.jobs WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                AND job_type = 'campaign_run' AND status = 'succeeded'
            ORDER BY updated_at DESC, id DESC LIMIT 1
        ) job
        CROSS JOIN LATERAL jsonb_array_elements_text(
            jsonb_build_array(job.payload->>'baseline_experiment_id') ||
            job.payload->'candidate_experiment_ids'
        ) AS item(id)
        JOIN ar.experiments experiment
          ON (experiment.workspace_id, experiment.project_id, experiment.campaign_id, experiment.id) =
             (job.workspace_id, job.project_id, job.campaign_id, item.id::uuid)
        LEFT JOIN LATERAL (
            SELECT attempt.id FROM ar.experiment_attempts attempt
            WHERE (attempt.workspace_id, attempt.project_id, attempt.campaign_id, attempt.experiment_id) =
                (experiment.workspace_id, experiment.project_id, experiment.campaign_id, experiment.id)
                AND attempt.purpose = 'validation' AND attempt.status = 'succeeded'
            ORDER BY attempt.attempt_no DESC, attempt.finished_at DESC NULLS LAST, attempt.id DESC LIMIT 1
        ) canonical ON true
        LEFT JOIN ar.evaluations evaluation
          ON (evaluation.workspace_id, evaluation.project_id, evaluation.campaign_id, evaluation.experiment_id) =
             (experiment.workspace_id, experiment.project_id, experiment.campaign_id, experiment.id)
             AND evaluation.stage = 'validation' AND evaluation.attempt_id = canonical.id
        LEFT JOIN ar.metrics metric
          ON (metric.workspace_id, metric.project_id, metric.campaign_id, metric.evaluation_id) =
             (evaluation.workspace_id, evaluation.project_id, evaluation.campaign_id, evaluation.id)
             AND metric.metric_name = 'recall_at_10'
        LEFT JOIN ar.metrics secondary
          ON (secondary.workspace_id, secondary.project_id, secondary.campaign_id, secondary.evaluation_id) =
             (evaluation.workspace_id, evaluation.project_id, evaluation.campaign_id, evaluation.id)
             AND secondary.metric_name = 'mrr_at_10'
        LEFT JOIN ar.validation_claims scoring
            ON (scoring.workspace_id, scoring.project_id, scoring.campaign_id, scoring.attempt_id) =
               (experiment.workspace_id, experiment.project_id, experiment.campaign_id, canonical.id)
    """, (*scope_ids, campaign_id))
    rows = cursor.fetchall()
    if len({row[0] for row in rows}) != len(rows):
        rows = list({row[0]: (*row[:2], None, None, None, "failed") for row in rows}.values())
    return rows


def seal_ready_candidates(connect, scope) -> int:
    """Seal improved candidates once, after every pinned validation result arrives."""
    commands = PostgresCampaignCommands(connect, scope)
    ids = scope.workspace_id, scope.project_id
    with commands.jobs._transaction() as cursor:
        cursor.execute("""
            SELECT c.id, c.baseline_experiment_id, p.minimum_gain, s.id
            FROM ar.campaigns c
            JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                                              (c.workspace_id, c.project_id, c.protocol_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id) =
                                           (p.workspace_id, p.project_id, p.dataset_version_id)
            WHERE (c.workspace_id, c.project_id) = (%s, %s) AND c.status = 'running'
              AND ar.supports_retrieval_constraints(p.constraints) AND s.split = 'holdout'
              AND EXISTS (SELECT FROM ar.jobs j
                          WHERE (j.workspace_id, j.project_id, j.campaign_id) =
                                (c.workspace_id, c.project_id, c.id)
                            AND j.job_type = 'campaign_run' AND j.status = 'succeeded')
            ORDER BY c.updated_at, c.id
            FOR UPDATE OF c SKIP LOCKED
        """, ids)
        campaigns = cursor.fetchall()
        sealed = 0
        for campaign, baseline, gain, split in campaigns:
            decision = choose_candidate(validation_scores(cursor, ids, campaign), gain)
            if decision is not None and not decision.inconclusive and decision.baseline == baseline:
                _record_validation_findings(cursor, (*ids, campaign), decision.baseline_recall, gain)
            if decision is None or decision.baseline != baseline or not decision.improved:
                continue
            cursor.execute("""
                INSERT INTO ar.finalizations (workspace_id, project_id, campaign_id,
                    baseline_experiment_id, candidate_experiment_id, holdout_split_id, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'sealed')
            """, (*ids, campaign, baseline, decision.candidate, split))
            cursor.execute("""
                UPDATE ar.campaigns SET best_experiment_id = %s
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (decision.candidate, *ids, campaign))
            commands._transition(cursor, campaign, "finalize", "finalizing")
            sealed += 1
        return sealed


def _record_validation_findings(cursor, identity, baseline_recall, gain):
    cursor.execute("""
        SELECT e.id, m.value, e.passed FROM ar.evaluations e
        JOIN ar.experiments x ON (x.workspace_id, x.project_id, x.campaign_id, x.id) =
            (e.workspace_id, e.project_id, e.campaign_id, e.experiment_id)
        JOIN ar.metrics m ON (m.workspace_id, m.project_id, m.campaign_id, m.evaluation_id) =
            (e.workspace_id, e.project_id, e.campaign_id, e.id)
        WHERE (e.workspace_id, e.project_id, e.campaign_id) = (%s, %s, %s)
            AND e.stage = 'validation' AND m.metric_name = 'recall_at_10' AND x.kind = 'candidate'
            AND NOT EXISTS (SELECT FROM ar.research_findings f
                WHERE (f.workspace_id, f.project_id, f.campaign_id, f.evaluation_id) =
                    (e.workspace_id, e.project_id, e.campaign_id, e.id))
    """, identity)
    for evaluation, recall, passed in cursor.fetchall():
        gain_met = Decimal(str(recall)) > Decimal(str(baseline_recall)) + Decimal(str(gain))
        if not passed:
            kind, title = "negative_result", "Candidate failed validation eligibility"
        elif gain_met:
            kind, title = "observation", "Candidate passed the validation threshold"
        else:
            kind, title = "negative_result", "Candidate fell short on validation"
        text = f"Candidate Recall@10 {recall:.4f}, baseline {baseline_recall:.4f}, minimum gain {gain:.4f}."
        finding = uuid5(evaluation, "validation-finding")
        cursor.execute("""
            INSERT INTO ar.research_findings (workspace_id, project_id, campaign_id, id, evaluation_id,
                kind, title, body, revision, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 1, 'active') ON CONFLICT DO NOTHING
        """, (*identity, finding, evaluation, kind, title, text))
        enqueue_finding(cursor, identity, finding)


def enqueue_reserved_pairs(connect, scope) -> int:
    """Queue a holdout ranking job only after the evaluator has reserved the split."""
    commands = PostgresCampaignCommands(connect, scope)
    ids = scope.workspace_id, scope.project_id
    with commands.jobs._transaction() as cursor:
        cursor.execute("""
            SELECT f.campaign_id, f.id, f.baseline_experiment_id, f.candidate_experiment_id
            FROM ar.finalizations f
            WHERE (f.workspace_id, f.project_id) = (%s, %s) AND f.status = 'sealed'
              AND EXISTS (SELECT FROM ar.released_holdout_queries(f.workspace_id, f.project_id, f.campaign_id))
              AND ar.holdout_download_ready(f.workspace_id, f.project_id, f.campaign_id, f.id)
              AND NOT EXISTS (SELECT FROM ar.jobs j
                  WHERE (j.workspace_id, j.project_id, j.campaign_id) =
                        (f.workspace_id, f.project_id, f.campaign_id)
                    AND j.job_type = 'holdout_rank')
        """, ids)
        pending = cursor.fetchall()
        for campaign, finalization, baseline, candidate in pending:
            commands.jobs._enqueue(cursor, f"holdout-rank:{finalization}", "holdout_rank", {
                "campaign_id": str(campaign),
                "finalization_id": str(finalization),
                "baseline_experiment_id": str(baseline),
                "candidate_experiment_ids": [str(candidate)],
            }, campaign_id=campaign)
    return len(pending)
