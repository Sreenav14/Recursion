"""Worker loop (Agent G, Slice 0): claim -> handle -> finish with fencing.

The loop owns no campaign logic; these tests pin the queue mechanics:
happy path, handler failure marks the job failed and the loop moves on,
a lost fence is skipped/logged rather than forced, and an empty queue
exits cleanly after max_idle_cycles.
"""

import unittest
from uuid import uuid4

from research.campaigns import CampaignService, CampaignSpec, JobQueue
from research.campaigns.worker_loop import (
    CAMPAIGN_RUN, make_campaign_handler, make_campaign_reconciler, run_worker)
from .campaign_fixture import load_campaign_fixture


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _loop(queue, handler, clock, **overrides):
    kwargs = dict(worker_id="w1", poll_seconds=0.0, lease_seconds=60.0,
                  max_idle_cycles=1, now_fn=clock, sleep_fn=lambda s: None)
    kwargs.update(overrides)
    return run_worker(queue, handler, **kwargs)


class WorkerLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.queue = JobQueue()
        self.workspace = uuid4()
        self.project = uuid4()

    def _enqueue(self, key="op-1", priority=0):
        return self.queue.enqueue(self.project, key, CAMPAIGN_RUN,
                                  {"campaign_id": "x"}, priority=priority,
                                  workspace_id=self.workspace)

    def test_claim_handle_finish_happy_path(self) -> None:
        job = self._enqueue()
        seen = []
        stats = _loop(self.queue, lambda j: seen.append(j.id), self.clock)
        self.assertEqual(seen, [job.id])
        finished = self.queue.get(job.id)
        self.assertEqual(finished.status, "succeeded")
        self.assertIsNone(finished.lease_owner)
        self.assertEqual((stats.succeeded, stats.failed, stats.stale), (1, 0, 0))

    def test_handler_exception_marks_failed_and_loop_continues(self) -> None:
        bad = self._enqueue("op-bad", priority=10)
        good = self._enqueue("op-good", priority=0)
        seen = []

        def handler(job):
            seen.append(job.id)
            if job.id == bad.id:
                raise RuntimeError("boom")

        stats = _loop(self.queue, handler, self.clock)
        self.assertEqual(seen, [bad.id, good.id])  # priority order, no stop
        self.assertEqual(self.queue.get(bad.id).status, "failed")
        self.assertEqual(self.queue.get(bad.id).last_error_code, "handler_error")
        self.assertEqual(self.queue.get(good.id).status, "succeeded")
        self.assertEqual((stats.succeeded, stats.failed), (1, 1))

    def test_stale_fence_finish_is_skipped_not_forced(self) -> None:
        job = self._enqueue()

        def handler(j):
            # Lease expires mid-handling and a reconciler takes the job:
            # the fencing token moves on, so our finish must be rejected.
            self.clock.now += 3600.0
            self.queue.reconcile_expired(now=self.clock.now)

        with self.assertLogs("research.campaigns.worker_loop", level="WARNING"):
            stats = _loop(self.queue, handler, self.clock)
        self.assertEqual(self.queue.get(job.id).status, "reconciling")
        self.assertEqual((stats.succeeded, stats.stale), (0, 1))

    def test_empty_queue_exits_after_max_idle_cycles(self) -> None:
        stats = _loop(self.queue, lambda j: None, self.clock, max_idle_cycles=3)
        self.assertEqual(stats.idle_cycles, 3)
        self.assertEqual((stats.succeeded, stats.failed, stats.stale), (0, 0, 0))

    def test_no_retry_of_failed_job(self) -> None:
        job = self._enqueue()
        calls = []

        def handler(j):
            calls.append(j.id)
            raise ValueError("poison")

        _loop(self.queue, handler, self.clock, max_idle_cycles=2)
        self.assertEqual(calls, [job.id])  # exactly once: no loop-level retry
        self.assertEqual(self.queue.get(job.id).status, "failed")


