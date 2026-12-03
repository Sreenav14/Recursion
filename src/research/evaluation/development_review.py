"""Evaluate draft configurations with access to the development split only."""

import json
from hashlib import sha256
from uuid import uuid4

from ..experiments.candidate import CandidateRanker, require_protocol_ranker
from ..experiments.config import CandidateConfig
from ..kernel import fingerprint
from .metrics import score_rankings
from .private_validation import evaluator_cursor, fetch_encrypted_version, frozen_inputs, read_frozen_inputs
from .protocol_policy import RetrievalConstraints

SAMPLE_SIZE = 25
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_CORPUS_BYTES = 100 * 1024 * 1024


class LostDevelopmentLease(RuntimeError):
    pass


def review_candidates(benchmark, documents, references, candidates, ranker=None, *, sample_seed="development-v1",
                      policy=None, backend=None, renew=None):
    ranker = ranker or CandidateRanker()
    policy = policy or RetrievalConstraints()
    sampled_ids = sorted(benchmark.queries, key=lambda key: (fingerprint([sample_seed, key]), key))[:SAMPLE_SIZE]
    queries = {key: benchmark.queries[key] for key in sampled_ids}
    labels = {key: benchmark.labels[key] for key in queries}
    summaries, examples = [], []
    misses = 0
    for ident, kind, config in candidates:
        if renew is not None:
            renew()
        timings = {} if policy.maximum_p95_query_ms is not None else None
        errors = {} if policy.maximum_query_error_rate is not None else None
        rankings = ranker(documents, queries, CandidateConfig.model_validate(config),
                          **({"query_times": timings} if timings is not None else {}),
                          **({"query_errors": errors} if errors is not None else {}))
        metrics = score_rankings(labels, rankings, document_ids=set(documents))
        if timings is not None and timings.keys() != queries.keys():
            raise ValueError("Development timing evidence is incomplete.")
        sample_is_partial = len(queries) < len(benchmark.queries)
        scoped_policy = policy.model_copy(update={"minimum_queries": None}) if sample_is_partial else policy
        eligibility = scoped_policy.evaluate(metrics.question_count,
                                             list(timings.values()) if timings is not None else None,
                                             failed_queries=len(errors) if errors is not None else None, backend=backend)
        unknown = sample_is_partial and policy.minimum_queries is not None
        eligible = False if any(not item["passed"] for item in eligibility.values()) else None if unknown else True
        misses_for_candidate, examples_for_candidate = _miss_examples(queries, labels, rankings, references)
        summaries.append({"experiment_id": str(ident), "kind": kind, "config": config, "config_sha256": fingerprint(config),
                          "recall_at_10": metrics.recall_at_10, "mrr_at_10": metrics.mrr_at_10,
                          "question_count": metrics.question_count, "eligible": eligible, "constraint_results": eligibility,
                          "minimum_queries_not_measured": unknown, "examples": examples_for_candidate})
        if kind == "baseline":
            misses, examples = misses_for_candidate, examples_for_candidate
    return {"sample_policy": "frozen-hash-sample-v1", "sample_seed": sample_seed,
            "questions_checked": len(queries), "development_questions": len(benchmark.queries),
            "questions_with_misses": misses, "examples": examples, "experiments": summaries}


def _miss_examples(queries, labels, rankings, references):
    misses, examples = 0, []
    for query_id, text in queries.items():
        retrieved = rankings[query_id]
        missing = sorted(labels[query_id] - set(retrieved))
        if not missing:
            continue
        misses += 1
        if len(examples) < 5:
            examples.append({"query_id": query_id, "query": text,
                             "retrieved": [references[ident] for ident in retrieved],
                             "missed": [references[ident] for ident in missing[:10]]})
    return misses, examples


def work_development_review(connection, benchmark_s3, source_s3, scope, *, ranker):
    ids = scope.workspace_id, scope.project_id
    token = uuid4()
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            SELECT campaign_id, revision FROM ar.development_reviews
            WHERE (workspace_id, project_id) = (%s, %s) AND status = 'queued'
                AND (lease_until IS NULL OR lease_until <= clock_timestamp())
            ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
        """, ids)
        job = cursor.fetchone()
        if job is None:
            return False
        campaign, revision = job
        identity = (*ids, campaign, revision)
        cursor.execute("""
            UPDATE ar.development_reviews SET
                status = CASE WHEN attempt_count >= 3 THEN 'failed' ELSE status END,
                claim_token = CASE WHEN attempt_count >= 3 THEN NULL ELSE %s END,
                lease_until = CASE WHEN attempt_count >= 3 THEN NULL ELSE clock_timestamp() + interval '15 minutes' END,
                attempt_count = LEAST(attempt_count + 1, 3)
            WHERE (workspace_id, project_id, campaign_id, revision) = (%s, %s, %s, %s)
            RETURNING status
        """, (token, *identity))
        if cursor.fetchone() == ("failed",):
            return True
    result = None

    def renew():
        with evaluator_cursor(connection, scope) as cursor:
            cursor.execute("""
                UPDATE ar.development_reviews r SET lease_until = clock_timestamp() + interval '15 minutes'
                FROM ar.campaigns c
                WHERE (r.workspace_id, r.project_id, r.campaign_id, r.revision) = (%s, %s, %s, %s)
                    AND (c.workspace_id, c.project_id, c.id) = (r.workspace_id, r.project_id, r.campaign_id)
                    AND c.status = 'draft' AND c.row_version = r.revision AND r.status = 'queued'
                    AND r.claim_token = %s AND r.lease_until > clock_timestamp()
            """, (*identity, token))
            if cursor.rowcount != 1:
                raise LostDevelopmentLease()

    try:
        with evaluator_cursor(connection, scope) as cursor:
            snapshot = _snapshot(cursor, scope, identity, ranker)
        if snapshot is not None:
            result = _evaluate(benchmark_s3, source_s3, snapshot, ranker, renew=renew)
    except LostDevelopmentLease:
        return True
    except ValueError:
        result = None

    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            UPDATE ar.development_reviews r
            SET status = CASE WHEN c.status = 'draft' AND c.row_version = r.revision THEN %s ELSE 'failed' END,
                result = CASE WHEN c.status = 'draft' AND c.row_version = r.revision THEN %s::jsonb END,
                claim_token = NULL, lease_until = NULL
            FROM ar.campaigns c
            WHERE (r.workspace_id, r.project_id, r.campaign_id, r.revision) = (%s, %s, %s, %s)
                AND (c.workspace_id, c.project_id, c.id) = (r.workspace_id, r.project_id, r.campaign_id)
                AND r.status = 'queued' AND r.claim_token = %s AND r.lease_until > clock_timestamp()
        """, ("ready" if result is not None else "failed", json.dumps(result) if result is not None else None,
              *identity, token))
    return True


