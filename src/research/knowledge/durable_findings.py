"""Deliver findings through PostgreSQL's outbox to an isolated search family."""

from ..persistence.jobs import PostgresJobs


def enqueue_finding(cursor, identity, finding, revision=1):
    cursor.execute("""
        INSERT INTO ar.outbox_events (workspace_id, project_id, campaign_id, event_type, aggregate_id,
            aggregate_version, schema_version, payload, status, run_after)
        VALUES (%s, %s, %s, 'finding.recorded', %s, %s, 1, '{}'::jsonb, 'pending', clock_timestamp())
        ON CONFLICT DO NOTHING
    """, (*identity, finding, revision))


def deliver_finding(connect, scope, index):
    ids = scope.workspace_id, scope.project_id
    with PostgresJobs(connect, scope)._transaction() as cursor:
        cursor.execute("""
            SELECT e.id, f.id, f.campaign_id, f.revision, f.title, f.body, f.kind, f.status
            FROM ar.outbox_events e JOIN ar.research_findings f
                ON (f.workspace_id, f.project_id, f.campaign_id, f.id) =
                    (e.workspace_id, e.project_id, e.campaign_id, e.aggregate_id)
            WHERE (e.workspace_id, e.project_id) = (%s, %s) AND e.event_type = 'finding.recorded'
                AND e.status = 'pending' AND e.run_after <= clock_timestamp()
            ORDER BY e.run_after, e.id LIMIT 1 FOR UPDATE OF e SKIP LOCKED
        """, ids)
        record = cursor.fetchone()
        if record is None:
            return False
        event, finding, campaign, revision, title, body, kind, status = record
        index.publish_finding(scope, finding, revision, {
            "campaign_id": str(campaign), "finding_id": str(finding), "title": title, "body": body,
            "kind": kind, "status": status,
        })
        cursor.execute("""
            UPDATE ar.outbox_events SET status = 'published', published_at = clock_timestamp(),
                attempt_count = attempt_count + 1 WHERE (workspace_id, project_id, id) = (%s, %s, %s)
        """, (*ids, event))
        return True
