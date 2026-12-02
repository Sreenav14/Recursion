"""Run frozen BM25 validation and reserved holdout experiments."""

from dataclasses import dataclass
from hashlib import sha256
import json
from uuid import UUID, uuid5

from ..evaluation.private_confirmation import store_versioned_json
from ..evaluation.private_validation import fetch_encrypted_version
from ..experiments.config import CandidateConfig
from ..kernel import Scope
from .campaigns import CAMPAIGN_RUN, PostgresCampaignCommands

LEASE_SECONDS = 900
MAX_CORPUS_BYTES = 100 * 1024 * 1024
MAX_QUERIES_BYTES = 2 * 1024 * 1024
MAX_RANKINGS_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class RankingArtifact:
    experiment: UUID
    attempt: UUID
    key: str
    version: str
    digest: str
    size: int


def _read(s3, row, maximum):
    bucket, key, version, checksum, size = row
    if not 0 < size <= maximum:
        raise ValueError("Frozen input exceeds the ranking worker's size limit.")
    artifact = fetch_encrypted_version(s3, bucket, key, version, size)
    if artifact.version != version or len(artifact.data) != size or sha256(artifact.data).hexdigest() != checksum:
        raise ValueError("Frozen ranking input failed integrity verification.")
    return artifact.data


def work_validation_ranking(connect, s3, *, scope: Scope, ranker, owner: str) -> bool:
    commands = PostgresCampaignCommands(connect, scope)
    with commands.jobs._transaction() as cursor:
        cursor.execute("SELECT ar.recover_ranking_jobs(%s, %s)", (scope.workspace_id, scope.project_id))
        cursor.execute("SELECT ar.recover_holdout_ranking_jobs(%s, %s)", (scope.workspace_id, scope.project_id))
        cursor.execute("""
            SELECT c.id, j.id, j.fencing_token FROM ar.jobs j JOIN ar.campaigns c
              ON (j.workspace_id, j.project_id, j.campaign_id) = (c.workspace_id, c.project_id, c.id)
            WHERE (j.workspace_id, j.project_id) = (%s, %s)
              AND j.job_type = 'campaign_run' AND j.status = 'reconciling'
              AND j.last_error_code = 'lease_expired' AND j.attempt_count >= j.max_attempts
              AND c.status = 'running'
            FOR UPDATE OF c SKIP LOCKED
        """, (scope.workspace_id, scope.project_id))
        for campaign, job_id, fence in cursor.fetchall():
            cursor.execute("SELECT ar.resolve_job(%s, %s, %s, %s, 'failed', NULL)",
                           (scope.workspace_id, scope.project_id, job_id, fence))
            if cursor.fetchone() == (True,):
                commands._transition(cursor, campaign, "fail", "failed")
    job = commands.jobs.claim(owner, (CAMPAIGN_RUN, "holdout_rank"), lease_seconds=LEASE_SECONDS)
    if job is None:
        return False
    confirmation = job.job_type == "holdout_rank"
    if not confirmation and not commands.begin(job, lease_seconds=LEASE_SECONDS):
        return True
    stage = "confirmation" if confirmation else "validation"
    try:
        campaign = UUID(job.payload["campaign_id"])
        experiment_ids = (UUID(job.payload["baseline_experiment_id"]),
                          *map(UUID, job.payload["candidate_experiment_ids"]))
        queries, documents, configs = _read_inputs(commands, s3, campaign, experiment_ids, stage, ranker.backend)
        artifacts = []
        for experiment in experiment_ids:
            if not commands.jobs.heartbeat(job.id, owner, job.fencing_token, lease_seconds=LEASE_SECONDS):
                return True
            ranking = ranker(documents, queries, configs[experiment])
            if ranking.keys() != queries.keys():
                raise ValueError("Ranker returned incomplete query results.")
            body = json.dumps(ranking, sort_keys=True, separators=(",", ":")).encode()
            if len(body) > MAX_RANKINGS_BYTES:
                raise ValueError("Validation rankings exceed the evaluator's size limit.")
            digest = sha256(body).hexdigest()
            attempt = uuid5(job.id, str(experiment))
            key = f"{scope.workspace_id}/{scope.project_id}/{campaign}/{stage}/{attempt}/{digest}.json"
            version = store_versioned_json(s3, "ar-artifacts", key, body)
            artifacts.append(RankingArtifact(experiment, attempt, key, version, digest, len(body)))
        _register(commands, job, campaign, artifacts, ranker.backend, stage)
    except ValueError:
        _fail(commands, job)
    return True


