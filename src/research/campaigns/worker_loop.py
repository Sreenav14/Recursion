"""Campaign worker loop: claim -> handle -> finish, with fencing (C-8).

The loop is deliberately small: it owns no campaign logic. It claims the
next job from the campaign JobQueue, hands it to an injected handler (an
application-service call), and finishes with the fencing token issued at
claim. A lost fence is logged and skipped, never forced: the reconciler
owns that job now. A handler exception finishes the job as failed —
retry is the queue's reconcile/resolve path, never a loop-level retry,
so a poison job cannot spin here.

Local slice note: main() wires the loop to CampaignService's in-memory
JobQueue. That queue is the development store; the PostgreSQL store
(migration 0004 semantics) swaps behind the same queue interface later,
and this file does not change.
"""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from research.campaigns import CampaignService

logger = logging.getLogger(__name__)

# Job types this worker claims. "campaign.run" is the C-8 closed-list type
# for executing one frozen campaign end to end.
CAMPAIGN_RUN = "campaign.run"


@dataclass
class WorkerStats:
    succeeded: int = 0
    failed: int = 0
    stale: int = 0  # finishes rejected: the fence was lost to a reconciler
    idle_cycles: int = 0


def run_worker(queue: Any, handler: Callable[[Any], None], *, worker_id: str,
               job_types: Sequence[str] = (CAMPAIGN_RUN,),
               poll_seconds: float = 1.0, lease_seconds: float = 60.0,
               max_idle_cycles: int | None = None,
               now_fn: Callable[[], float] = time.time,
               sleep_fn: Callable[[float], None] = time.sleep,
               reconciler: Callable[[Any], None] | None = None) -> WorkerStats:
    """Run the claim/handle/finish loop until max_idle_cycles empty polls
    (None = run forever). Returns the counters when it exits.

    Expired leases are moved to reconciling by the queue (never blind-
    retried by the loop); when a ``reconciler`` callback is supplied it
    is invoked with each expired job to resolve it (the campaign
    reconciler re-queues a campaign run job that has attempts left —
    see make_campaign_reconciler). Without one, expired jobs stay
    reconciling for an external reconciler, as before."""
    stats = WorkerStats()
    idle = 0
    while True:
        for job in queue.reconcile_expired(now=now_fn()):
            logger.warning("job %s lease expired; moved to reconciling", job.id)
            if reconciler is not None:
                try:
                    reconciler(job)
                except Exception:
                    logger.exception(
                        "job %s: reconciler failed; left reconciling", job.id)
        job = queue.dispatch_next(worker_id, job_types, now=now_fn(),
                                  lease_seconds=lease_seconds)
        if job is None:
            idle += 1
            stats.idle_cycles += 1
            if max_idle_cycles is not None and idle >= max_idle_cycles:
                return stats
            sleep_fn(poll_seconds)
            continue
        idle = 0
        fence = job.fencing_token
        if not queue.heartbeat(job.id, worker_id, fence, now=now_fn(),
                               lease_seconds=lease_seconds):
            stats.stale += 1
            logger.warning("job %s: lease lost before handling; skipped", job.id)
            continue
        try:
            handler(job)
        except Exception:
            logger.exception("job %s handler failed", job.id)
            if queue.finish(job.id, worker_id, fence, "failed", now=now_fn(),
                            error_code="handler_error"):
                stats.failed += 1
            else:
                stats.stale += 1
                logger.warning("job %s: fence lost while failing it", job.id)
            continue
        if queue.finish(job.id, worker_id, fence, "succeeded", now=now_fn()):
            stats.succeeded += 1
        else:
            stats.stale += 1
            logger.warning("job %s: fence lost before finish; "
                           "a reconciler owns it now", job.id)


def _is_run_job(job: Any, campaign_id: UUID) -> bool:
    """Run jobs are enqueued by CampaignService itself with operation
    keys campaign:{id}:run:{n}; anything else naming a campaign is a
    dispatch job produced by an external caller."""
    return job.operation_key.startswith(f"campaign:{campaign_id}:run:")


def make_campaign_reconciler(queue: Any, *,
                             now_fn: Callable[[], float] = time.time
                             ) -> Callable[[Any], None]:
    """The campaign reconciler policy (handbook ch.09 §2): an expired
    campaign.run job is resolved back to queued for a fresh claim while
    it still has attempts left — never blind-retried past its attempt
    limit, and jobs of any other type are failed rather than
    resurrected. Expired jobs the policy cannot resolve stay
    reconciling (resolve() returns False and the loop moves on)."""

    def reconcile(job: Any) -> None:
        if job.job_type == CAMPAIGN_RUN and job.attempt_count < job.max_attempts:
            queue.resolve(job.id, job.fencing_token, "queued", retry_at=now_fn())
        else:
            queue.resolve(job.id, job.fencing_token, "failed")

    return reconcile


def make_campaign_handler(service: CampaignService,
                          ranker: Callable[..., Any] | None = None) -> Callable[[Any], None]:
    """Build the campaign.run handler.

    Two job shapes name a campaign by scope (workspace_id / project_id
    / campaign_id in the payload):

    - The campaign's own run job (enqueued by service.start / resume /
      approval): this loop's claim IS the run claim, so the handler
      executes under it via service.run_campaign(..., job=job) and
      this loop finishes the job with its fence. A campaign left
      ``running`` by a dead worker is recovered by the same call.
    - A dispatch job (any other operation key): the handler drives the
      campaign through the same entry the API start endpoint uses —
      service.start(...) when it is still a draft (queued campaigns
      are not started twice), then service.run_campaign(...), which
      claims and finishes the run job itself. This loop then finishes
      the dispatch job: succeeded when the campaign executed (whatever
      its state — the campaign's own state and event log record the
      outcome), failed only when handling itself raised.

    ranker is passed through to run_campaign; None selects the
    service's default candidate operator over the canonical configuration.
    estimate_micros may ride in the
    payload as the budget admission estimate; settlement itself is
    usage-based (C-5) and no payload value can name an actual.
    """

    def handle(job: Any) -> None:
        payload = job.payload
        campaign_id = UUID(payload["campaign_id"])
        workspace_id = UUID(payload["workspace_id"])
        project_id = UUID(payload["project_id"])
        estimate_micros = int(payload.get("estimate_micros", 0))
        if _is_run_job(job, campaign_id):
            service.run_campaign(
                campaign_id, workspace_id=workspace_id, project_id=project_id,
                ranker=ranker, estimate_micros=estimate_micros, job=job)
            return
        campaign = service.get(campaign_id, workspace_id=workspace_id,
                               project_id=project_id)
        if campaign.status == "draft":
            service.start(campaign_id, workspace_id=workspace_id,
                          project_id=project_id)
        if campaign.status in ("queued", "running"):
            service.run_campaign(
                campaign_id, workspace_id=workspace_id, project_id=project_id,
                ranker=ranker, estimate_micros=estimate_micros)

    return handle


def main() -> None:
    """Run the campaign worker over CampaignService's in-memory queue.

    Jobs arrive as campaign.run entries on service.queue (enqueued by the
    API/CLI side in the assembled slice). Blocks until KeyboardInterrupt.
    """
    service = CampaignService()
    handler = make_campaign_handler(service)
    try:
        run_worker(service.queue, handler, worker_id="campaigns-worker",
                   reconciler=make_campaign_reconciler(service.queue))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
