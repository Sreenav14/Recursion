"""Measure retrieval configurations against fixed public judgments."""

from dataclasses import asdict
from statistics import median
from time import perf_counter

from ..experiments.candidate import CandidateRanker
from ..experiments.config import CandidateConfig
from ..kernel import fingerprint
from .metrics import score_rankings


def run_retrieval_study(fixture, *, embedder=None, repeats=1):
    if not 1 <= repeats <= 5:
        raise ValueError("Use between one and five repetitions.")
    documents, queries, relevance = (fixture.get(name) for name in ("documents", "questions", "relevance"))
    if (not isinstance(documents, dict) or not documents or not isinstance(queries, dict) or not queries
            or not isinstance(relevance, dict) or relevance.keys() != queries.keys()
            or any(not isinstance(value, str) or not value.strip() for value in (*documents.values(), *queries.values()))
            or any(not isinstance(ids, list) or any(not isinstance(item, str) for item in ids)
                   for ids in relevance.values())):
        raise ValueError("Supply documents, questions and document-level relevance judgments.")
    labels = {key: set(relevant) for key, relevant in relevance.items() if relevant}
    if not labels or any(not relevant <= documents.keys() for relevant in labels.values()):
        raise ValueError("Relevance judgments contain unknown documents.")
    unanswerable = set(queries).difference(labels)
    ranker = CandidateRanker(embedder)
    modes = ("bm25", "vector", "hybrid") if embedder else ("bm25",)
    rows = []
    for mode in modes:
        for chunk_size in (256, 512, 1024):
            config = CandidateConfig(retrieval_mode=mode, chunk_size=chunk_size, chunk_overlap=chunk_size // 8,
                                     rrf_k=60 if mode == "hybrid" else None)
            elapsed, indexing = [], []
            spend_before = embedder.cost_micros if embedder else 0
            calls_before = embedder.calls if embedder else 0
            for _ in range(repeats):
                started = perf_counter()
                measurements = {}
                rankings = ranker(documents, queries, config, measurements=measurements)
                elapsed.append((perf_counter() - started) * 1000)
                indexing.append(measurements["index_build_elapsed_ms"])
            metrics = score_rankings(labels, {key: rankings[key] for key in labels}, document_ids=documents.keys())
            rows.append({
                "configuration": config.model_dump(mode="json"), "configuration_sha256": config.fingerprint(),
                "metrics": asdict(metrics), "median_elapsed_ms": round(median(elapsed), 3),
                "measurement": "ranking_including_index_and_embeddings",
                "median_index_build_ms": round(median(indexing), 3),
                "chunk_count": measurements["chunk_count"], "raw_vector_bytes": measurements["raw_vector_bytes"],
                "unique_document_coverage": len({doc for ranking in rankings.values() for doc in ranking}) / len(documents),
                "unanswerable_queries_with_hits": sum(bool(rankings[key]) for key in unanswerable),
                "embedding_calls": embedder.calls - calls_before if embedder else 0,
                "embedding_cost_micros": str(embedder.cost_micros - spend_before if embedder else 0),
                "rankings_sha256": fingerprint(rankings),
            })
    return {
        "schema_version": 1, "inputs_sha256": fingerprint([documents, queries, relevance]),
        "document_count": len(documents), "question_count": len(queries),
        "unanswerable_question_count": len(unanswerable), "repetitions": repeats,
        "embedding_model": embedder.model_version if embedder else None, "runs": rows,
    }
