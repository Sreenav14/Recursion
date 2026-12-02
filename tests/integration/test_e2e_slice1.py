"""Slice 1/2 integration gates (Agent H) — cross-agent seams that did
not exist in Slice 0: gateway denial, pause -> resume through the
worker, and crash recovery under fencing.

Each test exercises gateway admission, campaign transitions, or worker fencing with synthetic data.

Run: PYTHONPATH=src python -m unittest tests.integration.test_e2e_slice1
"""

import unittest
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from research.agents.contracts import BaselineEvidence
from research.campaigns import CampaignService, CampaignSpec
from research.campaigns.budget import BudgetLedger
from research.campaigns.jobs import JobQueue
from research.campaigns.worker_loop import run_worker
from research.evaluation.records import InMemoryEvaluationWriter
from research.evaluation.smoke import load_synthetic_fixture
from research.experiments.config import to_lexical, validate_candidate
from research.experiments.retrieval import LexicalOperator
from research.intelligence.gateway import CardRegistry, GatewayRequest, ModelRoute, QuotaStore, QuotaWindows
from research.intelligence.langchain import FakeResearchModels, as_gateway
from research.intelligence.pricing import RateCard, RouteRate
from research.kernel.scope import Scope

WS, PR = uuid4(), uuid4()


def _fixture():
    fixture = load_synthetic_fixture()
    labels = {q: set(ids) for q, ids in fixture["relevance"].items()}
    return fixture["documents"], fixture["questions"], labels


def _ranker(documents, queries, config):
    operator = LexicalOperator(documents, to_lexical(config))
    return {qid: operator.retrieve(q, limit=config.top_k) for qid, q in queries.items()}


def _spec(**overrides):
    fields = dict(workspace_id=WS, project_id=PR, objective="Beat baseline recall",
                  hypothesis="Length normalization helps", candidate_limit=2,
                  budget_limit_micros=1_000_000, minimum_gain=0.0,
                  baseline_config={"bm25_b": 0.0})
    fields.update(overrides)
    return CampaignSpec(**fields)


def _frozen_campaign(service):
    documents, questions, labels = _fixture()
    campaign = service.create(_spec())
    service.freeze(campaign.id, workspace_id=WS, project_id=PR, documents=documents,
                   validation_queries=questions, holdout_queries=questions,
                   validation_labels=labels, holdout_labels=labels,
                   candidates=[{"bm25_b": 0.0}, {"bm25_b": 0.75}])
    return campaign


class GatewayDenialSeamTests(unittest.TestCase):
    """Handbook ch.05 + ch.09 §3.2 — the model gateway is the sole
    provider invocation boundary; a denial (quota exhausted / no
    verified route) must leave the campaign in a TRUTHFUL condition:
    status stays a real C-1 state (quota-wait is NOT a state) with
    wait_reason persisted, or the campaign fails — never a fake
    'waiting' status and never silent progress."""

    def test_gateway_denied_invocation_leaves_truthful_terminal_state(self):
        models = FakeResearchModels()
        now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        tomorrow = now + timedelta(days=1)
        route = ModelRoute("fake-plan", "test-provider", "fake", "plan", "verified_zero", "zero-v1",
                           "synthetic-capability", "synthetic-policy", now, tomorrow)
        card = RateCard(version="zero-v1", routes=(RouteRate(
            route_id=route.route_id, provider=route.provider, model=route.model, feature=None,
            charge_class="verified_zero", input_micros_per_1k_tokens=0, output_micros_per_1k_tokens=0,
            valid_from=now, valid_to=None, verified_at=now, evidence_ref="synthetic-rate"),))
        quota = QuotaWindows(QuotaStore())
        quota.open_window(route.provider, "requests", now, tomorrow, 0)
        gateway = as_gateway(models, [route], quota, cards=CardRegistry({card.version: card}), now_fn=lambda: now)
        service = CampaignService()
        campaign = _frozen_campaign(service)

        def gateway_backed_ranker(documents, queries, config):
            gateway.invoke(route.route_id, GatewayRequest(kind="plan", objective=campaign.objective,
                baseline=BaselineEvidence(recall_at_10=0.5, mrr_at_10=0.5, question_count=1)),
                scope=Scope(workspace_id=WS, project_id=PR), operation_key=f"{campaign.id}:plan")
            return _ranker(documents, queries, config)

        service.start(campaign.id, workspace_id=WS, project_id=PR)
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      ranker=gateway_backed_ranker, estimate_micros=50)
        self.assertIsNone(report)
        self.assertEqual(campaign.status, "failed")
        self.assertEqual(campaign.wait_reason, "model_quota_exhausted")
        self.assertEqual(len(models.ledger.records), 0)
        self.assertEqual((campaign.budget.spent_micros, campaign.budget.reserved_micros), (0, 0))
        self.assertEqual(service.evaluation_writer.evaluations_for(
            WS, PR, campaign.id, campaign.baseline_experiment_id), ())
        event = service.events_for(campaign.id, workspace_id=WS, project_id=PR)[-1]
        self.assertEqual(event.event_type, "campaign.failed")
        self.assertEqual(event.payload["next_eligible_at"], tomorrow.isoformat())


