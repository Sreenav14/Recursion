"""PostgreSQL job operations bound to one workspace and project."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from uuid import UUID

from ..campaigns.jobs import Job
from ..kernel import Scope

if TYPE_CHECKING:
    from psycopg import Connection


_COLUMNS = """id, project_id, operation_key, job_type, payload, priority, max_attempts,
              status, run_after, lease_owner, lease_until, fencing_token, attempt_count,
              last_error_code, workspace_id"""
_STORED_TYPES = {
    "campaign.run": "campaign_run",
    "source.ingest": "source_ingest",
    "knowledge.index": "knowledge_index",
}
_APPLICATION_TYPES = {stored: application for application, stored in _STORED_TYPES.items()}


def _job(row: tuple) -> Job:
    fields = list(row)
    fields[3] = _APPLICATION_TYPES.get(fields[3], fields[3])
    fields[8] = fields[8].timestamp()
    if fields[10] is not None:
        fields[10] = fields[10].timestamp()
    return Job(*fields)


class PostgresJobs:
    """Use database time and the existing fenced lease routines.

    The caller supplies a connection factory using the control role. Each
    transaction sets its own workspace context and includes the project ID.
    """

    def __init__(self, connect: Callable[[], Connection], scope: Scope):
        self._connect = connect
        self._scope = (scope.workspace_id, scope.project_id)

    @contextmanager
    def _transaction(self):
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(self._scope[0]),))
            yield cursor

    def enqueue(self, operation_key: str, job_type: str, payload: Mapping | None = None, *,
                campaign_id: UUID | None = None, attempt_id: UUID | None = None,
                priority: int = 0, max_attempts: int = 3,
                run_after: datetime | None = None) -> Job:
        if run_after is not None and run_after.utcoffset() is None:
            raise ValueError("job scheduling requires an explicit timezone")
        if run_after is None:
            run_after = datetime.fromtimestamp(0, timezone.utc)
        with self._transaction() as cursor:
            return self._enqueue(cursor, operation_key, job_type, payload, campaign_id=campaign_id,
                                 attempt_id=attempt_id, priority=priority, max_attempts=max_attempts,
                                 run_after=run_after)

    def _enqueue(self, cursor, operation_key, job_type, payload, *, campaign_id=None,
                 attempt_id=None, priority=0, max_attempts=3, run_after=None) -> Job:
        cursor.execute("""
            SELECT ar.enqueue_job(%s, %s, %s, %s, %s, %s, %s::jsonb, %s, coalesce(%s, now()), %s)
        """, (*self._scope, campaign_id, attempt_id, _STORED_TYPES.get(job_type, job_type), operation_key,
              json.dumps(dict(payload or {})), priority, run_after, max_attempts))
        return self._get(cursor, cursor.fetchone()[0])

    def _get(self, cursor, job_id: UUID) -> Job:
        cursor.execute(f"""
            SELECT {_COLUMNS} FROM ar.jobs
            WHERE (workspace_id, project_id, id) = (%s, %s, %s)
        """, (*self._scope, job_id))
        row = cursor.fetchone()
        if row is None:
            raise KeyError(job_id)
        return _job(row)

    def get(self, job_id: UUID) -> Job:
        with self._transaction() as cursor:
            return self._get(cursor, job_id)

    def claim(self, owner: str, allowed_types: Sequence[str], *, lease_seconds: int = 60) -> Job | None:
        with self._transaction() as cursor:
            return self._claim(cursor, owner, allowed_types, lease_seconds=lease_seconds)

    def _claim(self, cursor, owner, allowed_types, *, lease_seconds=60):
        cursor.execute(f"SELECT {_COLUMNS} FROM ar.claim_job(%s, %s, %s::text[], %s, %s)",
                       (*self._scope, [_STORED_TYPES.get(name, name) for name in allowed_types],
                        owner, lease_seconds))
        row = cursor.fetchone()
        return _job(row) if row is not None else None

    def heartbeat(self, job_id: UUID, owner: str, fence: int, *, lease_seconds: int = 60) -> bool:
        with self._transaction() as cursor:
            cursor.execute("SELECT ar.heartbeat_job(%s, %s, %s, %s, %s, %s)",
                           (*self._scope, job_id, owner, fence, lease_seconds))
            return cursor.fetchone()[0]

    @contextmanager
    def maintain_lease(self, job, owner, *, lease_seconds):
        """Keep a fenced job alive while it waits on an external operation."""
        from threading import Event, Thread

        stopping, lost = Event(), Event()

        def renew():
            return self.heartbeat(job.id, owner, job.fencing_token, lease_seconds=lease_seconds)

        def keep_alive():
            while not stopping.wait(lease_seconds / 3):
                try:
                    if renew():
                        continue
                except Exception:
                    pass
                lost.set()
                return

        thread = Thread(target=keep_alive, name="recursion-objective-lease", daemon=True)
        thread.start()
        try:
            yield lambda: not lost.is_set() and renew()
        finally:
            stopping.set()
            thread.join(timeout=1)

    def finish(self, job_id: UUID, owner: str, fence: int, outcome: str, *,
               error_code: str | None = None) -> bool:
        with self._transaction() as cursor:
            cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, %s, %s)",
                           (*self._scope, job_id, owner, fence, outcome, error_code))
            return cursor.fetchone()[0]

    def reconcile_expired(self, *, limit: int = 100) -> list[Job]:
        with self._transaction() as cursor:
            cursor.execute(f"SELECT {_COLUMNS} FROM ar.reconcile_expired_jobs(%s, %s, %s)",
                           (*self._scope, limit))
            return [_job(row) for row in cursor.fetchall()]

    def resolve(self, job_id: UUID, fence: int, outcome: str, *, retry_at: datetime | None = None) -> bool:
        if retry_at is not None and retry_at.utcoffset() is None:
            raise ValueError("job scheduling requires an explicit timezone")
        with self._transaction() as cursor:
            cursor.execute("SELECT ar.resolve_job(%s, %s, %s, %s, %s, %s)",
                           (*self._scope, job_id, fence, outcome, retry_at))
            return cursor.fetchone()[0]
