"""Local candidate operator over a frozen corpus. Inputs contain no labels."""

from collections.abc import Mapping
from time import perf_counter

from ..knowledge.embeddings import Embedder, cosine, require_semantic_dimension
from ..knowledge.ingestion import chunk_spans, normalize_text
from .config import CandidateConfig
from .local_word_vectors import SEMANTIC_PROTOCOL_PREFIX
from .opensearch import OpenSearchOperator
from .retrieval import BM25Index


class UnsupportedCandidate(ValueError):
    pass


OPENSEARCH_BM25_PROTOCOL = "opensearch-bm25-v1"


def require_protocol_ranker(protocol: str, backend: str, semantic_profile: str | None = None) -> str:
    if protocol.startswith(SEMANTIC_PROTOCOL_PREFIX) and protocol == semantic_profile:
        return protocol
    expected = {OPENSEARCH_BM25_PROTOCOL: "opensearch-bm25", "bm25-v1": "local-bm25"}
    if expected.get(protocol) != backend:
        raise ValueError("The worker ranker does not match the frozen protocol.")
    return backend


class CandidateRanker:
    """Rank chunks with BM25 or a configured embedder, then return unique documents."""

    backend = "local-bm25"

    def __init__(self, embedder: Embedder | None = None):
        if embedder is not None:
            require_semantic_dimension(embedder)
        self._embedder = embedder

    def validate(self, config: CandidateConfig) -> None:
        if config.retrieval_mode != "bm25" and (
            self._embedder is None or getattr(self._embedder, "test_double", False)
        ):
            raise UnsupportedCandidate(
                f"{config.retrieval_mode} retrieval requires a configured semantic embedder.")
        if config.retrieval_mode == "vector" and config.bm25_b != CandidateConfig().bm25_b:
            raise UnsupportedCandidate("bm25_b is only used by BM25 and hybrid retrieval.")

    def __call__(self, documents: Mapping[str, str], queries: Mapping[str, str],
                 config: CandidateConfig, *, measurements=None) -> dict[str, list[str]]:
        started = perf_counter() if measurements is not None else None
        self.validate(config)
        chunk_docs: list[str] = []
        chunk_texts: list[str] = []
        for document_id, raw in sorted(documents.items()):
            text = normalize_text(raw)
            for start, end in chunk_spans(text, chunk_size=config.chunk_size,
                                          chunk_overlap=config.chunk_overlap):
                chunk_docs.append(document_id)
                chunk_texts.append(text[start:end])

        bm25 = BM25Index(chunk_texts) if config.retrieval_mode != "vector" else None
        embedder = self._embedder if config.retrieval_mode != "bm25" else None
        vectors = [embedder.embed(text) for text in chunk_texts] if embedder is not None else []
        if measurements is not None:
            measurements.update(chunk_count=len(chunk_texts), raw_vector_bytes=sum(len(vector) for vector in vectors) * 4,
                                index_build_elapsed_ms=(perf_counter() - started) * 1000)

        def document_ranking(scores: dict[int, float]) -> list[str]:
            ordered = sorted(scores, key=lambda index: (-scores[index], index))
            return list(dict.fromkeys(chunk_docs[index] for index in ordered))

        rankings = {}
        for query_id, query in queries.items():
            lexical = document_ranking(bm25.scores(query, b=config.bm25_b)) if bm25 else []
            semantic = []
            if embedder is not None and vectors:
                query_vector = embedder.embed(query)
                semantic = document_ranking({
                    index: score for index, vector in enumerate(vectors)
                    if (score := cosine(query_vector, vector)) > 0
                })
            ranking = lexical if bm25 else semantic
            if config.rrf_k is not None:
                fused: dict[str, float] = {}
                for source in (lexical, semantic):
                    for position, document_id in enumerate(source, start=1):
                        fused[document_id] = fused.get(document_id, 0.0) + 1 / (config.rrf_k + position)
                ranking = sorted(fused, key=lambda doc_id: (-fused[doc_id], doc_id))
            rankings[query_id] = ranking[:config.top_k]
        return rankings


class OpenSearchCandidateRanker:
    """Index frozen text chunks without exposing benchmark labels."""

    backend = "opensearch-bm25"

    def __init__(self, operator: OpenSearchOperator, *, embedding=None):
        self.operator = operator
        self._embedding = embedding
        if embedding is not None:
            if getattr(embedding, "test_double", False) or not getattr(embedding, "local_only", False):
                raise UnsupportedCandidate("Campaign vectors require a local-only embedding profile.")
        self.semantic_profile = embedding.profile_id if embedding is not None else None

    def check_ready(self) -> None:
        self.operator.version()

    def validate(self, config: CandidateConfig) -> None:
        if config.retrieval_mode != "bm25" and self._embedding is None:
            raise UnsupportedCandidate("Configure a local-only embedding profile for semantic campaigns.")
        if config.retrieval_mode == "vector" and config.bm25_b != CandidateConfig().bm25_b:
            raise UnsupportedCandidate("BM25 b is unused for vector retrieval.")

    def __call__(self, documents: Mapping[str, str], queries: Mapping[str, str],
                 config: CandidateConfig, *, query_times=None, query_errors=None) -> dict[str, list[str]]:
        self.validate(config)

        def chunks():
            for document_index, (document_id, raw) in enumerate(sorted(documents.items())):
                text = normalize_text(raw)
                for start, end in chunk_spans(text, chunk_size=config.chunk_size,
                                              chunk_overlap=config.chunk_overlap):
                    yield f"{document_index}-{start}", document_id, text[start:end]

        if config.retrieval_mode == "bm25":
            return self.operator.rank_chunks(chunks(), queries, b=config.bm25_b, limit=config.top_k,
                                             **({"query_times": query_times} if query_times is not None else {}),
                                             **({"query_errors": query_errors} if query_errors is not None else {}))
        return self.operator.rank_semantic_chunks(chunks(), queries, b=config.bm25_b, limit=config.top_k,
                                                  embedding=self._embedding, rrf_k=config.rrf_k, query_times=query_times,
                                                  query_errors=query_errors)