class _PauseOnceRanker:
    """Ranker that requests a pause during its first invocation, the
    way an operator/API pause lands while an attempt is running. The
    service honors it at the attempt boundary (Slice 0 semantics)."""

    def __init__(self, service, campaign_id):
        self._service = service
        self._campaign_id = campaign_id
        self._paused = False
        self.calls: list[str] = []

    def __call__(self, documents, queries, config):
        self.calls.append(config.fingerprint())
        if not self._paused:
            self._paused = True
            self._service.pause(self._campaign_id, workspace_id=WS, project_id=PR)
        return _ranker(documents, queries, config)


class PauseResumeWorkerSeamTests(unittest.TestCase):
    """Slice 2 / Agent A2 — pause -> resume driven by the campaign
    worker loop completes the campaign, and every attempt is executed
    EXACTLY ONCE across the interruption: the attempt that was running
    when the pause landed is settled and recorded once, and the resumed
    run does not re-execute it.

    Driving shape: dispatch jobs on the service's own queue, claimed
    by run_worker (C-8). Dispatch jobs carry priority 1 so the loop
    takes the dispatch before the service's internal run job — the
    handler's run_campaign claims that job itself, scoped and
    payload-matched. The test-local handler mirrors
    worker_loop.make_campaign_handler, plus the queued branch the
    production handler does not have today (it calls service.start
    unconditionally, which a resumed campaign rejects) — that gap is
    recorded in GATES.md for Agents A2/G, not worked around silently:
    the branch is stated here, in the open.

    The fixture campaign has exactly 5 attempts: baseline validation,
    candidate validation x2, baseline confirmation, winner
    confirmation. Exactly-once is asserted on ranker invocations AND
    on official evaluation records per (experiment, stage)."""

    def test_pause_resume_via_worker_completes_with_each_attempt_once(self):
        writer = InMemoryEvaluationWriter()
        service = CampaignService(evaluation_writer=writer)
        campaign = _frozen_campaign(service)
        ranker = _PauseOnceRanker(service, campaign.id)

        def dispatch(job):
            payload = job.payload
            cid = UUID(payload["campaign_id"])
            current = service.get(cid, workspace_id=WS, project_id=PR)
            if current.status == "draft":
                service.start(cid, workspace_id=WS, project_id=PR)
            service.run_campaign(cid, workspace_id=WS, project_id=PR,
                                 ranker=ranker, estimate_micros=1000)

        def drive(operation_key):
            service.queue.enqueue(
                PR, operation_key, "campaign.run",
                {"campaign_id": str(campaign.id), "workspace_id": str(WS),
                 "project_id": str(PR)},
                workspace_id=WS, priority=1)
            return run_worker(service.queue, dispatch, worker_id="gate-worker",
                              max_idle_cycles=1, sleep_fn=lambda _s: None)

        # Leg 1: the pause lands during the first attempt; the worker
        # drives the campaign to the paused state and stops.
        stats = drive("gate:dispatch:1")
        self.assertEqual(stats.succeeded, 1, "leg 1 dispatch job did not succeed")
        self.assertEqual(service.get(campaign.id, workspace_id=WS, project_id=PR).status,
                         "paused", "pause requested mid-run was not honored")
        self.assertEqual(len(ranker.calls), 1,
                         "more than the interrupted attempt executed before the pause")

        # Leg 2: resume re-queues the campaign; the worker completes it.
        service.resume(campaign.id, workspace_id=WS, project_id=PR)
        stats = drive("gate:dispatch:2")
        self.assertEqual(stats.succeeded, 1, "leg 2 dispatch job did not succeed")
        campaign = service.get(campaign.id, workspace_id=WS, project_id=PR)
        self.assertEqual(campaign.status, "completed",
                         "resumed campaign did not complete via the worker")
        self.assertIsNotNone(campaign.report, "resumed campaign issued no report")
        self.assertEqual(campaign.report.outcome, "verified_improvement")

        # Exactly once: 5 attempts total across both legs, and exactly
        # one official record per (experiment, stage).
        self.assertEqual(
            len(ranker.calls), 5,
            f"expected 5 attempt executions across pause+resume, saw "
            f"{len(ranker.calls)} — the resumed run re-executed attempts")
        experiment_ids = [campaign.baseline_experiment_id, *campaign.candidate_experiment_ids]
        seen: dict[tuple[UUID, str], int] = {}
        total = 0
        for experiment_id in experiment_ids:
            for record in writer.evaluations_for(WS, PR, campaign.id, experiment_id):
                key = (experiment_id, record.stage)
                seen[key] = seen.get(key, 0) + 1
                total += 1
        self.assertEqual(total, 5, f"expected 5 official records, saw {total}: {seen}")
        for key, count in seen.items():
            self.assertEqual(count, 1, f"attempt {key} was recorded {count} times")


