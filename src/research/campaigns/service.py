"""CampaignService: the only writer of campaign state (contract C-1).

One lifecycle (campaigns/state.py), one event log (campaigns/events.py,
C-4), one budget ledger per campaign (campaigns/budget.py, C-5), one
scoped job queue (campaigns/jobs.py). The API is a thin adapter over
this service; nothing else mutates a campaign.

Scoring and holdout consumption are NOT owned here: attempts are
scored through the evaluator-owned writer and the holdout is consumed
through the shared registry, both injected at construction (C-6) and
wired by campaigns/finalization.py.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from threading import RLock
from types import MappingProxyType
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictInt, StringConstraints

from ..evaluation.benchmark import BenchmarkInputs
from ..evaluation.datasets import DevelopmentDatasets
from ..evaluation.records import SPLIT_FOR_STAGE, InMemoryEvaluationWriter
from ..evaluation.registry import HoldoutRegistry, InMemoryHoldouts
from ..experiments.candidate import CandidateRanker, OpenSearchCandidateRanker
from ..experiments.config import CandidateConfig, validate_candidate
from ..kernel import Contract, fingerprint
from ..intelligence.gateway_errors import (
    PolicyDeniedError, QuotaExhausted, RouteIneligibleError, RouteUnknownError, UnknownQuotaLimit,
)
from . import finalization
from .budget import BudgetApproval, BudgetLedger
from .events import CampaignEvent, EventLog
from .jobs import Job, JobQueue
from .reporting import CampaignReport, Outcome
from .state import EVENT_TYPES, TERMINAL_STATES, InvalidTransition, next_state

# Study CR-19: the objective bound is 2,000 everywhere (the API already
# used 2,000; TARGET-ARCHITECTURE's "align down to 1000" note loses to
# the handbook ch.03 limit of 2,000 — flagged in the Slice 0 report).
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]

CAMPAIGN_RUN = "campaign.run"
APPROVAL_TTL = timedelta(hours=24)
DEFAULT_BUDGET_INCREASE_HARD_CAP_MICROS = 100_000_000
BUDGET_CHANGE_STATES = {"draft", "paused", "awaiting_approval"}


class UnknownCampaign(LookupError):
    """No campaign with that id in that workspace/project scope.

    One error for both "missing" and "wrong scope" so scoped callers
    (the API) cannot leak existence across workspaces.
    """


class RateCardMismatch(RuntimeError):
    """The rate card supplied to a run is not the card version pinned
    in the campaign's frozen policy (C-5 freeze-pin). Raised before
    any claim, transition or reservation: no money moves and the
    campaign is untouched."""

    def __init__(self, pinned_version: str, supplied_version: str) -> None:
        super().__init__(
            f"rate card version {supplied_version!r} does not match the "
            f"version {pinned_version!r} pinned at freeze")
        self.pinned_version = pinned_version
        self.supplied_version = supplied_version


class CampaignSpec(Contract):
    workspace_id: UUID
    project_id: UUID
    objective: Text
    hypothesis: Text
    candidate_limit: StrictInt = Field(gt=0)
    budget_limit_micros: StrictInt = Field(ge=0)
    # Predeclared before search (spec: minimum meaningful improvement).
    minimum_gain: float = Field(ge=0, le=1)
    baseline_config: dict = Field(default_factory=dict)


@dataclass
class Campaign:
    id: UUID
    workspace_id: UUID
    project_id: UUID
    objective: str
    hypothesis: str
    candidate_limit: int
    budget_limit_micros: int
    minimum_gain: float
    baseline_config: dict
    budget: BudgetLedger
    status: str = "draft"
    outcome: Outcome | None = None
    revision: int = 1
    frozen: bool = False
    frozen_fingerprint: str | None = None
    # C-5 freeze-pin: the rate card version frozen into the policy, or
    # None when the campaign was frozen without a card (legacy/tests) —
    # an unpinned campaign accepts any supplied card at run time.
    rate_card_version: str | None = None
    baseline: CandidateConfig | None = None
    candidates: list[CandidateConfig] = field(default_factory=list)
    # Holdout inputs live with the evaluator. The ranker receives only
    # frozen documents, query text and the candidate configuration.
    run_documents: Mapping | None = None
    run_validation_queries: Mapping | None = None
    validation_labels: Mapping | None = None
    holdout_exposure_digest: str | None = None
    baseline_experiment_id: UUID | None = None
    candidate_experiment_ids: list[UUID] = field(default_factory=list)
    validation_split_id: UUID | None = None
    confirmation_split_id: UUID | None = None
    report: CampaignReport | None = None
    wait_reason: str | None = None
    protocol_id: UUID | None = None
    dataset_version_id: UUID | None = None
    source_versions: Mapping[str, UUID] = field(default_factory=dict)
    run_count: int = 0
    executing: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    hypothesis_id: UUID = field(default_factory=uuid4)
    budget_approvals: dict[UUID, BudgetApproval] = field(default_factory=dict)


class CampaignService:
    def __init__(self, *, evaluation_writer: InMemoryEvaluationWriter | None = None,
                 holdout_registry: HoldoutRegistry | None = None,
                 candidate_ranker: CandidateRanker | OpenSearchCandidateRanker | None = None,
                 publish_report: Callable[[UUID, UUID, CampaignReport], None] | None = None,
                 budget_increase_hard_cap_micros: int = DEFAULT_BUDGET_INCREASE_HARD_CAP_MICROS) -> None:
        self.campaigns: dict[UUID, Campaign] = {}
        self.queue = JobQueue()
        self._events = EventLog()
        self._control_lock = RLock()
        self.evaluation_writer = evaluation_writer or InMemoryEvaluationWriter()
        self.holdout_registry = holdout_registry or HoldoutRegistry()
        self.holdouts = InMemoryHoldouts(self.holdout_registry)
        self.datasets = DevelopmentDatasets()
        self._candidate_ranker = candidate_ranker or CandidateRanker()
        self.publish_report = publish_report
        self._budget_increase_hard_cap_micros = budget_increase_hard_cap_micros

    def check_search_ready(self) -> None:
        if isinstance(self._candidate_ranker, OpenSearchCandidateRanker):
            self._candidate_ranker.check_ready()

    def rank_candidates(self, documents, queries, config):
        return self._candidate_ranker(documents, queries, config)

    # --- internals ------------------------------------------------------

    def _resolve(self, campaign_id: UUID, workspace_id: UUID, project_id: UUID) -> Campaign:
        campaign = self.campaigns.get(campaign_id)
        if (campaign is None or campaign.workspace_id != workspace_id
                or campaign.project_id != project_id):
            raise UnknownCampaign(campaign_id)
        return campaign

    def _emit(self, campaign: Campaign, event_type: str, payload: dict | None = None,
              *, bump: bool = True) -> CampaignEvent:
        with self._control_lock:
            if bump:
                campaign.revision += 1
            return self._events.append(
                workspace_id=campaign.workspace_id, project_id=campaign.project_id,
                campaign_id=campaign.id, event_type=event_type, payload=payload or {})

    def _transition(self, campaign: Campaign, action: str, payload: dict | None = None) -> Campaign:
        with self._control_lock:
            target = next_state(campaign.status, action)  # raises InvalidTransition
            campaign.status = target
            self._emit(campaign, EVENT_TYPES[action], {**(payload or {}), "status": target})
            return campaign

    def _enqueue_run(self, campaign: Campaign) -> None:
        campaign.run_count += 1
        self.queue.enqueue(
            campaign.project_id, f"campaign:{campaign.id}:run:{campaign.run_count}",
            CAMPAIGN_RUN,
            {"campaign_id": str(campaign.id), "workspace_id": str(campaign.workspace_id),
             "project_id": str(campaign.project_id)},
            workspace_id=campaign.workspace_id)

    # --- reads ------------------------------------------------------------

    def get(self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID) -> Campaign:
        return self._resolve(campaign_id, workspace_id, project_id)

    def list_campaigns(self, *, workspace_id: UUID, project_id: UUID) -> list[Campaign]:
        return [c for c in self.campaigns.values()
                if c.workspace_id == workspace_id and c.project_id == project_id]

    def events_for(self, campaign_id: UUID, *, workspace_id: UUID,
                   project_id: UUID) -> tuple[CampaignEvent, ...]:
        campaign = self._resolve(campaign_id, workspace_id, project_id)
        return self._events.events(campaign.id)

    def last_event_sequence(self, campaign: Campaign) -> int:
        return self._events.last_sequence(campaign.id)

    # --- lifecycle --------------------------------------------------------

    def create(self, spec: CampaignSpec) -> Campaign:
        campaign = Campaign(
            id=uuid4(), workspace_id=spec.workspace_id, project_id=spec.project_id,
            objective=spec.objective, hypothesis=spec.hypothesis,
            candidate_limit=spec.candidate_limit,
            budget_limit_micros=spec.budget_limit_micros,
            minimum_gain=spec.minimum_gain, baseline_config=dict(spec.baseline_config),
            budget=BudgetLedger(limit_micros=spec.budget_limit_micros))
        self.campaigns[campaign.id] = campaign
        self._emit(campaign, "campaign.created", {
            "status": campaign.status, "budget_limit_micros": spec.budget_limit_micros,
            "candidate_limit": spec.candidate_limit}, bump=False)
        return campaign

    def freeze(self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID,
               documents: Mapping[str, str], validation_queries: Mapping[str, str],
               holdout_queries: Mapping[str, str],
               validation_labels: Mapping[str, Sequence[str]],
               holdout_labels: Mapping[str, Sequence[str]],
               candidates: Sequence[dict | CandidateConfig],
               baseline_config: CandidateConfig | None = None,
               source_versions: Mapping[str, UUID] | None = None,
               dataset_version_id: UUID | None = None, protocol_id: UUID | None = None,
               protocol_minimum_gain: float | None = None,
               rate_card=None) -> Campaign:
        """Freeze the protocol on a draft: validate every candidate into
        the canonical CandidateConfig (C-2 — a typo'd key fails here),
        register run inputs, splits and experiment identities. When a
        rate card is supplied, its version is pinned into the frozen
        policy (C-5 freeze-pin): a later run must settle through that
        same card version or fail closed (RateCardMismatch)."""
        campaign = self._resolve(campaign_id, workspace_id, project_id)
        next_state(campaign.status, "freeze")  # draft only, else InvalidTransition
        if campaign.frozen:
            raise ValueError("campaign protocol is already frozen")
        if not documents or any(not key.strip() or not text.strip() for key, text in documents.items()):
            raise ValueError("freeze requires a corpus with non-empty document IDs and text")
        document_ids = set(documents)
        if dataset_version_id is None:
            validation = BenchmarkInputs.freeze("validation", validation_queries, validation_labels, document_ids)
            holdout = BenchmarkInputs.freeze("holdout", holdout_queries, holdout_labels, document_ids)
        else:
            validation, holdout = self.datasets.campaign_inputs((workspace_id, project_id), dataset_version_id)
            if any(not labels <= document_ids for split in (validation, holdout) for labels in split.labels.values()):
                raise ValueError("Dataset relevance must reference documents in the selected corpus.")
        parsed = [c if isinstance(c, CandidateConfig) else validate_candidate(c)
                  for c in candidates]
        if len(parsed) > campaign.candidate_limit:
            raise ValueError("candidate count exceeds the campaign candidate_limit")
        baseline = baseline_config or validate_candidate(campaign.baseline_config)
        for config in (baseline, *parsed):
            self._candidate_ranker.validate(config)
        if protocol_minimum_gain is not None:
            campaign.minimum_gain = protocol_minimum_gain
        campaign.protocol_id = protocol_id
        campaign.dataset_version_id = dataset_version_id
        campaign.source_versions = MappingProxyType(dict(source_versions or {}))
        campaign.baseline = baseline
        campaign.baseline_config = baseline.model_dump(mode="json")
        campaign.candidates = parsed
        campaign.run_documents = MappingProxyType(dict(documents))
        campaign.run_validation_queries = validation.queries
        campaign.validation_labels = validation.labels
        campaign.holdout_exposure_digest = holdout.exposure_digest
        campaign.baseline_experiment_id = uuid4()
        campaign.candidate_experiment_ids = [uuid4() for _ in parsed]
        campaign.validation_split_id = uuid4()
        campaign.confirmation_split_id = uuid4()
        self.evaluation_writer.register_split(
            workspace_id, project_id, campaign.validation_split_id, "validation")
        self.evaluation_writer.register_split(
            workspace_id, project_id, campaign.confirmation_split_id,
            SPLIT_FOR_STAGE["confirmation"])
        self.holdouts.register(workspace_id, project_id, campaign.confirmation_split_id, holdout)
        campaign.rate_card_version = rate_card.version if rate_card is not None else None
        campaign.frozen_fingerprint = fingerprint({
            "objective": campaign.objective, "hypothesis": campaign.hypothesis,
            "candidate_limit": campaign.candidate_limit,
            "budget_limit_micros": campaign.budget_limit_micros,
            "minimum_gain": campaign.minimum_gain,
            "rate_card_version": campaign.rate_card_version,
            "baseline": campaign.baseline.model_dump(mode="json"),
            "documents": dict(campaign.run_documents),
            "source_versions": {doc_id: str(version) for doc_id, version in (source_versions or {}).items()},
            "validation_digest": validation.content_digest,
            "holdout_digest": holdout.content_digest,
            "candidates": [c.model_dump(mode="json") for c in parsed],
            **({"protocol_id": str(protocol_id)} if protocol_id is not None else {}),
        }, default=str)
        campaign.frozen = True
        self._transition(campaign, "freeze", {
            "frozen_fingerprint": campaign.frozen_fingerprint,
            "candidate_count": len(parsed)})
        return campaign

    def update_draft(self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID,
                     objective: str | None = None, hypothesis: str | None = None,
                     candidate_limit: int | None = None,
                     budget_limit_micros: int | None = None,
                     minimum_gain: float | None = None) -> Campaign:
        """PATCH semantics: draft-only editing; a frozen protocol and
        any started campaign are immutable here."""
        campaign = self._resolve(campaign_id, workspace_id, project_id)
        if campaign.status != "draft":
            raise InvalidTransition(
                f"campaign in state {campaign.status!r} cannot be edited")
        if campaign.frozen:
            raise ValueError("a frozen campaign protocol cannot be edited")
        if (budget_limit_micros is not None
                and budget_limit_micros < campaign.budget.spent_micros + campaign.budget.reserved_micros):
            raise ValueError("the budget limit cannot be lower than spent and reserved funds")
        if objective is not None:
            campaign.objective = objective
        if hypothesis is not None:
            campaign.hypothesis = hypothesis
        if candidate_limit is not None:
            campaign.candidate_limit = candidate_limit
        if budget_limit_micros is not None:
            campaign.budget_limit_micros = budget_limit_micros
            campaign.budget.limit_micros = budget_limit_micros
        if minimum_gain is not None:
            campaign.minimum_gain = minimum_gain
        campaign.revision += 1
        return campaign

    def start(self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID) -> Campaign:
        with self._control_lock:
            campaign = self._resolve(campaign_id, workspace_id, project_id)
            next_state(campaign.status, "start")
            if not campaign.frozen:
                raise ValueError("campaign must be frozen before it can start")
            self._transition(campaign, "start")
            self._enqueue_run(campaign)
            return campaign

    def completed_attempts(self, campaign_id: UUID, *, workspace_id: UUID,
                           project_id: UUID) -> frozenset[tuple[str, UUID]]:
        """The campaign's durable execution progress: the (stage,
        experiment_id) pairs that already hold an official evaluation,
        read from the evaluator's records — the service's attempt
        records. A paused, resumed or recovered run consults this to
        know exactly which attempts are already done."""
        campaign = self._resolve(campaign_id, workspace_id, project_id)
        done: set[tuple[str, UUID]] = set()
        for experiment_id in (campaign.baseline_experiment_id,
                              *campaign.candidate_experiment_ids):
            if experiment_id is None:
                continue
            for record in self.evaluation_writer.evaluations_for(
                    workspace_id, project_id, campaign.id, experiment_id):
                done.add((record.stage, experiment_id))
        return frozenset(done)

    def run_campaign(self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID,
                     ranker: finalization.Ranker | None = None,
                     estimate_micros: int = 0,
                     usage_ledger=None, rate_card=None,
                     job: Job | None = None, now: float | None = None,
                     lease_seconds: float = 3600.0) -> CampaignReport | None:
        """Execute this campaign's run end to end. Returns the report,
        or None when the campaign was paused, cancelled, left awaiting
        approval, or failed — its state and event log say which.

        Two claim modes. By default the service claims the campaign's
        queued run job itself (scoped, payload-matched: no other
        campaign's job can be taken) and finishes it here — the API /
        synchronous path. When ``job`` is given, the caller (the worker
        loop) already claimed that run job under its own fence: the
        service executes under the caller's claim and leaves finishing
        the job to the caller.

        Recovery: when the campaign is still ``running`` but no
        executor is live — its previous worker died mid-run and the run
        job was reconciled and re-queued — the claim is a recovery
        claim. The campaign never left ``running`` (the C-1 machine has
        no running -> queued); the dead executor's open reservations
        are released (its settled attempts stay settled) and execution
        resumes from the recorded attempt state. A campaign with a
        live executor refuses a second driver, and a stale run job for
        a terminal campaign is a no-op for a worker caller.
        """
        campaign = self._resolve(campaign_id, workspace_id, project_id)
        if (rate_card is not None and campaign.rate_card_version is not None
                and rate_card.version != campaign.rate_card_version):
            # C-5 freeze-pin, fail closed: before any claim, transition
            # or reservation — no money moves, the campaign is untouched.
            raise RateCardMismatch(campaign.rate_card_version, rate_card.version)
        own_finish = job is None
        with self._control_lock:
            if campaign.status in TERMINAL_STATES:
                if own_finish:
                    next_state(campaign.status, "claim")  # raises InvalidTransition
                return None  # stale run job for a finished campaign: nothing to do
            if campaign.status not in ("queued", "running"):
                next_state(campaign.status, "claim")  # raises InvalidTransition
            if campaign.executing:
                raise InvalidTransition("campaign already has a live executor")
            if job is not None:
                if (job.payload.get("campaign_id") != str(campaign.id)
                        or job.workspace_id != workspace_id
                        or job.project_id != project_id):
                    raise ValueError("job does not belong to this campaign's scope")
                current = self.queue.get(job.id)
                if (current.status != "running" or current.lease_owner != job.lease_owner
                        or current.fencing_token != job.fencing_token):
                    raise InvalidTransition("campaign job claim is stale")
            else:
                job = self.queue.claim(
                    "campaign-service", [CAMPAIGN_RUN],
                    now=time.time() if now is None else now,
                    lease_seconds=lease_seconds,
                    workspace_id=workspace_id, project_id=project_id,
                    payload_match={"campaign_id": str(campaign_id)})
                if job is None:
                    raise InvalidTransition("campaign has no queued run job to claim")
            campaign.executing = True
            if campaign.status == "running":
                # Recovery claim: release the dead executor's orphaned
                # reservations before resuming; no state transition — the
                # campaign is already running, and the restart is recorded.
                campaign.budget.release_open()
                self._emit(campaign, "campaign.started",
                           {"status": "running", "recovered": True})
            else:
                self._transition(campaign, "claim")
        interrupted = False
        try:
            report = finalization.execute(
                self, campaign, ranker or self._candidate_ranker,
                estimate_micros=estimate_micros,
                usage_ledger=usage_ledger, rate_card=rate_card)
        except (QuotaExhausted, PolicyDeniedError, RouteIneligibleError,
                RouteUnknownError, UnknownQuotaLimit) as error:
            with self._control_lock:
                if campaign.status not in ("pausing", "cancelling"):
                    campaign.budget.release_open()
                    quota = isinstance(error, QuotaExhausted)
                    campaign.wait_reason = "model_quota_exhausted" if quota else "model_route_denied"
                    retry_at = error.next_eligible_at if quota else None
                    self._transition(campaign, "fail", {
                        "reason": campaign.wait_reason,
                        **({"next_eligible_at": retry_at.isoformat()} if retry_at else {}),
                    })
            report = None
        except Exception:
            with self._control_lock:
                if campaign.status not in ("completed", "failed", "cancelled", "paused", "pausing", "cancelling"):
                    campaign.budget.release_open()
                    self._transition(campaign, "fail", {"reason": "execution_error"})
            report = None
        except BaseException:
            interrupted = True
            raise
        finally:
            with self._control_lock:
                if campaign.status in ("pausing", "cancelling"):
                    campaign.budget.release_open()
                    action = "reconcile_pause" if campaign.status == "pausing" else "settle_cancel"
                    self._transition(campaign, action)
                campaign.executing = False
                if own_finish and not interrupted:
                    outcome = {"completed": "succeeded", "paused": "succeeded",
                               "cancelled": "cancelled"}.get(campaign.status, "failed")
                    self.queue.finish(job.id, "campaign-service", job.fencing_token, outcome,
                                      now=time.time() if now is None else now,
                                      error_code=None if outcome == "succeeded" else campaign.status)
        return report

    def pause(self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID) -> Campaign:
        with self._control_lock:
            campaign = self._resolve(campaign_id, workspace_id, project_id)
            self._transition(campaign, "pause")
            if not campaign.executing:
                # No live executor to reconcile the in-flight work, so the
                # reconciliation is immediate; a live executor reconciles
                # at its next attempt boundary instead.
                campaign.budget.release_open()
                self._transition(campaign, "reconcile_pause")
            return campaign

    def resume(self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID) -> Campaign:
        with self._control_lock:
            campaign = self._resolve(campaign_id, workspace_id, project_id)
            self._transition(campaign, "resume")
            self._enqueue_run(campaign)
            return campaign

    def cancel(self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID) -> Campaign:
        with self._control_lock:
            campaign = self._resolve(campaign_id, workspace_id, project_id)
            self._transition(campaign, "cancel")
            if not campaign.executing:
                # Immediate settlement when no executor is mid-run; a live
                # executor settles at its next attempt boundary instead.
                campaign.budget.release_open()
                self._transition(campaign, "settle_cancel")
            return campaign

    def request_approval(self, campaign_id: UUID, *, workspace_id: UUID,
                         project_id: UUID) -> Campaign:
        campaign = self._resolve(campaign_id, workspace_id, project_id)
        return self._transition(campaign, "request_approval")

    def decide_approval(self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID,
                        approved: bool) -> Campaign:
        campaign = self._resolve(campaign_id, workspace_id, project_id)
        if approved:
            self._transition(campaign, "approve", {"decision": "approved"})
            self._enqueue_run(campaign)
        else:
            self._transition(campaign, "reject_approval", {"decision": "rejected"})
        return campaign

    def request_budget_increase(
        self, campaign_id: UUID, *, workspace_id: UUID, project_id: UUID,
        proposed_limit: int, reason: str, requested_by: str,
    ) -> BudgetApproval:
        campaign = self._resolve(campaign_id, workspace_id, project_id)
        if campaign.status not in BUDGET_CHANGE_STATES or campaign.executing:
            raise InvalidTransition("Budget changes require a draft or a campaign that has stopped running.")
        current_limit = campaign.budget.limit_micros
        if not current_limit < proposed_limit <= self._budget_increase_hard_cap_micros:
            raise ValueError("Proposed budget must increase the current limit and stay within the approval cap.")
        now = datetime.now(timezone.utc)
        if any(approval.status_at(now) == "pending" and approval.base_limit_micros == current_limit
               for approval in campaign.budget_approvals.values()):
            raise ValueError("A budget increase is already pending.")
        approval_id = uuid4()
        expires_at = now + APPROVAL_TTL
        action = fingerprint({
            "action": "increase_campaign_budget", "approval_id": str(approval_id),
            "workspace_id": str(workspace_id), "project_id": str(project_id),
            "campaign_id": str(campaign_id), "base_limit_micros": current_limit,
            "proposed_budget_limit_micros": proposed_limit, "expires_at": expires_at.isoformat(),
        })
        approval = BudgetApproval(approval_id, current_limit, proposed_limit, reason,
                                  requested_by, action, expires_at)
        campaign.budget_approvals[approval.id] = approval
        self._emit(campaign, "budget.increase_requested", {"approval_id": str(approval.id)})
        return approval

    def decide_budget_increase(
        self, campaign_id: UUID, approval_id: UUID, *, workspace_id: UUID, project_id: UUID,
        action_sha256: str, decision: Literal["approved", "denied"], decided_by: str,
        reason: str | None,
    ) -> BudgetApproval:
        campaign = self._resolve(campaign_id, workspace_id, project_id)
        approval = campaign.budget_approvals.get(approval_id)
        if approval is None:
            raise KeyError(approval_id)
        if approval.action_sha256 != action_sha256 or approval.status_at(datetime.now(timezone.utc)) != "pending":
            raise ValueError("The pending approval is expired, already decided or has a different action digest.")
        if campaign.status not in BUDGET_CHANGE_STATES or campaign.executing:
            raise InvalidTransition("The campaign cannot accept a budget decision in its current state.")
        if decision == "approved":
            ledger = campaign.budget
            proposed = approval.proposed_budget_limit_micros
            if (ledger.limit_micros != approval.base_limit_micros
                    or proposed > self._budget_increase_hard_cap_micros
                    or proposed < ledger.spent_micros + ledger.reserved_micros):
                raise ValueError("The campaign budget changed or exceeds the proposed limit.")
            ledger.limit_micros = proposed
            campaign.budget_limit_micros = proposed
        decided = replace(approval, decision=decision, decided_by=decided_by, decision_reason=reason)
        campaign.budget_approvals[approval_id] = decided
        self._emit(campaign, "budget.increase_decided", {
            "approval_id": str(approval.id), "decision": decision,
            "budget_limit_micros": campaign.budget_limit_micros,
        })
        if campaign.status == "awaiting_approval":
            self.decide_approval(campaign_id, workspace_id=workspace_id, project_id=project_id,
                                 approved=decision == "approved")
        return decided
