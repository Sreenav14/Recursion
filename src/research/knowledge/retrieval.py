"""Scoped hybrid retrieval: BM25-style lexical + vector, fused with RRF.

Scope is part of the query itself: the search only ever looks at chunks
stored under the exact (workspace_id, project_id) scope, so cross-project
and cross-workspace results are denied by construction, not post-filtered.
Raw BM25 and cosine scores are never mixed; hybrid mode fuses the two
rankings with reciprocal rank fusion, score = sum of 1 / (rrf_k + rank),
ranks starting at 1, ties broken by chunk_id.
"""

from dataclasses import dataclass

from ..experiments.retrieval import BM25Index
from ..kernel.fingerprint import fingerprint
from .embeddings import cosine
from .ingestion import Chunk, KnowledgeIndex, Scope

RETRIEVAL_VERSION = "knowledge-hybrid-v1"
_K1 = 1.2
_B = 0.75


class TestDoubleEmbedderError(RuntimeError):
    """Vector/hybrid retrieval was requested over a real corpus whose
    only embedder is the labelled hash test double. Raised instead of
    silently presenting hash collisions as semantic relevance."""


@dataclass(frozen=True)
class KnowledgeRetrievalSettings:
    retrieval_mode: str = "hybrid"
    top_k: int = 10
    rrf_k: int | None = 60

    def __post_init__(self) -> None:
        if self.retrieval_mode not in ("bm25", "vector", "hybrid"):
            raise ValueError("retrieval_mode must be 'bm25', 'vector' or 'hybrid'")
        if type(self.top_k) is not int or not 1 <= self.top_k <= 100:
            raise ValueError("top_k must be an integer between 1 and 100")
        if self.rrf_k is not None and (type(self.rrf_k) is not int or self.rrf_k <= 0):
            raise ValueError("rrf_k must be a positive integer or None")
        if self.retrieval_mode == "hybrid" and self.rrf_k is None:
            raise ValueError("hybrid retrieval requires rrf_k")

    def fingerprint(self) -> str:
        return fingerprint({
            "operator": RETRIEVAL_VERSION, "retrieval_mode": self.retrieval_mode,
            "top_k": self.top_k, "rrf_k": self.rrf_k, "k1": _K1, "b": _B,
        })


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    document_id: str
    version_id: str
    kind: str
    score: float
    text: str


def reciprocal_rank_scores(rankings, constant):
    scores = {}
    for ranking in rankings:
        for position, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (constant + position)
    return scores


def _bm25_ranking(chunks: list[Chunk], query: str) -> list[tuple[Chunk, float]]:
    scores = BM25Index([chunk.text for chunk in chunks]).scores(query, b=_B, k1=_K1)
    return [(chunks[index], scores[index]) for index in
            sorted(scores, key=lambda index: (-scores[index], chunks[index].chunk_id))]


def _vector_ranking(index: KnowledgeIndex, chunks: list[Chunk],
                    query: str) -> list[tuple[Chunk, float]]:
    query_vector = index.embedder.embed(query)
    scored = []
    for chunk in chunks:
        score = cosine(query_vector, chunk.embedding)
        if score > 0:
            scored.append((-score, chunk.chunk_id, chunk))
    return [(chunk, -neg_score) for neg_score, _, chunk in sorted(scored)]


def search_knowledge(index: KnowledgeIndex, scope: Scope, query: str,
                     config: KnowledgeRetrievalSettings | None = None) -> list[SearchHit]:
    config = config or KnowledgeRetrievalSettings()
    if (config.retrieval_mode in ("vector", "hybrid")
            and index.embedder_is_test_double and not index.test_corpus):
        raise TestDoubleEmbedderError(
            f"{config.retrieval_mode} retrieval over a real corpus requires a "
            f"real embedder; this index is backed by the hash test double "
            f"({index.embedder.model_version}), which is labelled for tests "
            "and fixtures only. Configure a real embedder, mark the corpus "
            "as a test corpus, or use bm25 mode.")
    if not isinstance(query, str) or not query.strip():
        return []
    chunks = index.active_chunks(scope)
    if not chunks:
        return []
    if config.retrieval_mode == "bm25":
        return [SearchHit(chunk.chunk_id, chunk.document_id, chunk.version_id,
                          chunk.kind, score, chunk.text)
                for chunk, score in _bm25_ranking(chunks, query)[:config.top_k]]
    if config.retrieval_mode == "vector":
        return [SearchHit(chunk.chunk_id, chunk.document_id, chunk.version_id,
                          chunk.kind, score, chunk.text)
                for chunk, score in _vector_ranking(index, chunks, query)[:config.top_k]]
    rankings = (_bm25_ranking(chunks, query), _vector_ranking(index, chunks, query))
    scores = reciprocal_rank_scores(([chunk.chunk_id for chunk, _ in row] for row in rankings), config.rrf_k)
    ordered = sorted(((chunk, scores[chunk.chunk_id]) for chunk in chunks if chunk.chunk_id in scores),
                     key=lambda item: (-item[1], item[0].chunk_id))
    return [SearchHit(chunk.chunk_id, chunk.document_id, chunk.version_id,
                      chunk.kind, score, chunk.text)
            for chunk, score in ordered[:config.top_k]]