class CampaignHandlerTests(unittest.TestCase):
    """The campaign.run handler against the unified CampaignService:
    a dispatch job naming a frozen campaign drives it through
    service.start + service.run_campaign (the API start entry) to a
    completed campaign, and this loop finishes the dispatch job."""

    def test_frozen_campaign_completes_through_the_loop(self) -> None:
        ws, pr = uuid4(), uuid4()
        fixture = load_campaign_fixture()
        labels = {q: set(ids) for q, ids in fixture["relevance"].items()}
        service = CampaignService()
        campaign = service.create(CampaignSpec(
            workspace_id=ws, project_id=pr, objective="Beat baseline recall",
            hypothesis="Length normalization helps", candidate_limit=2,
            budget_limit_micros=1_000_000, minimum_gain=0.0,
            baseline_config={"bm25_b": 0.0}))
        service.freeze(campaign.id, workspace_id=ws, project_id=pr,
                       documents=fixture["documents"],
                       validation_queries=fixture["questions"],
                       holdout_queries=fixture["questions"],
                       validation_labels=labels, holdout_labels=labels,
                       candidates=[{"bm25_b": 0.0}, {"bm25_b": 0.75}])
        dispatch = service.queue.enqueue(
            pr, f"campaign:{campaign.id}:dispatch", CAMPAIGN_RUN,
            {"campaign_id": str(campaign.id), "workspace_id": str(ws),
             "project_id": str(pr), "estimate_micros": 1000},
            workspace_id=ws)

        stats = _loop(service.queue, make_campaign_handler(service), Clock())

        self.assertEqual((stats.succeeded, stats.failed, stats.stale), (1, 0, 0))
        self.assertEqual(service.queue.get(dispatch.id).status, "succeeded")
        finished = service.get(campaign.id, workspace_id=ws, project_id=pr)
        self.assertEqual(finished.status, "completed")
        self.assertEqual(finished.outcome, "verified_improvement")
        self.assertIsNotNone(finished.report)


class SimulatedCrash(BaseException):
    """A worker dying mid-attempt (BaseException: uncatchable by the
    loop's handler-failure path, exactly like a real process death)."""


def _lexical_ranker(documents, queries, config):
    from research.experiments.config import to_lexical
    from research.experiments.retrieval import LexicalOperator
    operator = LexicalOperator(documents, to_lexical(config))
    return {q: operator.retrieve(text, limit=10) for q, text in queries.items()}


def _frozen_service():
    ws, pr = uuid4(), uuid4()
    fixture = load_campaign_fixture()
    labels = {q: set(ids) for q, ids in fixture["relevance"].items()}
    service = CampaignService()
    campaign = service.create(CampaignSpec(
        workspace_id=ws, project_id=pr, objective="Beat baseline recall",
        hypothesis="Length normalization helps", candidate_limit=2,
        budget_limit_micros=1_000_000, minimum_gain=0.0,
        baseline_config={"bm25_b": 0.0}))
    service.freeze(campaign.id, workspace_id=ws, project_id=pr,
                   documents=fixture["documents"],
                   validation_queries=fixture["questions"],
                   holdout_queries=fixture["questions"],
                   validation_labels=labels, holdout_labels=labels,
                   candidates=[{"bm25_b": 0.0}, {"bm25_b": 0.75}])
    return service, campaign, ws, pr


