"""Campaign execution and finalization (contracts C-1, C-5, C-6).

Runs the frozen campaign: baseline and candidates are scored on the
validation split, the winner is confirmed once on the sealed holdout,
and the outcome is decided from those official numbers. Every score
goes through the evaluator-owned writer (``evaluation/records.py``)
with a registered UUID attempt — campaigns keep no private scoring
path. The holdout is consumed through the shared registry
(``evaluation/registry.py``), keyed by workspace + corpus digest, so
no two service instances can consume it twice.

The ranker is the only execution seam: it sees documents, query text
and a CandidateConfig — never labels (labels stay on the evaluator
side, per the repository rule that raw benchmark labels stay out of
execution). Budget is reserved before each attempt and settled after —
settled from the model usage the attempt recorded, priced through the
rate card (``budget.settle_from_usage``, the only settlement path,
C-5); no caller supplies an actual amount. A denial finalizes the
campaign as ``inconclusive``; an unexpected charge on a verified-zero
route suspends it as ``failed`` with the amount left recorded.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence, Set
from contextlib import nullcontext
from functools import partial
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from ..evaluation.metrics import Metrics, score_rankings
from ..evaluation.records import EVALUATOR_ROLE, AttemptRecord
from ..experiments.config import CandidateConfig
from ..intelligence.gateway_errors import OperationUncertainError, ProviderDispatchError, ProviderRateLimit
from ..kernel import fingerprint
from .budget import BudgetDenied, UnexpectedCharge, settle_from_usage
from .reporting import CampaignReport, Outcome, ReproducibilityManifest, make_report

if TYPE_CHECKING:  # annotations only: execution duck-types both objects
    from ..intelligence.pricing import RateCard
    from ..intelligence.usage import UsageLedger

EVALUATOR_BUILD = "recursion-campaigns/1"

# (documents, queries, config) -> {query_id: [document_id, ...]}
Ranker = Callable[
    [Mapping[str, str], Mapping[str, str], CandidateConfig],
    Mapping[str, Sequence[str]],
]


class _Aborted(Exception):
    """Execution stopped at an attempt boundary (pause/cancel/approval)."""


def _recorded_metrics(service, campaign, stage: str,
                      experiment_id: UUID) -> Metrics | None:
    """The metrics of an attempt already scored by an earlier drive of
    this campaign, or None when the attempt has not run yet.

    Attempt-level resume: a resumed drive (pause -> resume, crash
    recovery) skips every recorded (stage, experiment) attempt — no
    new reservation, no re-ranking, no re-settlement — and reuses the
    recorded metrics for winner selection, so each attempt executes
    exactly once across drives and a resumed campaign produces the
    same report as an uninterrupted one."""
    for evaluation in service.evaluation_writer.evaluations_for(
            campaign.workspace_id, campaign.project_id, campaign.id, experiment_id):
        if evaluation.stage != stage:
            continue
        values = {record.name: record for record in evaluation.metrics}
        recall = values["recall_at_10"]
        return Metrics(recall_at_10=recall.value,
                       mrr_at_10=values["mrr_at_10"].value,
                       question_count=recall.sample_count)
    return None


def holdout_digest(campaign) -> str | None:
    """The registry identity of this campaign's sealed holdout questions."""
    return campaign.holdout_exposure_digest