def _snapshot(cursor, scope, identity, ranker):
    cursor.execute("""
        SELECT s.id, d.corpus_version_id, s.split_sha256, s.query_count, p.operator_version, p.constraints
        FROM ar.campaigns c
        JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
            (c.workspace_id, c.project_id, c.protocol_id)
        JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
            (p.workspace_id, p.project_id, p.dataset_version_id)
        JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id) =
            (d.workspace_id, d.project_id, d.id)
        WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
            AND c.status = 'draft' AND c.row_version = %s AND d.status = 'frozen' AND s.split = 'development'
    """, identity)
    inputs = cursor.fetchone()
    if inputs is None:
        return None
    return _read_metadata(cursor, scope, identity[2], inputs, ranker)


def _read_metadata(cursor, scope, campaign, inputs, ranker):
    split, corpus, digest, count, protocol, constraints = inputs
    require_protocol_ranker(protocol, ranker.backend, getattr(ranker, "semantic_profile", None))
    ref, document_ids = frozen_inputs(cursor, scope, split, corpus, "development")
    cursor.execute("""
        SELECT d.source_id, d.source_version_id, s.name, a.bucket, a.object_key,
               a.object_version, a.sha256, a.size_bytes
        FROM ar.corpus_documents d
        JOIN ar.sources s ON (s.workspace_id, s.project_id, s.id) = (d.workspace_id, d.project_id, d.source_id)
        JOIN ar.source_versions v ON (v.workspace_id, v.project_id, v.id) =
            (d.workspace_id, d.project_id, d.source_version_id)
        JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
            (v.workspace_id, v.project_id, v.parsed_artifact_id)
        WHERE (d.workspace_id, d.project_id, d.corpus_version_id) = (%s, %s, %s)
            AND s.status IN ('active', 'archived') AND v.status = 'ready'
            AND a.bucket = 'ar-sources' AND a.status = 'ready'
        ORDER BY d.source_id
    """, (scope.workspace_id, scope.project_id, corpus))
    refs = cursor.fetchall()
    if ({str(row[0]) for row in refs} != document_ids or not refs
            or any(not 0 < row[-1] <= MAX_DOCUMENT_BYTES for row in refs)
            or sum(row[-1] for row in refs) > MAX_CORPUS_BYTES):
        raise ValueError("The frozen corpus is incomplete or exceeds the evaluator's limit.")
    cursor.execute("""
        SELECT id, kind, configuration FROM ar.experiments
        WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND status = 'validated'
        ORDER BY kind, id
    """, (scope.workspace_id, scope.project_id, campaign))
    return ref, document_ids, digest, count, refs, cursor.fetchall(), protocol, constraints


def _evaluate(benchmark_s3, source_s3, snapshot, ranker, *, renew=None):
    ref, document_ids, digest, count, refs, candidates, protocol, constraints = snapshot
    if renew is not None:
        renew()
    benchmark = read_frozen_inputs(benchmark_s3, ref, document_ids, digest, count)
    documents, references = {}, {}
    for source, version_id, name, bucket, key, version, checksum, size in refs:
        if renew is not None:
            renew()
        obj = fetch_encrypted_version(source_s3, bucket, key, version, size)
        if obj.version != version or len(obj.data) != size or sha256(obj.data).hexdigest() != checksum:
            raise ValueError("Source version failed integrity verification.")
        documents[str(source)] = obj.data.decode("utf-8")
        references[str(source)] = {"document_id": str(source), "source_version_id": str(version_id),
                                   "name": name, "content_sha256": checksum}
    backend = require_protocol_ranker(protocol, ranker.backend, getattr(ranker, "semantic_profile", None))
    review = review_candidates(benchmark, documents, references, candidates, ranker, sample_seed=digest,
                               policy=RetrievalConstraints.model_validate(constraints), backend=backend, renew=renew)
    ids = dict.fromkeys(item["document_id"] for row in review["experiments"] for example in row["examples"]
                        for item in (*example["missed"], *example["retrieved"]))
    excerpts = []
    for ident in list(ids)[:24]:
        ref = references[ident]
        excerpt = documents[ident][:900]
        excerpts.append({"document_id": ident, "source_version_id": ref["source_version_id"],
                         "name": ref["name"][:240], "excerpt": excerpt,
                         "excerpt_sha256": sha256(excerpt.encode()).hexdigest()})
    return {**review, "source_excerpts": excerpts,
            "operator_version": protocol, "retrieval_backend": backend}