class CampaignWideningLoopTests(unittest.TestCase):
    """Slice 2 through the worker: the loop drives the service's own
    run jobs (not just dispatch jobs), honors pause/cancel at attempt
    boundaries, and recovers a crashed worker's campaign under a new
    fence without double execution."""

    def test_loop_claims_the_run_job_enqueued_by_start(self) -> None:
        service, campaign, ws, pr = _frozen_service()
        service.start(campaign.id, workspace_id=ws, project_id=pr)
        run_job = next(iter(service.queue._jobs.values()))

        stats = _loop(service.queue, make_campaign_handler(service), Clock())

        self.assertEqual((stats.succeeded, stats.failed, stats.stale), (1, 0, 0))
        self.assertEqual(service.queue.get(run_job.id).status, "succeeded")
        finished = service.get(campaign.id, workspace_id=ws, project_id=pr)
        self.assertEqual(finished.status, "completed")
        self.assertEqual(finished.outcome, "verified_improvement")
        self.assertIsNotNone(finished.report)

    def test_pause_at_boundary_through_loop_then_resume_completes(self) -> None:
        service, campaign, ws, pr = _frozen_service()
        clock = Clock()
        calls = {"n": 0}

        def pausing_ranker(documents, queries, config):
            calls["n"] += 1
            if calls["n"] == 1:
                service.pause(campaign.id, workspace_id=ws, project_id=pr)
            return _lexical_ranker(documents, queries, config)

        service.start(campaign.id, workspace_id=ws, project_id=pr)
        run_job = next(iter(service.queue._jobs.values()))
        stats = _loop(service.queue,
                      make_campaign_handler(service, ranker=pausing_ranker), clock)
        # The pause was honored at the boundary and the run job finished
        # truthfully (succeeded = drove the campaign to its state), with
        # the campaign resumable in paused.
        self.assertEqual((stats.succeeded, stats.failed), (1, 0))
        self.assertEqual(service.queue.get(run_job.id).status, "succeeded")
        self.assertEqual(service.get(campaign.id, workspace_id=ws,
                                     project_id=pr).status, "paused")

        service.resume(campaign.id, workspace_id=ws, project_id=pr)
        stats = _loop(service.queue, make_campaign_handler(service), clock)
        self.assertEqual((stats.succeeded, stats.failed), (1, 0))
        finished = service.get(campaign.id, workspace_id=ws, project_id=pr)
        self.assertEqual(finished.status, "completed")
        self.assertEqual(finished.outcome, "verified_improvement")
        self.assertIsNotNone(finished.report)
        # Attempt-level resume: the pausing ranker ran only in the first
        # drive (1 call), and the resumed drive recorded exactly the 4
        # remaining attempts — 5 recorded attempts total, none repeated.
        self.assertEqual(calls["n"], 1)
        self.assertEqual(len(service.completed_attempts(
            campaign.id, workspace_id=ws, project_id=pr)), 5)

    def test_cancel_through_loop_releases_budget_and_publishes_no_report(self) -> None:
        service, campaign, ws, pr = _frozen_service()
        calls = {"n": 0}

        def cancelling_ranker(documents, queries, config):
            calls["n"] += 1
            if calls["n"] == 2:
                service.cancel(campaign.id, workspace_id=ws, project_id=pr)
            return _lexical_ranker(documents, queries, config)

        service.start(campaign.id, workspace_id=ws, project_id=pr)
        stats = _loop(service.queue,
                      make_campaign_handler(service, ranker=cancelling_ranker),
                      Clock())
        self.assertEqual((stats.succeeded, stats.failed), (1, 0))
        finished = service.get(campaign.id, workspace_id=ws, project_id=pr)
        self.assertEqual(finished.status, "cancelled")
        self.assertIsNone(finished.report)
        self.assertEqual(finished.budget.reserved_micros, 0)
        self.assertEqual(calls["n"], 2)  # nothing ran after the boundary
        types = [e.event_type for e in service.events_for(
            campaign.id, workspace_id=ws, project_id=pr)]
        self.assertNotIn("report.published", types)
        self.assertEqual(types[-1], "campaign.cancelled")

    def test_crash_recovery_two_workers_and_stale_fence(self) -> None:
        service, campaign, ws, pr = _frozen_service()
        clock = Clock()
        queue = service.queue

        def crashing_ranker(documents, queries, config):
            raise SimulatedCrash()

        service.start(campaign.id, workspace_id=ws, project_id=pr)
        run_job = next(iter(queue._jobs.values()))
        with self.assertRaises(SimulatedCrash):
            _loop(queue, make_campaign_handler(service, ranker=crashing_ranker),
                  clock, worker_id="worker-1", lease_seconds=30.0)
        # Worker-1 died mid-attempt: job still leased under its fence,
        # campaign stranded in running, nothing scored yet.
        self.assertEqual(queue.get(run_job.id).status, "running")
        self.assertEqual(service.get(campaign.id, workspace_id=ws,
                                     project_id=pr).status, "running")
        dead_fence = queue.get(run_job.id).fencing_token

        # The lease expires; worker-2's loop reconciles the expired job
        # (reconciling -> re-queued by the campaign reconciler), claims
        # it under a new fence and recovers the campaign to completion.
        clock.now += 31.0
        stats = _loop(queue, make_campaign_handler(service), clock,
                      worker_id="worker-2", lease_seconds=30.0,
                      reconciler=make_campaign_reconciler(queue, now_fn=clock))
        self.assertEqual((stats.succeeded, stats.failed, stats.stale), (1, 0, 0))
        finished = service.get(campaign.id, workspace_id=ws, project_id=pr)
        self.assertEqual(finished.status, "completed")
        self.assertEqual(finished.outcome, "verified_improvement")
        self.assertIsNotNone(finished.report)
        self.assertEqual(queue.get(run_job.id).status, "succeeded")
        # Exactly-once across the crash: 5 recorded attempts, one report.
        self.assertEqual(len(service.completed_attempts(
            campaign.id, workspace_id=ws, project_id=pr)), 5)
        types = [e.event_type for e in service.events_for(
            campaign.id, workspace_id=ws, project_id=pr)]
        self.assertEqual(types.count("report.published"), 1)
        self.assertEqual(finished.budget.reserved_micros, 0)
        # The dead worker's late finish/heartbeat with its stale fence
        # are rejected: it cannot publish or settle over the new owner.
        self.assertFalse(queue.finish(run_job.id, "worker-1", dead_fence,
                                      "succeeded", now=clock()))
        self.assertFalse(queue.heartbeat(run_job.id, "worker-1", dead_fence,
                                         now=clock()))


if __name__ == "__main__":
    unittest.main()