def execute(service, campaign, ranker: Ranker, *, estimate_micros: int,
            usage_ledger: UsageLedger | None = None,
            rate_card: RateCard | None = None) -> CampaignReport | None:
    """Execute one claimed (running) campaign.

    Returns the issued report, or None when execution was interrupted
    (paused / cancelled / awaiting approval / failed), in which case
    the campaign's state already says what happened.

    Settlement: each attempt settles from the usage records appended
    to usage_ledger while it ran, priced through rate_card. With no
    ledger the attempt recorded no model usage and settles at 0; usage
    recorded without a rate card to price it is an error, never a
    silent 0.

    Resume: attempts already recorded by an earlier drive of this
    campaign are skipped, not re-executed (see _recorded_metrics), so
    execution is exactly-once per attempt across pause/resume and
    crash recovery.
    """

    def score(stage: str, config: CandidateConfig, experiment_id: UUID,
              queries: Mapping[str, str], labels: Mapping[str, Set[str]],
              split_id: UUID) -> Metrics:
        with service._control_lock:
            _boundary(service, campaign)
            recorded = _recorded_metrics(service, campaign, stage, experiment_id)
            if recorded is not None:
                return recorded
            reservation = campaign.budget.reserve(
                campaign.id, f"{campaign.id}:{stage}:{experiment_id}:{uuid4()}", estimate_micros)
        attempt_id = uuid4()

        def record_attempt(status: str) -> None:
            service.evaluation_writer.register_attempt(AttemptRecord(
                workspace_id=campaign.workspace_id, project_id=campaign.project_id,
                campaign_id=campaign.id, experiment_id=experiment_id, id=attempt_id,
                purpose=stage, status=status))

        capture = usage_ledger.capture() if usage_ledger is not None else nullcontext([])
        records = []
        try:
            with capture as records:
                try:
                    rankings = ranker(campaign.run_documents, queries, config)
                finally:
                    if records and rate_card is not None:
                        settle_from_usage(campaign.budget, reservation.id, rate_card, records)
            if reservation.status == "reserved":
                if records:
                    raise RuntimeError("Model usage was recorded without a rate card to settle it.")
                campaign.budget.settle(reservation.id, 0)
            metrics = score_rankings(labels, rankings, document_ids=set(campaign.run_documents))
        except BaseException as error:
            if reservation.status == "reserved":
                uncertain = isinstance(error, (ProviderDispatchError, OperationUncertainError)) and not isinstance(
                    error, ProviderRateLimit)
                if records or uncertain:
                    campaign.budget.mark_uncertain(reservation.id)
                else:
                    campaign.budget.release(reservation.id)
            if isinstance(error, Exception):
                record_attempt("failed")
            raise
        record_attempt("succeeded")
        service.evaluation_writer.record_evaluation(
            role=EVALUATOR_ROLE, workspace_id=campaign.workspace_id,
            project_id=campaign.project_id, campaign_id=campaign.id,
            experiment_id=experiment_id, attempt_id=attempt_id, split_id=split_id,
            stage=stage, evaluation_key=f"{stage}:{attempt_id}",
            evaluator_build=EVALUATOR_BUILD,
            input_sha256=fingerprint(
                {"benchmark": campaign.frozen_fingerprint,
                 "config": config.model_dump(mode="json"), "rankings": dict(rankings)}),
            passed=True, metrics=metrics)
        service._emit(campaign, "attempt.completed", {
            "stage": stage, "attempt_id": str(attempt_id),
            "config_fingerprint": config.fingerprint(),
        })
        with service._control_lock:
            _boundary(service, campaign)
        return metrics

    complete = partial(_complete, service, campaign, retrieval_backend=getattr(ranker, "backend", None))
    baseline_validation: Metrics | None = None
    try:
        baseline_validation = score(
            "validation", campaign.baseline, campaign.baseline_experiment_id,
            campaign.run_validation_queries, campaign.validation_labels,
            campaign.validation_split_id)
        winner: tuple[CandidateConfig, UUID, Metrics] | None = None
        for config, experiment_id in zip(
                campaign.candidates, campaign.candidate_experiment_ids, strict=True):
            metrics = score(
                "validation", config, experiment_id,
                campaign.run_validation_queries, campaign.validation_labels,
                campaign.validation_split_id)
            if winner is None or metrics.recall_at_10 > winner[2].recall_at_10:
                winner = (config, experiment_id, metrics)
    except BudgetDenied:
        return complete("inconclusive",
                         baseline_validation=baseline_validation, winner=None,
                         winner_validation=None, baseline_holdout=None,
                         winner_holdout=None)
    except UnexpectedCharge as error:
        return _suspend_unexpected_charge(service, campaign, error)
    except _Aborted:
        return None

    if winner is None or winner[2].recall_at_10 <= baseline_validation.recall_at_10 + campaign.minimum_gain:
        return complete("no_verified_improvement",
                         baseline_validation=baseline_validation,
                         winner=winner[0] if winner else None,
                         winner_validation=winner[2] if winner else None,
                         baseline_holdout=None, winner_holdout=None)

    winner_config, winner_experiment_id, winner_validation = winner
    with service._control_lock:
        try:
            _boundary(service, campaign)
        except _Aborted:
            return None
        service._transition(campaign, "finalize")
    holdout = service.holdouts.open_once(campaign.workspace_id, campaign.project_id,
                                         campaign.confirmation_split_id)
    if holdout is None:
        # The sealed holdout for this workspace+corpus is already spent:
        # confirmation can never run, so the campaign fails truthfully
        # instead of re-scoring a holdout it no longer owns.
        campaign.budget.release_open()
        service._transition(campaign, "fail", {"reason": "holdout_already_consumed"})
        return None
    try:
        baseline_holdout = score(
            "confirmation", campaign.baseline, campaign.baseline_experiment_id,
            holdout.queries, holdout.labels,
            campaign.confirmation_split_id)
        winner_holdout = score(
            "confirmation", winner_config, winner_experiment_id,
            holdout.queries, holdout.labels,
            campaign.confirmation_split_id)
    except BudgetDenied:
        return complete("inconclusive",
                         baseline_validation=baseline_validation, winner=winner_config,
                         winner_validation=winner_validation,
                         baseline_holdout=None, winner_holdout=None)
    except UnexpectedCharge as error:
        return _suspend_unexpected_charge(service, campaign, error)
    except _Aborted:
        return None

    verified = winner_holdout.recall_at_10 > baseline_holdout.recall_at_10 + campaign.minimum_gain
    return complete(
        "verified_improvement" if verified else "no_verified_improvement",
        baseline_validation=baseline_validation, winner=winner_config,
        winner_validation=winner_validation,
        baseline_holdout=baseline_holdout, winner_holdout=winner_holdout)


