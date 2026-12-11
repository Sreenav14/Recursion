"""Publish immutable computation reports through the existing scoped report worker."""

import json
from uuid import NAMESPACE_URL, uuid5

from ..api.object_storage import ObjectRef, ObjectStorageError, sha256_hex
from ..evaluation.private_confirmation import store_versioned_json
from .jobs import PostgresJobs
from .research_runs import ACTIVE_JOBS, PostgresResearchRuns

BUCKET = "ar-reports"
KIND = "controlled_computation_report"


def _report_id(plan_id):
    return uuid5(NAMESPACE_URL, f"recursion:computation-report:{plan_id}")


def report_object(cursor, scope, plan_id):
    cursor.execute("""
        SELECT bucket, object_key, object_version, sha256, size_bytes
        FROM ar.artifacts
        WHERE (workspace_id, project_id, id, kind, status) = (%s, %s, %s, %s, 'ready')
    """, (scope.workspace_id, scope.project_id, _report_id(plan_id), KIND))
    row = cursor.fetchone()
    if row is None:
        return None
    ref = ObjectRef(*row)
    if ref.bucket != BUCKET or ref.key != _report_key(scope, plan_id, ref.sha256):
        raise ObjectStorageError("The computation report refers to an unexpected object.")
    return ref


def _report_key(scope, plan_id, digest):
    return f"{scope.workspace_id}/{scope.project_id}/{plan_id}/computation-report/{digest}.json"


def computation_report_bytes(run):
    if run is None or run.fixture != "controlled_dedup_v1" or run.control_state == "cancelled":
        return None
    lanes = (run.investigation, run.experiment, run.adaptive_followup, run.confirmation)
    if any(lane and lane.status in ACTIVE_JOBS for lane in lanes):
        return None
    final = run.confirmation or run.adaptive_followup or run.experiment
    terminal = ("confirmed_improvement", "keep_baseline") if run.confirmation else (
        "baseline_mismatch", "no_qualifying_candidate")
    outcome = run.stop_reason or (final.evidence or {}).get("status")
    if run.stop_reason is None and (
        outcome not in terminal or any(lane and lane.status != "succeeded" for lane in lanes[1:])
    ):
        return None
    record = {"plan_id": str(run.plan_id), "plan_sha256": run.plan_sha256, "fixture": run.fixture,
              "outcome": outcome, "work_deadline": run.work_deadline.isoformat() if run.work_deadline else None,
              "investigation": run.investigation.evidence, "development": run.experiment.evidence,
              "adaptive": run.adaptive_followup.evidence if run.adaptive_followup else None,
              "evaluator": run.confirmation.evidence if run.confirmation else None}
    return json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def ready_computation_reports(connect, scope):
    with PostgresJobs(connect, scope)._transaction() as cursor:
        cursor.execute("""
            SELECT r.plan_id
            FROM ar.research_runs r
            JOIN ar.research_intakes i ON (i.workspace_id, i.project_id, i.id) = (r.workspace_id, r.project_id, r.plan_id)
            WHERE (r.workspace_id, r.project_id) = (%s, %s) AND i.plan->>'fixture' = 'controlled_dedup_v1'
                AND r.control_state <> 'cancelled'
                AND (coalesce(r.confirmation_evidence, r.adaptive_evidence, r.experiment_evidence)->>'status' IN
                    ('confirmed_improvement', 'keep_baseline', 'baseline_mismatch', 'no_qualifying_candidate')
                    OR r.admission_stop IS NOT NULL
                    OR EXISTS (SELECT FROM ar.jobs expired
                        WHERE (expired.workspace_id, expired.project_id) = (r.workspace_id, r.project_id)
                          AND expired.id IN (r.investigation_job_id, r.experiment_job_id, r.adaptive_job_id, r.confirmation_job_id)
                          AND expired.last_error_code = 'wall_time_limit'))
                AND NOT EXISTS (SELECT FROM ar.jobs j
                    WHERE (j.workspace_id, j.project_id) = (r.workspace_id, r.project_id)
                        AND j.id IN (r.investigation_job_id, r.experiment_job_id, r.adaptive_job_id, r.confirmation_job_id)
                        AND j.status IN ('queued', 'running', 'reconciling'))
                AND NOT EXISTS (SELECT FROM ar.artifacts a
                    WHERE (a.workspace_id, a.project_id, a.kind) = (r.workspace_id, r.project_id, %s)
                        AND a.metadata->>'research_plan_id' = r.plan_id::text)
            ORDER BY r.plan_id LIMIT 20
        """, (scope.workspace_id, scope.project_id, KIND))
        return [row[0] for row in cursor.fetchall()]


def publish_computation_report(connect, s3, scope, plan_id, staging):
    db = PostgresJobs(connect, scope)
    identity = (scope.workspace_id, scope.project_id, plan_id)
    with db._transaction() as cursor:
        if report_object(cursor, scope, plan_id) is not None:
            return
        content = computation_report_bytes(PostgresResearchRuns._view(cursor, identity))
    if content is None:
        return
    digest = sha256_hex(content)
    key = _report_key(scope, plan_id, digest)
    staging.begin(BUCKET, key)
    version = store_versioned_json(s3, BUCKET, key, content)
    staging.written(BUCKET, key, version)
    with db._transaction() as cursor:
        cursor.execute("SELECT plan_id FROM ar.research_runs WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s) FOR UPDATE",
                       identity)
        if cursor.fetchone() is None or report_object(cursor, scope, plan_id) is not None:
            return
        if computation_report_bytes(PostgresResearchRuns._view(cursor, identity)) != content:
            raise ValueError("Computation evidence changed during report publication.")
        cursor.execute("""
            INSERT INTO ar.artifacts (workspace_id, project_id, id, kind, bucket, object_key, object_version,
                sha256, size_bytes, media_type, status, metadata)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'application/json', 'ready', jsonb_build_object('research_plan_id', %s::text))
        """, (*identity[:2], _report_id(plan_id), KIND, BUCKET, key, version, digest, len(content), plan_id))
        staging.registered(cursor, BUCKET, key, version)