class CrashRecoveryFencingSeamTests(unittest.TestCase):
    """Migration 0004 fencing + C-5 settle idempotency, composed: a
    worker claims a job and settles its attempt budget, then crashes
    (no finish; the lease expires). The reconciler takes the job; the
    crashed worker's stale fence can neither finish the job nor settle
    the budget a second time — settled micros are counted exactly
    once — and a fresh worker can still complete the job under its
    own fence.

    This is the primitives-level composition the contracts pin today.
    The service-level variant (a crashed run_campaign resumed without
    double-settling its attempts) is guarded by the pause/resume
    exactly-once assertions above once Agent A2 lands attempt-level
    resume; the queue/ledger seam itself is what is asserted here."""

    def test_stale_fence_cannot_settle_budget_twice(self):
        queue = JobQueue()
        ledger = BudgetLedger(limit_micros=1_000_000)
        campaign_id = uuid4()
        job = queue.enqueue(PR, "gate:attempt-1", "campaign.run",
                            {"campaign_id": str(campaign_id)}, workspace_id=WS)

        # Worker A claims and does the work: reserve + settle 900.
        claim_a = queue.claim("worker-a", ["campaign.run"], now=100.0, lease_seconds=10.0,
                              workspace_id=WS, project_id=PR)
        self.assertIsNotNone(claim_a)
        fence_a = claim_a.fencing_token  # snapshot: the Job object mutates
        reservation = ledger.reserve(campaign_id, "gate:attempt-1", 1000)
        ledger.settle(reservation.id, 900)
        self.assertEqual(ledger.spent_micros, 900)

        # A crashes: no finish. The lease expires; the reconciler takes
        # the job and the fence moves on.
        expired = queue.reconcile_expired(now=200.0)
        self.assertIn(job.id, [j.id for j in expired])
        self.assertEqual(queue.get(job.id).status, "reconciling")

        # A's stale fence cannot finish the job, cannot resolve it,
        # and re-settling its reservation counts nothing twice.
        self.assertFalse(queue.finish(job.id, "worker-a", fence_a, "succeeded", now=201.0),
                         "a stale fence finished the job")
        self.assertFalse(queue.resolve(job.id, fence_a, "queued", retry_at=202.0),
                         "a stale fence resolved the job")
        ledger.settle(reservation.id, 900)  # idempotent replay of the same actual
        self.assertEqual(ledger.spent_micros, 900,
                         "settled micros were counted twice after the crash")
        with self.assertRaises(ValueError,
                               msg="re-settling with a different actual was accepted"):
            ledger.settle(reservation.id, 901)
        self.assertEqual(ledger.spent_micros, 900)

        # Recovery: resolve under the CURRENT fence, worker B claims
        # under a new fence and finishes — exactly one completion.
        current_fence = queue.get(job.id).fencing_token
        self.assertTrue(queue.resolve(job.id, current_fence, "queued", retry_at=202.0))
        claim_b = queue.claim("worker-b", ["campaign.run"], now=203.0, lease_seconds=10.0,
                              workspace_id=WS, project_id=PR)
        self.assertIsNotNone(claim_b)
        self.assertNotEqual(claim_b.fencing_token, fence_a)
        self.assertTrue(queue.finish(job.id, "worker-b", claim_b.fencing_token,
                                     "succeeded", now=204.0))
        self.assertEqual(queue.get(job.id).status, "succeeded")
        self.assertEqual(ledger.spent_micros, 900,
                         "settled micros changed during recovery")


if __name__ == "__main__":
    unittest.main()
