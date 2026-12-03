"""Run scoped knowledge jobs and publish only under a current fence."""

from datetime import datetime, timezone
from uuid import UUID, uuid5

from ..experiments.local_word_vectors import NoVectorSignal
from ..experiments.opensearch import OpenSearchError
from ..persistence.jobs import PostgresJobs
from .embeddings import EmbeddingError
from .embedding_usage import EmbeddingAdmissionError

JOB_TYPE = "knowledge.index"
LEASE_SECONDS = 300
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_CORPUS_BYTES = 100 * 1024 * 1024


class LeaseLost(RuntimeError):
    pass


def run_knowledge_job(connect, scope, owner, index, catalog, read_text, meter) -> bool:
    jobs = PostgresJobs(connect, scope)
    ids = scope.workspace_id, scope.project_id
    with jobs._transaction() as cursor:
        cursor.execute("SELECT id FROM ar.reconcile_knowledge_jobs(%s, %s)", ids)
        cursor.fetchall()
        cursor.execute("""
            SELECT id, fencing_token, attempt_count, max_attempts FROM ar.jobs
            WHERE (workspace_id, project_id) = (%s, %s)
                AND job_type = 'knowledge_index' AND status = 'reconciling'
            ORDER BY updated_at, id LIMIT 20
        """, ids)
        expired = cursor.fetchall()
    for job_id, fence, count, maximum in expired:
        # The old lease cannot publish. A new attempt owns a different index name.
        index.remove_generation(scope, uuid5(job_id, str(fence - 1)))
        can_retry = count < maximum
        jobs.resolve(job_id, fence, "queued" if can_retry else "failed",
                     retry_at=datetime.now(timezone.utc) if can_retry else None)

    job = jobs.claim(owner, (JOB_TYPE,), lease_seconds=LEASE_SECONDS)
    if job is None:
        return bool(expired)
    corpus_id = UUID(job.payload["corpus_version_id"])
    digest = job.payload["build_sha256"]
    build_id = uuid5(job.id, str(job.fencing_token))

    def renew():
        if not jobs.heartbeat(job.id, owner, job.fencing_token, lease_seconds=LEASE_SECONDS):
            raise LeaseLost

    def documents(refs):
        for source, version, name, *ref in refs:
            renew()
            yield source, version, name, read_text(ref)

    def embed(texts):
        renew()
        return meter.embed(scope, texts, build=digest)

    try:
        if job.payload["settings"] != index.settings:
            jobs.finish(job.id, owner, job.fencing_token, "failed", error_code="embedding_route_changed")
            return True
        with jobs._transaction() as cursor:
            inputs = catalog.knowledge_inputs(cursor, scope, corpus_id)
        if (not inputs or index.build_sha256(corpus_id, inputs[0]) != digest or not inputs[1]
                or any(not 0 < row[-1] <= MAX_DOCUMENT_BYTES for row in inputs[1])
                or sum(row[-1] for row in inputs[1]) > MAX_CORPUS_BYTES):
            jobs.finish(job.id, owner, job.fencing_token, "failed", error_code="corpus_unavailable")
            return True
        count = index.build(scope, build_id, documents(inputs[1]), embed_many=embed if meter is not None else None)
        if not count:
            index.remove_generation(scope, build_id)
            jobs.finish(job.id, owner, job.fencing_token, "failed", error_code="empty_knowledge_index")
            return True
        with jobs._transaction() as cursor:
            cursor.execute("""
                SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s) FOR SHARE
            """, ids)
            active = cursor.fetchone() == ("active",)
            cursor.execute("SELECT ar.heartbeat_job(%s, %s, %s, %s, %s, %s)",
                           (*ids, job.id, owner, job.fencing_token, LEASE_SECONDS))
            if cursor.fetchone() != (True,):
                raise LeaseLost
            published = active and catalog.publish_knowledge_build(cursor, scope, corpus_id, index, build_id, digest, count)
            if published:
                cursor.execute("""
                    UPDATE ar.embedding_operations SET vectors = NULL
                    WHERE (workspace_id, project_id, build_sha256) = (%s, %s, %s)
                        AND settled_tokens IS NOT NULL AND vectors IS NOT NULL
                """, (*ids, digest))
            cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, %s, %s)",
                           (*ids, job.id, owner, job.fencing_token, "succeeded" if published else "failed",
                            None if published else "corpus_unavailable"))
            if cursor.fetchone() != (True,):
                raise LeaseLost
        if not published:
            index.remove_generation(scope, build_id)
    except LeaseLost:
        index.discard(scope, build_id)
    except NoVectorSignal:
        jobs.finish(job.id, owner, job.fencing_token, "failed", error_code="knowledge_source_no_vector_signal")
    except EmbeddingAdmissionError as error:
        if error.retry_at is None or job.attempt_count >= job.max_attempts:
            jobs.finish(job.id, owner, job.fencing_token, "failed", error_code=error.code)
        else:
            with jobs._transaction() as cursor:
                cursor.execute("SELECT ar.finish_job(%s, %s, %s, %s, %s, 'reconciling', %s)",
                               (*ids, job.id, owner, job.fencing_token, error.code))
                if cursor.fetchone() == (True,):
                    cursor.execute("SELECT ar.resolve_job(%s, %s, %s, %s, 'queued', %s)",
                                   (*ids, job.id, job.fencing_token + 1, error.retry_at))
                    if cursor.fetchone() != (True,):
                        raise RuntimeError("Could not schedule the fenced embedding retry.")
    except (EmbeddingError, OpenSearchError, UnicodeError) as error:
        index.discard(scope, build_id)
        code = getattr(error, "code", None) or (
            "index_unavailable" if isinstance(error, OpenSearchError) else "invalid_knowledge_input")
        jobs.finish(job.id, owner, job.fencing_token, "failed", error_code=code)
    return True
