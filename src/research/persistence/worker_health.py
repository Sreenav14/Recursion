"""Expose the last bounded poll and capability state for a project worker."""

from time import monotonic
from signal import SIGTERM, signal
from threading import Event


CAPABILITIES = ("ranking", "research", "knowledge", "evaluation", "import", "reports")


def worker_stop_event():
    stop = Event()
    signal(SIGTERM, lambda _signal, _frame: stop.set())
    return stop


class WorkerHealth:
    def __init__(self, transaction, scope, capability):
        self._transaction = transaction
        self._identity = scope.workspace_id, scope.project_id, capability
        self._last_write = float("-inf")
        self._state = None

    def record(self, state):
        self.record_capabilities(state)

    def record_capabilities(self, state, *additional):
        now = monotonic()
        if (state, additional) == self._state and now - self._last_write < 10:
            return
        with self._transaction() as cursor:
            cursor.execute("""
                INSERT INTO ar.worker_health AS health
                    (workspace_id, project_id, capability, state, checked_at, expires_at, last_ready_at)
                SELECT %s, %s, capability, %s, stamp, stamp + make_interval(secs => %s),
                    CASE WHEN %s = 'ready' THEN stamp END
                FROM (SELECT clock_timestamp() AS stamp) validated
                CROSS JOIN unnest(%s::text[]) AS capabilities(capability)
                ON CONFLICT (workspace_id, project_id, capability) DO UPDATE
                SET state = excluded.state, checked_at = excluded.checked_at, expires_at = excluded.expires_at,
                    last_ready_at = coalesce(excluded.last_ready_at, health.last_ready_at)
                WHERE excluded.checked_at >= health.checked_at
            """, (*self._identity[:2], state, 1800 if state == "busy" else 45, state,
                  list(dict.fromkeys((self._identity[2], *additional)))))
        self._state = (state, additional)
        self._last_write = now


def read_worker_health(cursor, scope):
    cursor.execute("""
        SELECT capability, CASE WHEN expires_at <= clock_timestamp() THEN 'stale' ELSE state END,
            checked_at, last_ready_at
        FROM ar.worker_health WHERE (workspace_id, project_id) = (%s, %s)
    """, (scope.workspace_id, scope.project_id))
    observed = {kind: (state, checked, ready) for kind, state, checked, ready in cursor.fetchall()}
    ids = scope.workspace_id, scope.project_id
    cursor.execute("""
        SELECT capability, count(*), min(created_at) FROM (
            SELECT CASE WHEN job_type IN ('holdout_rank', 'campaign_run') THEN 'ranking'
                        WHEN job_type = 'private_confirmation' THEN 'evaluation' ELSE 'knowledge' END AS capability,
                   created_at
            FROM ar.jobs WHERE (workspace_id, project_id) = (%s, %s)
                AND job_type IN ('holdout_rank', 'campaign_run', 'private_confirmation', 'knowledge_index')
                AND status IN ('queued', 'running', 'reconciling')
            UNION ALL
            SELECT 'research', created_at FROM ar.draft_research WHERE (workspace_id, project_id) = (%s, %s)
                AND status IN ('running', 'paused')
            UNION ALL
            SELECT 'evaluation', created_at FROM ar.development_reviews WHERE (workspace_id, project_id) = (%s, %s)
                AND status = 'queued'
            UNION ALL
            SELECT 'import', created_at FROM ar.benchmark_imports WHERE (workspace_id, project_id) = (%s, %s)
                AND status = 'queued'
            UNION ALL
            SELECT 'reports', updated_at FROM ar.campaigns WHERE (workspace_id, project_id) = (%s, %s)
                AND status = 'finalizing'
        ) queue GROUP BY capability
    """, (*ids, *ids, *ids, *ids, *ids))
    backlog = {kind: (count, oldest) for kind, count, oldest in cursor.fetchall()}
    return [dict(zip(("capability", "state", "checked_at", "last_ready_at", "pending", "oldest_pending_at"),
                     (kind, *observed.get(kind, ("unavailable", None, None)), *backlog.get(kind, (0, None)))))
            for kind in CAPABILITIES]
