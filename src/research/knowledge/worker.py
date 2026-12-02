"""Knowledge worker: the ingestion job loop plus the findings outbox.

Two loops, one process (the C-8 shape campaigns established in
Slice 0):

1. The ingestion job loop claims scoped jobs from the knowledge
   JobQueue (knowledge/jobs.py, migration-0004 semantics) and handles
   them with the injected application calls: ``source.ingest`` ingests
   a source document into the index; ``knowledge.index`` records a
   finding through the outbox and indexes it. Handling is fenced: a
   lost lease is logged and skipped, a handler exception finishes the
   job as failed, and retry is the queue's reconcile/resolve path —
   never a loop-level retry, so a poison job cannot spin.
2. The findings outbox: on idle cycles the loop drains
   FindingOutbox.process(), indexing pending findings (failed
   experiments included, as negative_result findings) into the scoped
   index. ``run_outbox_processor`` remains as the standalone
   outbox-only loop.

Local slice note: the queue, index and outbox here are the in-memory
stores. The durable stores (ar.outbox_events, the 0004 job tables)
swap behind the same interfaces in a later slice; the loops below do
not change.
"""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from ..kernel.scope import Scope
from .findings import Finding, FindingOutbox
from .ingestion import DEFAULT_CHUNK_OVERLAP, DEFAULT_CHUNK_SIZE, KnowledgeIndex
from .jobs import Job, JobQueue

logger = logging.getLogger(__name__)

# Job types this worker claims (C-8 closed list).
SOURCE_INGEST = "source.ingest"
KNOWLEDGE_INDEX = "knowledge.index"
JOB_TYPES = (SOURCE_INGEST, KNOWLEDGE_INDEX)


def run_outbox_processor(outbox: FindingOutbox, *, poll_seconds: float = 1.0,
                         max_cycles: int | None = None,
                         sleep_fn: Callable[[float], None] = time.sleep) -> int:
    """Poll the outbox, indexing pending findings; returns the total
    number of events applied. max_cycles=None polls until interrupted."""
    applied_total = 0
    cycles = 0
    while True:
        applied_total += outbox.process()
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            return applied_total
        if outbox.pending_count == 0:
            sleep_fn(poll_seconds)


@dataclass
class KnowledgeWorkerStats:
    succeeded: int = 0
    failed: int = 0
    stale: int = 0  # finishes rejected: the fence was lost to a reconciler
    idle_cycles: int = 0
    outbox_applied: int = 0


def _scope(payload: dict) -> Scope:
    return Scope(workspace_id=UUID(payload["workspace_id"]),
                 project_id=UUID(payload["project_id"]))


def make_ingestion_handler(index: KnowledgeIndex,
                           outbox: FindingOutbox) -> Callable[[Job], None]:
    """Build the job handler over one index + outbox pair.

    Payloads are plain (JSON-shaped) dicts, as a durable queue would
    carry them; malformed payloads raise and the loop finishes the job
    as failed — nothing is silently reinterpreted.
    """

    def handle(job: Job) -> None:
        payload = job.payload
        scope = _scope(payload)
        if job.job_type == SOURCE_INGEST:
            index.ingest(scope, payload["document_id"], payload["text"],
                         chunk_size=int(payload.get("chunk_size", DEFAULT_CHUNK_SIZE)),
                         chunk_overlap=int(payload.get("chunk_overlap",
                                                          DEFAULT_CHUNK_OVERLAP)))
        elif job.job_type == KNOWLEDGE_INDEX:
            outbox.record(scope, Finding.from_dict(payload["finding"]))
            outbox.process()
        else:
            raise ValueError(f"unsupported knowledge job type {job.job_type!r}")

    return handle


def run_knowledge_worker(queue: JobQueue, index: KnowledgeIndex, outbox: FindingOutbox,
                         *, worker_id: str,
                         job_types: Sequence[str] = JOB_TYPES,
                         poll_seconds: float = 1.0, lease_seconds: float = 60.0,
                         max_idle_cycles: int | None = None,
                         now_fn: Callable[[], float] = time.time,
                         sleep_fn: Callable[[float], None] = time.sleep
                         ) -> KnowledgeWorkerStats:
    """Run the claim/handle/finish loop until max_idle_cycles empty
    polls (None = run forever). Idle cycles drain the findings outbox,
    so both knowledge loops live in this one process."""
    handler = make_ingestion_handler(index, outbox)
    stats = KnowledgeWorkerStats()
    idle = 0
    while True:
        for job in queue.reconcile_expired(now=now_fn()):
            logger.warning("job %s lease expired; moved to reconciling", job.id)
        job = queue.claim(worker_id, list(job_types), now=now_fn(),
                          lease_seconds=lease_seconds)
        if job is None:
            stats.outbox_applied += outbox.process()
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


def main() -> None:
    """Run the knowledge worker (ingestion jobs + findings outbox)
    until KeyboardInterrupt, over the in-memory stores.

    Jobs arrive as source.ingest / knowledge.index entries on the
    queue (enqueued by the API/CLI side in the assembled slice)."""
    index = KnowledgeIndex()
    outbox = FindingOutbox(index)
    queue = JobQueue()
    try:
        run_knowledge_worker(queue, index, outbox, worker_id="knowledge-worker")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