def _suspend_unexpected_charge(service, campaign, error: UnexpectedCharge) -> None:
    """A provider charged a verified-zero route: the amount was settled
    into spend by the score() that raised; release what is still open
    and fail the campaign truthfully."""
    campaign.budget.release_open()
    service._transition(campaign, "fail", {
        "reason": "unexpected_charge_on_verified_zero_route",
        "route_id": error.route_id, "amount_micros": error.amount_micros})
    return None


def _boundary(service, campaign) -> None:
    """Honor a pause/cancel/approval requested while an attempt ran."""
    if not campaign.executing or campaign.status not in ("running", "finalizing"):
        raise _Aborted


def _complete(service, campaign, outcome: Outcome, *, baseline_validation,
              winner, winner_validation, baseline_holdout, winner_holdout, retrieval_backend):
    """Seal the campaign: finalizing -> completed, outcome set once,
    report issued and published in the same step."""
    with service._control_lock:
        try:
            _boundary(service, campaign)
        except _Aborted:
            return None
        if campaign.outcome is not None:
            raise RuntimeError("campaign outcome is already set")
        if campaign.status == "running":
            service._transition(campaign, "finalize")
    headline_baseline = (
        baseline_holdout.recall_at_10 if baseline_holdout is not None
        else baseline_validation.recall_at_10 if baseline_validation is not None
        else None)
    report = make_report(
        campaign_id=campaign.id, outcome=outcome,
        baseline_recall_at_10=headline_baseline,
        baseline_validation_recall_at_10=(
            baseline_validation.recall_at_10 if baseline_validation is not None else None),
        winner_config=winner.model_dump(mode="json") if winner is not None else None,
        winner_validation_recall_at_10=(
            winner_validation.recall_at_10 if winner_validation is not None else None),
        winner_holdout_recall_at_10=(
            winner_holdout.recall_at_10 if winner_holdout is not None else None),
        baseline_holdout_recall_at_10=(
            baseline_holdout.recall_at_10 if baseline_holdout is not None else None),
        minimum_gain=campaign.minimum_gain,
        spent_micros=campaign.budget.spent_micros,
        retrieval_backend=retrieval_backend,
        reproducibility=ReproducibilityManifest(
            frozen_fingerprint=campaign.frozen_fingerprint,
            protocol_id=campaign.protocol_id,
            dataset_version_id=campaign.dataset_version_id,
            source_versions=dict(campaign.source_versions),
            baseline_config=campaign.baseline,
            evaluator_build=EVALUATOR_BUILD,
            rate_card_version=campaign.rate_card_version),
        revision=campaign.revision + 1)
    if service.publish_report is not None:
        service.publish_report(campaign.workspace_id, campaign.project_id, report)
    with service._control_lock:
        try:
            _boundary(service, campaign)
        except _Aborted:
            return None
        campaign.outcome = outcome
        campaign.report = report
        service._transition(campaign, "complete", {"outcome": outcome})
        service._emit(campaign, "report.published",
                      {"report_fingerprint": report.fingerprint, "outcome": outcome},
                      bump=False)
    return report
