"""Evaluate draft configurations with access to the development split only."""

import json
from hashlib import sha256
from itertools import islice

from ..experiments.candidate import CandidateRanker
from ..experiments.config import CandidateConfig
from .metrics import score_rankings
from .private_validation import evaluator_cursor, fetch_encrypted_version, frozen_inputs, read_frozen_inputs

SAMPLE_SIZE = 25
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_CORPUS_BYTES = 100 * 1024 * 1024


def review_candidates(benchmark, documents, references, candidates, ranker=None):
    ranker = ranker or CandidateRanker()
    queries = dict(islice(sorted(benchmark.queries.items()), SAMPLE_SIZE))
    labels = {key: benchmark.labels[key] for key in queries}
    summaries, examples = [], []
    misses = 0
    for ident, kind, config in candidates:
        rankings = ranker(documents, queries, CandidateConfig.model_validate(config))
        metrics = score_rankings(labels, rankings, document_ids=set(documents))
        summaries.append({"experiment_id": str(ident), "kind": kind, "config": config,
                          "recall_at_10": metrics.recall_at_10, "mrr_at_10": metrics.mrr_at_10,
                          "question_count": metrics.question_count})
        if kind == "baseline":
            for query_id, text in queries.items():
                retrieved = rankings[query_id]
                missing = sorted(labels[query_id] - set(retrieved))
                if missing:
                    misses += 1
                    if len(examples) < 5:
                        examples.append({"query_id": query_id, "query": text,
                                         "retrieved": [references[ident] for ident in retrieved],
                                         "missed": [references[ident] for ident in missing[:10]]})
    return {"questions_checked": len(queries), "development_questions": len(benchmark.queries),
            "questions_with_misses": misses, "examples": examples, "experiments": summaries}


def work_development_review(connection, benchmark_s3, source_s3, scope):
    ids = scope.workspace_id, scope.project_id
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            SELECT campaign_id, revision FROM ar.development_reviews
            WHERE (workspace_id, project_id) = (%s, %s) AND status = 'queued'
            ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
        """, ids)
        job = cursor.fetchone()
        if job is None:
            return False
        campaign, revision = job
        cursor.execute("""
            SELECT s.id, d.corpus_version_id, s.split_sha256, s.query_count
            FROM ar.campaigns c
            JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                (c.workspace_id, c.project_id, c.protocol_id)
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
                (p.workspace_id, p.project_id, p.dataset_version_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id) =
                (d.workspace_id, d.project_id, d.id)
            WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
                AND c.status = 'draft' AND c.row_version = %s AND d.status = 'frozen' AND s.split = 'development'
        """, (*ids, campaign, revision))
        inputs = cursor.fetchone()
        result = None
        if inputs:
            try:
                result = _evaluate(cursor, scope, benchmark_s3, source_s3, campaign, inputs)
            except ValueError:
                pass
        cursor.execute("""
            UPDATE ar.development_reviews SET status = %s, result = %s::jsonb
            WHERE (workspace_id, project_id, campaign_id, revision) = (%s, %s, %s, %s)
        """, ("ready" if result is not None else "failed", json.dumps(result) if result is not None else None,
              *ids, campaign, revision))
        return True


def _evaluate(cursor, scope, benchmark_s3, source_s3, campaign, inputs):
    split, corpus, digest, count = inputs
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
    candidates = cursor.fetchall()
    benchmark = read_frozen_inputs(benchmark_s3, ref, document_ids, digest, count)
    documents, references = {}, {}
    for source, version_id, name, bucket, key, version, checksum, size in refs:
        obj = fetch_encrypted_version(source_s3, bucket, key, version, size)
        if obj.version != version or len(obj.data) != size or sha256(obj.data).hexdigest() != checksum:
            raise ValueError("Source version failed integrity verification.")
        documents[str(source)] = obj.data.decode("utf-8")
        references[str(source)] = {"document_id": str(source), "source_version_id": str(version_id),
                                   "name": name, "content_sha256": checksum}
    return review_candidates(benchmark, documents, references, candidates)
