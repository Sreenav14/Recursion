"""Scoped durable-job queue semantics (migration 0004, in-memory).

Every operation is scope-aware: a job carries its workspace and
project, enqueue is idempotent per (workspace, project, operation
key), and a scoped claim returns only that scope's jobs — optionally
narrowed to jobs whose payload matches (the campaign service claims
exactly its own campaign's run job, so no worker can steal another
campaign's work). The trusted local dispatcher has a separate entry point
for picking work across scopes. Fencing, heartbeat and finish semantics mirror
migration 0004.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from threading import Lock
from typing import Literal
from uuid import UUID, uuid4


@dataclass
class Job:
    id: UUID
    project_id: UUID
    operation_key: str
    job_type: str
    payload: dict
    priority: int = 0
    max_attempts: int = 3
    status: Literal["queued", "running", "succeeded", "failed", "cancelled",
                    "reconciling"] = "queued"
    run_after: float = 0.0
    lease_owner: str | None = None
    lease_until: float | None = None
    fencing_token: int = 0
    attempt_count: int = 0
    last_error_code: str | None = None
    workspace_id: UUID | None = None


class JobQueue:
    """Mirrors 0004: enqueue_job / claim_job / heartbeat / finish /
    reconcile_expired_jobs / resolve_job, with an explicit clock."""

    def __init__(self) -> None:
        self._jobs: dict[UUID, Job] = {}
        self._by_key: dict[tuple[UUID, UUID, str], UUID] = {}
        self._lock = Lock()

    def enqueue(self, project_id: UUID, operation_key: str, job_type: str,
                payload: dict | None = None, *, workspace_id: UUID | None = None,
                priority: int = 0, max_attempts: int = 3, run_after: float = 0.0) -> Job:
        if workspace_id is None:
            raise ValueError("jobs require a workspace scope")
        key = (workspace_id, project_id, operation_key)
        with self._lock:
            if key in self._by_key:
                job = self._jobs[self._by_key[key]]
                if (job.job_type, job.payload, job.priority, job.max_attempts) != (
                        job_type, payload or {}, priority, max_attempts):
                    raise ValueError("operation key already belongs to a different job specification")
                return job
            job = Job(uuid4(), project_id, operation_key, job_type, dict(payload or {}),
                      priority, max_attempts, run_after=run_after, workspace_id=workspace_id)
            self._jobs[job.id] = job
            self._by_key[key] = job.id
            return job

    def get(self, job_id: UUID) -> Job:
        return self._jobs[job_id]

    def claim(self, owner: str, allowed_types: Sequence[str], *, now: float,
              lease_seconds: float = 60.0, workspace_id: UUID | None = None,
              project_id: UUID | None = None,
              payload_match: Mapping[str, object] | None = None) -> Job | None:
        """Claim the highest-priority ready job in the supplied scope."""
        if workspace_id is None or project_id is None:
            return None
        return self._claim(owner, allowed_types, now, lease_seconds, workspace_id,
                           project_id, payload_match)

    def dispatch_next(self, owner: str, allowed_types: Sequence[str], *, now: float,
                      lease_seconds: float = 60.0) -> Job | None:
        """Claim across scopes for the trusted in-process dispatcher."""
        return self._claim(owner, allowed_types, now, lease_seconds, None, None, None)

    def _claim(self, owner, allowed_types, now, lease_seconds, workspace_id,
               project_id, payload_match) -> Job | None:
        def in_scope(job: Job) -> bool:
            if workspace_id is not None and job.workspace_id != workspace_id:
                return False
            if project_id is not None and job.project_id != project_id:
                return False
            if payload_match is not None and any(
                    job.payload.get(key) != value for key, value in payload_match.items()):
                return False
            return True

        with self._lock:
            ready = [j for j in self._jobs.values() if j.status == "queued"
                     and j.job_type in allowed_types and j.run_after <= now
                     and j.attempt_count < j.max_attempts and in_scope(j)]
            if not ready:
                return None
            job = min(ready, key=lambda j: (-j.priority, j.run_after, str(j.id)))
            job.status, job.lease_owner = "running", owner
            job.lease_until = now + lease_seconds
            job.fencing_token += 1
            job.attempt_count += 1
            job.last_error_code = None
            return replace(job, payload=dict(job.payload))

    def _leased(self, job_id: UUID, owner: str, fence: int, now: float) -> Job | None:
        job = self._jobs.get(job_id)
        if (job is None or job.status != "running" or job.lease_owner != owner
                or job.fencing_token != fence or job.lease_until is None or job.lease_until <= now):
            return None
        return job

    def heartbeat(self, job_id: UUID, owner: str, fence: int, *, now: float,
                  lease_seconds: float = 60.0) -> bool:
        with self._lock:
            job = self._leased(job_id, owner, fence, now)
            if job is None:
                return False
            job.lease_until = max(job.lease_until, now + lease_seconds)
            return True

    def finish(self, job_id: UUID, owner: str, fence: int, outcome: str, *, now: float,
               error_code: str | None = None) -> bool:
        if (outcome not in ("succeeded", "failed", "cancelled", "reconciling")
                or (outcome == "failed" and error_code is None)
                or (outcome == "succeeded" and error_code is not None)):
            raise ValueError("invalid job completion parameters")
        with self._lock:
            job = self._leased(job_id, owner, fence, now)
            if job is None:
                return False
            job.status, job.lease_owner, job.lease_until = outcome, None, None  # type: ignore[assignment]
            job.last_error_code = error_code
            job.fencing_token += 1
            return True

    def reconcile_expired(self, *, now: float) -> list[Job]:
        with self._lock:
            expired = [j for j in self._jobs.values()
                       if j.status == "running" and j.lease_until is not None and j.lease_until <= now]
            for job in expired:
                job.status, job.lease_owner, job.lease_until = "reconciling", None, None
                job.fencing_token += 1
                job.last_error_code = "lease_expired"
            return expired

    def resolve(self, job_id: UUID, fence: int, outcome: str, *, retry_at: float | None = None) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if (job is None or job.status != "reconciling" or job.fencing_token != fence
                    or outcome not in ("succeeded", "failed", "cancelled", "queued")
                    or (outcome == "queued") != (retry_at is not None)
                    or (outcome == "queued" and job.attempt_count >= job.max_attempts)):
                return False
            job.status = outcome  # type: ignore[assignment]
            if retry_at is not None:
                job.run_after = retry_at
            job.fencing_token += 1
            if outcome == "succeeded":
                job.last_error_code = None
            return True
