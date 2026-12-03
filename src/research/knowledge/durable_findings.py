"""Deliver findings through PostgreSQL's outbox to an isolated search family."""

from uuid import uuid4

from ..experiments.opensearch import OpenSearchError
from ..persistence.jobs import PostgresJobs


def enqueue_finding(cursor, identity, finding, revision=1):
    cursor.execute("""
        INSERT INTO ar.outbox_events (workspace_id, project_id, campaign_id, event_type, aggregate_id,
            aggregate_version, schema_version, payload, status, run_after, attempt_count)
        VALUES (%s, %s, %s, 'finding.recorded', %s, %s, 1, '{}'::jsonb, 'pending', clock_timestamp(), 0)
        ON CONFLICT DO NOTHING
    """, (*identity, finding, revision))


def deliver_finding(connect, scope, index):
    ids = scope.workspace_id, scope.project_id
    jobs = PostgresJobs(connect, scope)
    owner = str(uuid4())
    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT e.id, f.id, f.campaign_id, f.revision, f.title, f.body, f.kind, f.status
            FROM ar.outbox_events e JOIN ar.research_findings f
                ON (f.workspace_id, f.project_id, f.campaign_id, f.id) =
                    (e.workspace_id, e.project_id, e.campaign_id, e.aggregate_id)
            WHERE (e.workspace_id, e.project_id) = (%s, %s) AND e.event_type = 'finding.recorded'
                AND ((e.status = 'pending' AND e.run_after <= clock_timestamp())
                     OR (e.status = 'publishing' AND e.lease_until <= clock_timestamp()))
            ORDER BY e.run_after, e.id LIMIT 1 FOR UPDATE OF e SKIP LOCKED
        """, ids)
        record = cursor.fetchone()
        if record is None:
            return False
        event, finding, campaign, revision, title, body, kind, status = record
        cursor.execute("""
            UPDATE ar.outbox_events SET
                status = CASE WHEN attempt_count >= 5 THEN 'failed' ELSE 'publishing' END,
                lease_owner = CASE WHEN attempt_count >= 5 THEN NULL ELSE %s END,
                lease_until = CASE WHEN attempt_count >= 5 THEN NULL ELSE clock_timestamp() + interval '2 minutes' END,
                attempt_count = LEAST(attempt_count + 1, 5), fencing_token = fencing_token + 1
            WHERE (workspace_id, project_id, id) = (%s, %s, %s) RETURNING status, fencing_token, attempt_count
        """, (owner, *ids, event))
        claim, fence, attempts = cursor.fetchone()
        if claim == "failed":
            return True
    outcome = "published"
    try:
        index.publish_finding(scope, finding, revision, {
            "campaign_id": str(campaign), "finding_id": str(finding), "title": title, "body": body,
            "kind": kind, "status": status,
        })
    except OpenSearchError as error:
        outcome = "failed" if error.status == 409 or attempts >= 5 else "pending"
    with jobs._transaction() as cursor:
        cursor.execute("""
            UPDATE ar.outbox_events SET status = %s,
                published_at = CASE WHEN %s = 'published' THEN clock_timestamp() END,
                run_after = clock_timestamp() + make_interval(secs => %s),
                lease_owner = NULL, lease_until = NULL
            WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                AND status = 'publishing' AND lease_owner = %s AND fencing_token = %s
                AND lease_until > clock_timestamp()
        """, (outcome, outcome, float(2 ** attempts), *ids, event, owner, fence))
    return True
