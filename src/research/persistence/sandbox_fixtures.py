"""Durable admission, fencing and recovery for local trusted sandbox attempts."""

from contextlib import contextmanager
from dataclasses import dataclass
import json
from uuid import UUID


_SLOT_LOCK = int.from_bytes(b"RCRSBOX1", "big")


@dataclass(frozen=True)
class Lease:
    id: UUID
    fence: int
    recovering: bool


class SandboxFixtures:
    def __init__(self, connect):
        self._connect = connect

    @contextmanager
    def _cursor(self):
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_execution")
            yield cursor

    def enqueue(self, workspace, project, plan, attempt):
        with self._cursor() as cursor:
            cursor.execute("""
                INSERT INTO ar.sandbox_fixture_attempts (workspace_id, project_id, plan_id, id)
                SELECT %s, %s, %s, %s WHERE ar.sandbox_scope_active(%s, %s)
                ON CONFLICT (id) DO NOTHING RETURNING id
            """, (workspace, project, plan, attempt, workspace, project))
            if cursor.fetchone() is not None:
                return
            cursor.execute("SELECT ar.sandbox_scope_active(%s, %s)", (workspace, project))
            if cursor.fetchone() != (True,):
                raise ValueError("Sandbox fixture needs an active workspace and project")
            cursor.execute("SELECT workspace_id, project_id, plan_id FROM ar.sandbox_fixture_attempts WHERE id = %s", (attempt,))
            if cursor.fetchone() != (workspace, project, plan):
                raise ValueError("Attempt identity belongs to a different research run")

    def cancel(self, attempt):
        with self._cursor() as cursor:
            cursor.execute("""
                UPDATE ar.sandbox_fixture_attempts SET cancel_requested = true,
                    status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
                    updated_at = clock_timestamp()
                WHERE id = %s AND status IN ('queued', 'running', 'reconciling')
            """, (attempt,))
            return cursor.rowcount == 1

    def claim(self, slots, *, resources_available, attempt_id=None):
        if not 1 <= slots <= 4:
            raise ValueError("Sandbox concurrency must be between 1 and 4")
        with self._cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", (_SLOT_LOCK,))
            cursor.execute("""
                SELECT id FROM ar.sandbox_fixture_attempts
                WHERE status IN ('running', 'reconciling') AND lease_until <= clock_timestamp()
                    AND (%s::uuid IS NULL OR id = %s)
                ORDER BY lease_until, id LIMIT 1 FOR UPDATE SKIP LOCKED
            """, (attempt_id, attempt_id))
            row = cursor.fetchone()
            recovering = row is not None
            if not recovering and resources_available:
                cursor.execute("""
                    SELECT id FROM ar.sandbox_fixture_attempts WHERE status = 'queued'
                    AND (%s::uuid IS NULL OR id = %s) AND ar.sandbox_scope_active(workspace_id, project_id) AND (
                        SELECT count(*) FROM ar.sandbox_fixture_attempts WHERE status IN ('running', 'reconciling')
                    ) < %s ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
                """, (attempt_id, attempt_id, slots))
                row = cursor.fetchone()
            if row is None:
                return None
            cursor.execute("""
                UPDATE ar.sandbox_fixture_attempts SET status = %s, fence = fence + 1,
                    lease_until = clock_timestamp() + interval '90 seconds', updated_at = clock_timestamp()
                WHERE id = %s RETURNING id, fence
            """, ("reconciling" if recovering else "running", row[0]))
            return Lease(*cursor.fetchone(), recovering)

    def active(self, lease):
        with self._cursor() as cursor:
            cursor.execute("""
                SELECT 1 FROM ar.sandbox_fixture_attempts WHERE id = %s AND fence = %s AND status = 'running'
                    AND lease_until > clock_timestamp() AND NOT cancel_requested
                    AND ar.sandbox_scope_active(workspace_id, project_id)
            """, (lease.id, lease.fence))
            return cursor.fetchone() is not None

    def finish(self, lease, *, receipt=None, error=None):
        receipt = json.dumps(receipt) if receipt is not None else None
        with self._cursor() as cursor:
            cursor.execute("""
                WITH current_attempt AS MATERIALIZED (
                    SELECT id, cancel_requested OR NOT ar.sandbox_scope_active(workspace_id, project_id) AS cancelled
                    FROM ar.sandbox_fixture_attempts WHERE id = %s AND fence = %s AND status = %s
                        AND lease_until > clock_timestamp() FOR UPDATE
                )
                UPDATE ar.sandbox_fixture_attempts AS attempt SET
                    status = CASE WHEN current_attempt.cancelled THEN 'cancelled' WHEN %s::jsonb IS NOT NULL THEN 'succeeded' ELSE 'failed' END,
                    receipt = CASE WHEN current_attempt.cancelled THEN NULL ELSE %s::jsonb END,
                    error_code = CASE WHEN current_attempt.cancelled THEN NULL ELSE %s END,
                    lease_until = NULL, updated_at = clock_timestamp()
                FROM current_attempt WHERE attempt.id = current_attempt.id AND attempt.lease_until > clock_timestamp()
            """, (lease.id, lease.fence, "reconciling" if lease.recovering else "running", receipt, receipt, error))
            return cursor.rowcount == 1


def read_sandbox_fixtures(cursor, identity):
    # Rolling upgrades keep existing run reads available until the owner applies 0069.
    cursor.execute("""SELECT to_regclass('ar.sandbox_fixture_attempts') IS NOT NULL,
                             to_regclass('ar.sandbox_fixture_verifications') IS NOT NULL""")
    attempts, verifications = cursor.fetchone()
    if not attempts:
        return []
    verdict = "v.passed" if verifications else "NULL"
    join = ("LEFT JOIN ar.sandbox_fixture_verifications v ON (a.workspace_id, a.project_id, a.plan_id, a.id, a.fence)"
            " = (v.workspace_id, v.project_id, v.plan_id, v.attempt_id, v.fence)") if verifications else ""
    cursor.execute(f"""
        SELECT a.id, a.status, a.created_at, a.updated_at, a.error_code, a.receipt, {verdict}
        FROM ar.sandbox_fixture_attempts a {join} WHERE (a.workspace_id, a.project_id, a.plan_id) = (%s, %s, %s)
        ORDER BY a.created_at DESC, a.id LIMIT 50
    """, identity)
    from ..kernel.research_contracts import ResearchSandboxAttempt

    return [ResearchSandboxAttempt(id=id_, status=status, created_at=created_at, updated_at=updated_at,
            error_code=error, receipt=receipt, independently_verified=verified)
            for id_, status, created_at, updated_at, error, receipt, verified in cursor.fetchall()]
