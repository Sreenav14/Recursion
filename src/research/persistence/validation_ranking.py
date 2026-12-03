"""Run frozen BM25 validation and reserved holdout experiments."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import logging
from threading import Event, Thread
from time import monotonic
from urllib.parse import parse_qs, quote, urlsplit
from uuid import UUID, uuid5

from botocore.exceptions import ClientError, ConnectionError as S3ConnectionError, HTTPClientError

from ..evaluation.private_confirmation import store_versioned_json
from ..evaluation.private_validation import fetch_encrypted_version
from ..evaluation.protocol_policy import RetrievalConstraints
from ..experiments.candidate import OpenSearchCandidateRanker
from ..experiments.local_word_vectors import NoVectorSignal
from ..experiments.opensearch import OpenSearchError
from ..experiments.candidate import require_protocol_ranker
from ..experiments.config import CandidateConfig
from ..kernel import Scope
from ..kernel.runtime_build import runtime_build_sha256
from .campaigns import CAMPAIGN_RUN, PostgresCampaignCommands

LEASE_SECONDS = 900
MAX_RANKING_SECONDS = 30 * 60
MAX_CORPUS_BYTES = 100 * 1024 * 1024
MAX_QUERIES_BYTES = 2 * 1024 * 1024
MAX_RANKINGS_BYTES = 8 * 1024 * 1024
logger = logging.getLogger(__name__)


class HoldoutReleasePending(RuntimeError):
    pass


@contextmanager
def _ranking_lease(jobs, job, owner):
    """Renew through separate transactions while remote ranking is running."""
    stopped, lost = Event(), Event()
    deadline = monotonic() + MAX_RANKING_SECONDS

    def renew():
        return jobs.heartbeat(job.id, owner, job.fencing_token, lease_seconds=LEASE_SECONDS)

    def heartbeat():
        while not stopped.wait(min(LEASE_SECONDS / 3, max(0, deadline - monotonic()))):
            try:
                if monotonic() < deadline and renew():
                    continue
            except Exception as error:
                logger.warning("Ranking heartbeat for %s failed (%s).", job.id, type(error).__name__)
            lost.set()
            return

    def active():
        return not lost.is_set() and monotonic() < deadline and renew()

    thread = Thread(target=heartbeat, name="recursion-ranking-heartbeat", daemon=True)
    thread.start()
    try:
        yield active
    finally:
        stopped.set()
        thread.join(timeout=1)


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


def _read_holdout_download(endpoint, row):
    bucket, key, version, checksum, size, url = row
    signed, origin = urlsplit(url), urlsplit(endpoint)
    path = f"/{bucket}/{quote(key, safe='/')}"
    if (bucket != "ar-holdout-queries" or not 0 < size <= MAX_QUERIES_BYTES
            or signed.scheme not in ("http", "https") or (signed.scheme, signed.netloc) != (origin.scheme, origin.netloc)
            or signed.path != path or signed.fragment or signed.username is not None
            or parse_qs(signed.query).get("versionId") != [version]):
        raise ValueError("Confirmation requires an exact released query object.")
    transport = HTTPSConnection if origin.scheme == "https" else HTTPConnection
    connection = transport(origin.hostname, origin.port, timeout=10)
    try:
        connection.request("GET", f"{signed.path}?{signed.query}")
        with connection.getresponse() as response:
            if response.status in (403, 429) or 500 <= response.status <= 599:
                raise HoldoutReleasePending("The exact holdout download is temporarily unavailable.")
            if (response.status != 200 or response.getheader("x-amz-version-id") != version
                    or response.getheader("x-amz-server-side-encryption") != "AES256"):
                raise ValueError("The released query object has invalid version or encryption metadata.")
            content = response.read(size + 1)
    except (OSError, HTTPException):
        raise HoldoutReleasePending("The exact holdout download is temporarily unavailable.") from None
    finally:
        connection.close()
    if len(content) != size or sha256(content).hexdigest() != checksum:
        raise ValueError("The released query object failed integrity verification.")
    return content


def work_validation_ranking(connect, s3, *, scope: Scope, ranker, owner: str, staging=None) -> bool:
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
        with _ranking_lease(commands.jobs, job, owner) as active:
            if not active():
                return True
            queries, documents, configs, backend, policy, prior_engine = _read_inputs(
                commands, s3, campaign, experiment_ids, stage, ranker.backend, getattr(ranker, "semantic_profile", None),
                job=job)
            timed = policy.maximum_p95_query_ms is not None
            track_errors = policy.maximum_query_error_rate is not None
            engine = ranker.operator.version() if timed or isinstance(ranker, OpenSearchCandidateRanker) else None
            if stage == "confirmation" and (timed or prior_engine is not None) and prior_engine != engine:
                raise ValueError("Confirmation requires the original recorded OpenSearch version.")
            artifacts = []
            for experiment in experiment_ids:
                if not active():
                    return True
                timing = {} if timed else None
                errors = {} if track_errors else None
                ranking = ranker(documents, queries, configs[experiment],
                                 **({"query_times": timing} if timed else {}),
                                 **({"query_errors": errors} if track_errors else {}))
                if not active():
                    return True
                if ranking.keys() != queries.keys():
                    raise ValueError("Ranker returned incomplete query results.")
                if timed and timing.keys() != queries.keys():
                    raise ValueError("Ranker returned incomplete query timings.")
                envelope = ({"rankings": ranking, "elapsed_ms": timing, "query_errors": errors,
                             "measurement_policy": "single_pass_query_wall_ms_v1"}
                            if timed or track_errors else ranking)
                body = json.dumps(envelope, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
                if len(body) > MAX_RANKINGS_BYTES:
                    raise ValueError("Validation rankings exceed the evaluator's size limit.")
                digest = sha256(body).hexdigest()
                attempt = uuid5(job.id, str(experiment))
                key = f"{scope.workspace_id}/{scope.project_id}/{campaign}/{stage}/{attempt}/{digest}.json"
                if staging is not None:
                    staging.begin("ar-artifacts", key)
                version = store_versioned_json(s3, "ar-artifacts", key, body)
                if staging is not None:
                    staging.written("ar-artifacts", key, version)
                artifacts.append(RankingArtifact(experiment, attempt, key, version, digest, len(body)))
            if engine is not None and ranker.operator.version() != engine:
                raise ValueError("OpenSearch changed during the measurement batch.")
            if active():
                _register(commands, job, campaign, artifacts, backend, stage, engine=engine, staging=staging)
    except HoldoutReleasePending:
        _defer_ranking(commands, job, "holdout_download_pending")
    except (S3ConnectionError, HTTPClientError, OSError):
        _defer_ranking(commands, job, "ranking_storage_unavailable")
    except (ClientError, OpenSearchError) as error:
        status = (error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
                  if isinstance(error, ClientError) else error.status)
        if status is None or status in (408, 429) or status >= 500:
            _defer_ranking(commands, job, "ranking_backend_unavailable")
        else:
            _fail(commands, job, "ranking_backend_rejected")
    except NoVectorSignal:
        _fail(commands, job, "ranking_no_vector_signal")
    except ValueError:
        _fail(commands, job)
    return True


def _defer_ranking(commands, job, error_code):
    if job.attempt_count >= job.max_attempts:
        _fail(commands, job, error_code)
        return
    scope = commands.scope.workspace_id, commands.scope.project_id
    with commands.jobs._transaction() as cursor:
        cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, 'reconciling', %s)",
                       (*scope, job.id, job.lease_owner, job.fencing_token, error_code))
        if cursor.fetchone() == (True,):
            cursor.execute("SELECT ar.resolve_job(%s, %s, %s, %s, 'queued', %s)",
                           (*scope, job.id, job.fencing_token + 1, datetime.now(timezone.utc) + timedelta(seconds=60)))
            if cursor.fetchone() != (True,):
                raise RuntimeError("Could not schedule the fenced ranking retry.")


def _read_inputs(commands, s3, campaign, experiment_ids, stage, backend, semantic_profile=None, *, job=None):
    scope = commands.scope.workspace_id, commands.scope.project_id
    with commands.jobs._transaction() as cursor:
        cursor.execute("""
            SELECT p.operator_version, p.constraints FROM ar.campaigns c JOIN ar.evaluation_protocols p
                ON (p.workspace_id, p.project_id, p.id) = (c.workspace_id, c.project_id, c.protocol_id)
            WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
        """, (*scope, campaign))
        protocol = cursor.fetchone()
        if protocol is None:
            raise ValueError("The campaign has no registered ranking protocol.")
        resolved = require_protocol_ranker(protocol[0], backend, semantic_profile)
        policy = RetrievalConstraints.model_validate(protocol[1] if len(protocol) > 1 else {})
        original_engine = None
        if stage == "confirmation":
            if job is None:
                raise ValueError("Confirmation requires a fenced ranking job.")
            cursor.execute("SELECT * FROM ar.active_holdout_download(%s, %s, %s, %s, %s, %s)",
                           (*scope, campaign, job.id, job.lease_owner, job.fencing_token))
        else:
            cursor.execute("SELECT * FROM ar.campaign_validation_queries(%s, %s, %s)", (*scope, campaign))
        query_ref = cursor.fetchone()
        if query_ref is None:
            if stage == "confirmation":
                raise HoldoutReleasePending("The evaluator has not released the sealed query object yet.")
            raise ValueError("The campaign has no available frozen queries.")
        corpus, query_count, *query_object = query_ref
        if stage == "confirmation" and query_object[0] != "ar-holdout-queries":
            raise ValueError("Confirmation requires a released query object.")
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
            if cursor.fetchall() != [(resolved,)]:
                raise ValueError("Confirmation requires the same ranking backend as validation.")
            cursor.execute("""
                    SELECT DISTINCT environment->>'opensearch_version' FROM ar.experiment_attempts
                    WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                        AND experiment_id = ANY(%s::uuid[])
                        AND purpose = 'validation' AND status = 'succeeded'
                """, (*scope, campaign, list(experiment_ids)))
            versions = cursor.fetchall()
            if len(versions) != 1 or (policy.maximum_p95_query_ms is not None and not versions[0][0]):
                raise ValueError("The validation pair lacks comparable measurement provenance.")
            original_engine = versions[0][0]
    query_data = (_read_holdout_download(s3.meta.endpoint_url, query_object) if stage == "confirmation"
                  else _read(s3, query_object, MAX_QUERIES_BYTES))
    queries = json.loads(query_data)
    if (not isinstance(queries, dict) or len(queries) != query_count
            or any(not isinstance(text, str) or not text.strip() for text in queries.values())):
        raise ValueError("The frozen query object is invalid.")
    documents = {str(row[0]): _read(s3, row[1:], MAX_CORPUS_BYTES).decode("utf-8") for row in refs}
    return queries, documents, configs, resolved, policy, original_engine


def _register(commands, job, campaign, artifacts, backend, stage, *, engine=None, staging=None):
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
                    purpose, operation_id, attempt_no, provider, environment, status, started_at, finished_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, 'succeeded', now(), now())
            """, (*scope, campaign, item.attempt, item.experiment, stage, item.attempt,
                  2 if stage == "confirmation" else 1, backend,
                  json.dumps({"opensearch_version": engine, "runtime_build_sha256": runtime_build_sha256()})))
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
            if staging is not None:
                staging.registered(cursor, "ar-artifacts", item.key, item.version)
        if stage == "confirmation":
            commands.jobs._enqueue(cursor, f"confirmation:{job.payload['finalization_id']}",
                                  "private_confirmation", {}, campaign_id=campaign)
        cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, 'succeeded', NULL)",
                       (*scope, job.id, job.lease_owner, job.fencing_token))
        if cursor.fetchone() != (True,):
            raise RuntimeError("Ranking job lost its lease before artifact registration.")


def _fail(commands, job, error_code="invalid_ranking_inputs"):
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
        cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, 'failed', %s)",
                       (*scope, job.id, job.lease_owner, job.fencing_token, error_code))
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
