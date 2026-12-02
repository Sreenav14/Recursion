"""Repository protocols: the SQL semantics of migrations 0001-0007,
stated as Python contracts (TARGET-ARCHITECTURE section 5).

Each protocol below is the contract for one store. The semantics are
the *SQL* semantics: where an in-memory implementation and the
migrations disagree, the protocol follows the migrations, and the
parity suite (tests/integration/test_store_parity.py) pins the
disagreement as a named DEBT test against the double. A divergence
discovered later is a bug in whichever side disagrees with these
docstrings.

The in-memory implementations are test doubles behind these protocols.
The one production implementation is PostgreSQL, in this package, one
module per store beside tasks.py. What those modules will need when
they land (WP-4/WP-5, live gate):

- a psycopg connection factory, injected exactly as
  PostgresResearchTasks already takes ``connect``;
- one transaction per operation with the tenant context set first
  (``SELECT set_config('app.workspace_id', ...)``), because every
  table carries forced RLS keyed on ``ar.workspace_context()``;
- jobs: thin wrappers over the SECURITY DEFINER routines of 0004
  (``ar.enqueue_job`` / ``claim_job`` / ``heartbeat_job`` /
  ``finish_job`` / ``reconcile_expired_jobs`` / ``resolve_job``) -
  EXECUTE is granted to ``ar_control`` only, and no code writes
  ``ar.jobs`` directly;
- evaluations: INSERTs on an ``ar_evaluator`` connection; the 0003
  trigger enforces stage/split and the grants enforce the role, so
  the writer protocol's PermissionError becomes a database denial;
- holdout: an INSERT into ``vault.holdout_consumptions`` inside the
  finalization transaction (a consumption row requires a finalization
  id), with ON CONFLICT (workspace_id, holdout_sha256) DO NOTHING and
  the rowcount as consume()'s boolean;
- outbox: claims are UPDATEs over the lease/fencing columns 0006
  already provides on ``ar.outbox_events``;
- tasks: PostgresResearchTasks is already written; it needs the
  parity battery executed against it in the live gate, nothing else.

Stores with no tables yet (identity, API idempotency) have no protocol
here: there is no SQL contract to state until migration 0008 lands.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

if TYPE_CHECKING:  # contracts only - no runtime import chain
    from ..agents.contracts import ResearchScope, SpecialistFinding, TaskSpec
    from ..campaigns.jobs import Job
    from ..evaluation.metrics import Metrics
    from ..evaluation.records import AttemptRecord, OfficialEvaluation
    from ..kernel.scope import Scope


class TaskStore(Protocol):
    """Specialist research tasks (migration 0005, ar.tasks / ar.agents).

    Signature-identical to agents.store.ResearchTaskStore, the M3
    precedent this package generalizes; the parity suite guards the
    two definitions against drift.
    """

    def load_tasks(self, scope: ResearchScope, run_id: UUID) -> list[TaskSpec]:
        """The accepted plan for (scope, run_id), in operation-key
        order; empty when no plan was registered."""
        ...

    def register_tasks(self, scope: ResearchScope, run_id: UUID, tasks: list[TaskSpec]) -> None:
        """Accept a plan of at most 3 tasks, each scoped exactly to
        ``scope``. Idempotent for the identical plan; a different plan
        for the same run is rejected. Registration requires the
        campaign to be running (0005's adapter checks
        ar.campaigns.status). An empty plan is a no-op."""
        ...

    def claim_task(self, task: TaskSpec) -> SpecialistFinding | None:
        """Replay-safe claim. A pending task moves to running and
        returns None (the caller executes it). An already-succeeded
        task returns its stored finding without re-execution - the
        completed result is immutable (0005's completed_task_identity
        trigger). A running, unknown, or spec-altered task raises
        TaskUnavailable: accepted specs are immutable, so a claim
        whose spec differs from the registered one can never match."""
        ...

    def complete_task(self, task: TaskSpec, finding: SpecialistFinding) -> None:
        """Complete the running claim, storing ``finding`` as the
        task's result. Anything but a running claim raises
        TaskUnavailable."""
        ...


class JobQueue(Protocol):
    """Scoped durable jobs (migration 0004, ar.jobs + ar.*_job routines).

    Every operation is scoped by (workspace_id, project_id): the SQL
    routines take the scope as mandatory parameters and check it
    against the transaction's workspace context. There is no unscoped
    claim in SQL, and claim returns only the given scope's jobs.
    """

    def enqueue(self, workspace_id: UUID, project_id: UUID, operation_key: str,
                job_type: str, payload: Mapping | None = None, *,
                priority: int = 0, max_attempts: int = 3, run_after: float = 0.0) -> Job:
        """Insert a queued job, idempotent per (workspace, project,
        operation_key): re-enqueueing the identical specification
        returns the existing job; the same key with a different
        specification is an error. ``run_after`` is scheduling, not
        identity - it may move during reconciliation."""
        ...

    def claim(self, workspace_id: UUID, project_id: UUID, owner: str,
              allowed_types: Sequence[str], *, now: float,
              lease_seconds: float = 60.0) -> Job | None:
        """Claim the scope's highest-priority ready job: queued, of an
        allowed type, run_after <= now, attempt_count < max_attempts;
        ordered priority DESC, run_after, id (the ready_jobs index).
        Claiming sets status running with a lease, increments the
        fencing token and the attempt count, and clears the last
        error. Returns None when nothing is ready."""
        ...

    def heartbeat(self, job_id: UUID, owner: str, fence: int, *, now: float,
                  lease_seconds: float = 60.0) -> bool:
        """Extend the lease to max(current expiry, now + lease_seconds).
        Only the lease owner with the current fencing token and an
        unexpired lease may heartbeat; anything else returns False."""
        ...

    def finish(self, job_id: UUID, owner: str, fence: int, outcome: str, *,
               now: float, error_code: str | None = None) -> bool:
        """Finish a running job under the same fencing rules as
        heartbeat. Outcomes: succeeded / failed / cancelled /
        reconciling. SQL parameter rule (ar.finish_job): a failed
        finish REQUIRES an error_code and a succeeded finish FORBIDS
        one. Finishing clears the lease and bumps the fencing token,
        so the old holder can never act again."""
        ...

    def reconcile_expired(self, workspace_id: UUID, project_id: UUID, *,
                            now: float, limit: int = 100) -> list[Job]:
        """Move the scope's expired running jobs to reconciling
        (lease cleared, fence bumped, last_error_code lease_expired).
        Expired jobs are never blindly re-queued; a resolve() decision
        is required per job."""
        ...

    def resolve(self, job_id: UUID, fence: int, outcome: str, *,
                retry_at: float | None = None) -> bool:
        """Decide a reconciling job: succeeded / failed / cancelled /
        queued. queued requires a retry_at and attempts remaining;
        every other outcome forbids one. Only the current fencing
        token resolves. Succeeded clears the last error."""
        ...

    def get(self, job_id: UUID) -> Job:
        """The job record, or KeyError when unknown."""
        ...


class EvaluationWriter(Protocol):
    """Official evaluation records (migration 0003, ar.evaluations).

    Append-only: there is no update or delete, in SQL (immutable
    trigger) or here. Only the evaluator role writes.
    """

    def register_attempt(self, attempt: AttemptRecord) -> None:
        """Register the attempt facts later evaluations check against.
        Registering the same scoped attempt id twice is an error."""
        ...

    def register_split(self, workspace_id: UUID, project_id: UUID,
                       split_id: UUID, split: str) -> None:
        """Register a benchmark split (development / validation /
        holdout) under its scope. Re-registration is an error."""
        ...

    def record_evaluation(
        self, *, role: str, workspace_id: UUID, project_id: UUID,
        campaign_id: UUID, experiment_id: UUID, attempt_id: UUID,
        split_id: UUID, stage: str, evaluation_key: str,
        evaluator_build: str, input_sha256: str, passed: bool,
        metrics: Metrics,
    ) -> OfficialEvaluation:
        """Insert one official evaluation. Rules (0003): caller role
        is the evaluator role; the attempt is registered to this
        experiment and succeeded; stage equals the attempt purpose;
        the split is the protocol split for the stage - confirmation
        reads the validation split (SPLIT_FOR_STAGE); at most one
        evaluation per (campaign, attempt, stage); evaluation_key is
        unique per campaign."""
        ...

    def evaluations_for(
        self, workspace_id: UUID, project_id: UUID, campaign_id: UUID,
        experiment_id: UUID,
    ) -> tuple[OfficialEvaluation, ...]:
        """All official evaluations in exactly this scope, in
        insertion order; nothing from any other scope leaks in."""
        ...


class HoldoutConsumptions(Protocol):
    """Sealed-holdout consumption registry (migration 0007,
    vault.holdout_consumptions).

    The SQL table's consumed-once core is UNIQUE (workspace_id,
    holdout_sha256). Each SQL row is additionally bound to a campaign
    and a finalization (finalization_id is NOT NULL); that binding is
    recorded by the campaigns finalization path, and its absence in
    the doubles is pinned as parity debt (seam 5 item 6) - the
    protocol here pins the consumed-once semantics both sides share.
    """

    def consume(self, workspace_id: UUID, digest: str) -> bool:
        """Record the consumption of a holdout digest in a workspace.
        True exactly once per (workspace, digest); False forever
        after. The digest is canonicalized (stripped, lowercased) and
        must be a SHA-256 hex digest; anything else is rejected."""
        ...

    def consumed(self, workspace_id: UUID, digest: str) -> bool:
        """Whether the digest was already consumed in the workspace.
        Never consumes."""
        ...


class OutboxStore(Protocol):
    """Durable outbox (migration 0006, ar.outbox_events).

    Event identity is (workspace_id, project_id, event_type,
    aggregate_id, aggregate_version) - the table's UNIQUE key.
    Content is NOT part of identity: payload columns are protected by
    the outbox_identity trigger, so re-recording an identity with
    different content returns the existing event, never a second one.
    Lifecycle: pending -> publishing -> published, with failed for
    retryable failure; claims carry a lease and a fencing token, and
    ack/fail are fenced - a stale publisher cannot ack.
    """

    def record(self, scope: Scope, event_type: str, aggregate_id: UUID,
               aggregate_version: int, payload: Mapping) -> object:
        """Insert the event as pending, or return the existing event
        when the identity is already recorded."""
        ...

    def claim(self, owner: str, *, now: float, lease_seconds: float = 60.0,
              limit: int = 100) -> Sequence[object]:
        """Claim due pending/failed events: status publishing, lease
        set, fencing token and attempt count incremented."""
        ...

    def ack(self, event_id: object, fence: int, *, now: float) -> bool:
        """Mark a claimed event published. Only the current fence
        acks; a stale or unknown fence returns False."""
        ...

    def fail(self, event_id: object, fence: int, *, now: float,
             run_after: float) -> bool:
        """Mark a claimed event failed, due again at run_after. Only
        the current fence fails an event."""
        ...