def _read_inputs(commands, s3, campaign, experiment_ids, stage, backend):
    scope = commands.scope.workspace_id, commands.scope.project_id
    with commands.jobs._transaction() as cursor:
        if stage == "confirmation":
            cursor.execute("SELECT * FROM ar.campaign_holdout_queries(%s, %s, %s)", (*scope, campaign))
        else:
            cursor.execute("SELECT * FROM ar.campaign_validation_queries(%s, %s, %s)", (*scope, campaign))
        query_ref = cursor.fetchone()
        if query_ref is None:
            raise ValueError("The campaign has no available frozen queries.")
        corpus, query_count, *query_object = query_ref
        cursor.execute("""
            SELECT d.source_id, a.bucket, a.object_key, a.object_version, a.sha256, a.size_bytes
            FROM ar.corpus_documents d
            JOIN ar.source_versions s ON (s.workspace_id, s.project_id, s.id) =
                (d.workspace_id, d.project_id, d.source_version_id) AND s.status = 'ready'
            JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
                (s.workspace_id, s.project_id, s.parsed_artifact_id) AND a.status = 'ready'
            WHERE (d.workspace_id, d.project_id, d.corpus_version_id) = (%s, %s, %s)
            ORDER BY d.source_id
        """, (*scope, corpus))
        refs = cursor.fetchall()
        cursor.execute("""
            SELECT count(*) FROM ar.corpus_documents
            WHERE (workspace_id, project_id, corpus_version_id) = (%s, %s, %s)
        """, (*scope, corpus))
        if not refs or cursor.fetchone() != (len(refs),) or sum(row[-1] for row in refs) > MAX_CORPUS_BYTES:
            raise ValueError("The frozen corpus is incomplete or too large.")
        cursor.execute("""
            SELECT id, configuration FROM ar.experiments
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                AND id = ANY(%s::uuid[])
        """, (*scope, campaign, list(experiment_ids)))
        configs = {key: CandidateConfig.model_validate(config) for key, config in cursor.fetchall()}
        if configs.keys() != set(experiment_ids):
            raise ValueError("The queued experiment configurations are missing.")
        if stage == "confirmation":
            cursor.execute("""
                SELECT DISTINCT provider FROM ar.experiment_attempts
                WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                    AND experiment_id = ANY(%s::uuid[])
                    AND purpose = 'validation' AND status = 'succeeded'
            """, (*scope, campaign, list(experiment_ids)))
            if cursor.fetchall() != [(backend,)]:
                raise ValueError("Confirmation requires the same ranking backend as validation.")
    queries = json.loads(_read(s3, query_object, MAX_QUERIES_BYTES))
    if (not isinstance(queries, dict) or len(queries) != query_count
            or any(not isinstance(text, str) or not text.strip() for text in queries.values())):
        raise ValueError("The frozen query object is invalid.")
    documents = {str(row[0]): _read(s3, row[1:], MAX_CORPUS_BYTES).decode("utf-8") for row in refs}
    return queries, documents, configs


def _register(commands, job, campaign, artifacts, backend, stage):
    scope = commands.scope.workspace_id, commands.scope.project_id
    with commands.jobs._transaction() as cursor:
        cursor.execute("""
            SELECT status FROM ar.campaigns WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            FOR UPDATE
        """, (*scope, campaign))
        expected_status = "finalizing" if stage == "confirmation" else "running"
        if cursor.fetchone() != (expected_status,):
            return
        cursor.execute("SELECT ar.heartbeat_job(%s, %s, %s, %s, %s, %s)",
                       (*scope, job.id, job.lease_owner, job.fencing_token, LEASE_SECONDS))
        if cursor.fetchone() != (True,):
            return
        for item in artifacts:
            cursor.execute("""
                INSERT INTO ar.experiment_attempts (workspace_id, project_id, campaign_id, id, experiment_id,
                    purpose, operation_id, attempt_no, provider, status, started_at, finished_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'succeeded', now(), now())
            """, (*scope, campaign, item.attempt, item.experiment, stage, item.attempt,
                  2 if stage == "confirmation" else 1, backend))
            cursor.execute("SET LOCAL ROLE ar_execution")
            cursor.execute("""
                INSERT INTO ar.artifacts (workspace_id, project_id, kind, bucket, object_key,
                    object_version, sha256, size_bytes, media_type, status)
                VALUES (%s, %s, 'rankings', 'ar-artifacts', %s, %s, %s, %s, 'application/json', 'ready')
                RETURNING id
            """, (*scope, item.key, item.version, item.digest, item.size))
            artifact_id = cursor.fetchone()[0]
            cursor.execute("""
                INSERT INTO ar.attempt_artifacts (workspace_id, project_id, campaign_id, attempt_id, artifact_id, kind)
                VALUES (%s, %s, %s, %s, %s, 'rankings')
            """, (*scope, campaign, item.attempt, artifact_id))
            cursor.execute("SET LOCAL ROLE ar_control")
        if stage == "confirmation":
            commands.jobs._enqueue(cursor, f"confirmation:{job.payload['finalization_id']}",
                                  "private_confirmation", {}, campaign_id=campaign)
        cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, 'succeeded', NULL)",
                       (*scope, job.id, job.lease_owner, job.fencing_token))
        if cursor.fetchone() != (True,):
            raise RuntimeError("Ranking job lost its lease before artifact registration.")


def _fail(commands, job):
    scope = commands.scope.workspace_id, commands.scope.project_id
    with commands.jobs._transaction() as cursor:
        cursor.execute("""
            SELECT c.id, c.status FROM ar.campaigns c JOIN ar.jobs j
              ON (j.workspace_id, j.project_id, j.campaign_id) = (c.workspace_id, c.project_id, c.id)
            WHERE (j.workspace_id, j.project_id, j.id) = (%s, %s, %s)
            FOR UPDATE OF c
        """, (*scope, job.id))
        campaign = cursor.fetchone()
        if campaign is None or campaign[1] not in ("running", "finalizing"):
            return
        cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, 'failed', 'invalid_ranking_inputs')",
                       (*scope, job.id, job.lease_owner, job.fencing_token))
        if cursor.fetchone() != (True,):
            return
        if job.job_type == "holdout_rank" and campaign[1] == "finalizing":
            cursor.execute("""
                UPDATE ar.finalizations SET status = 'inconclusive'
                WHERE (workspace_id, project_id, campaign_id, id) = (%s, %s, %s, %s)
                    AND status = 'sealed'
            """, (*scope, campaign[0], UUID(job.payload["finalization_id"])))
        elif campaign[1] == "running":
            commands._transition(cursor, campaign[0], "fail", "failed")
