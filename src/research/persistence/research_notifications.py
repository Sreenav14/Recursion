"""Research initiation is an at-least-once hint over the existing durable queue."""

import json
import logging
from uuid import UUID

from ..kernel import Scope
from .jobs import PostgresJobs


def enqueue_research_initiation(cursor, identity, revision):
    cursor.execute("""
        INSERT INTO ar.outbox_events (workspace_id, project_id, aggregate_id, event_type,
            aggregate_version, schema_version, status, attempt_count)
        VALUES (%s, %s, %s, 'research.initiated', %s, 1, 'pending', 0)
        ON CONFLICT (workspace_id, project_id, event_type, aggregate_id, aggregate_version) DO NOTHING
    """, (*identity, revision))


def publish_research_initiation(connect, scope, owner, publish):
    """Lease, publish with the immutable event ID, then acknowledge under the fence."""
    ids = scope.workspace_id, scope.project_id
    jobs = PostgresJobs(connect, scope)
    with jobs._transaction() as cursor:
        cursor.execute("""
            WITH due AS (
                SELECT id FROM ar.outbox_events
                WHERE (workspace_id, project_id) = (%s, %s) AND event_type = 'research.initiated'
                  AND ((status = 'pending' AND run_after <= clock_timestamp()) OR
                       (status = 'publishing' AND lease_until <= clock_timestamp()))
                ORDER BY run_after, id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE ar.outbox_events e SET
                status = 'publishing', lease_owner = %s, lease_until = clock_timestamp() + interval '30 seconds',
                fencing_token = fencing_token + 1, attempt_count = attempt_count + 1
            FROM due WHERE (e.workspace_id, e.project_id, e.id) = (%s, %s, due.id)
            RETURNING e.id, e.aggregate_id, e.aggregate_version, e.fencing_token, e.attempt_count
        """, (*ids, owner, *ids))
        row = cursor.fetchone()
    if row is None:
        return False
    event, plan, revision, fence, attempts = row
    payload = json.dumps({"version": 1, "event": str(event), "workspace": str(ids[0]),
                          "project": str(ids[1]), "plan": str(plan), "revision": revision}).encode()
    try:
        publish(str(event), payload)
    except Exception:
        outcome = "pending"
    else:
        outcome = "published"
    with jobs._transaction() as cursor:
        cursor.execute("""
            UPDATE ar.outbox_events SET status = %s, lease_owner = NULL, lease_until = NULL,
                run_after = clock_timestamp() + make_interval(secs => %s),
                published_at = CASE WHEN %s = 'published' THEN clock_timestamp() END
            WHERE (workspace_id, project_id, id) = (%s, %s, %s) AND status = 'publishing'
                AND lease_owner = %s AND fencing_token = %s AND lease_until > clock_timestamp()
        """, (outcome, float(2 ** min(attempts, 6)), outcome, *ids, event, owner, fence))
        settled = cursor.rowcount == 1
    if settled and outcome == "published":
        # Link the durable plan/revision to the consumer receipt by event UUID.
        # Emit only after the fenced transaction committed, never its payload.
        print(f"Kafka research publication settled: event={event} plan={plan} revision={revision}", flush=True)
    return True


def poll_research_notifications_once(connect, scopes, owner, publish, receive, stop):
    """A failed project must not starve other projects or incoming wakeups."""
    degraded = False
    try:
        for scope in scopes():
            if stop.is_set():
                return degraded
            try:
                publish_research_initiation(connect, scope, owner, publish)
            except Exception as error:
                degraded = True
                logging.warning("Research notification delivery needs recovery for project %s (%s).",
                                scope.project_id, type(error).__name__)
    except Exception as error:
        degraded = True
        logging.warning("Research notification scope discovery needs recovery (%s).", type(error).__name__)
    if not stop.is_set():
        receive()
    return degraded

def research_notification_scope(key: bytes | None, payload: bytes | None) -> Scope | None:
    """Validate the bounded envelope and return its routing scope."""
    if not key or not payload or len(payload) > 1024:
        return None
    try:
        event = json.loads(payload)
        if (not isinstance(event, dict) or type(event.get("version")) is not int or event["version"] != 1
                or set(event) != {"version", "event", "workspace", "project", "plan", "revision"}
                or type(event["revision"]) is not int or event["revision"] < 1):
            return None
        if str(UUID(event["event"])).encode() != key:
            return None
        UUID(event["plan"])
        return Scope(workspace_id=UUID(event["workspace"]), project_id=UUID(event["project"]))
    except (UnicodeError, ValueError, AttributeError, TypeError):
        return None


def research_notification_workspace(key: bytes | None, payload: bytes | None) -> UUID | None:
    scope = research_notification_scope(key, payload)
    return scope.workspace_id if scope is not None else None


def wake_research_worker(key: bytes, payload: bytes, workspace_id: UUID, wakeup):
    """Treat an event as a coalescing wakeup. Only a scoped DB poll can claim work."""
    if research_notification_workspace(key, payload) != workspace_id:
        return False
    wakeup.set()
    return True
