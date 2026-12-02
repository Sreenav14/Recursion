"""M4 knowledge: scoped ingestion, embeddings, hybrid retrieval, findings."""

from .embeddings import DIMENSION, EMBEDDING_MODEL, HashEmbedder, cosine, embedding_fingerprint
from .findings import (
    EVALUATION_REQUIRED_KINDS,
    FINDING_EVENT_TYPE,
    KINDS,
    LEGACY_OUTCOMES,
    STATUSES,
    Finding,
    FindingOutbox,
    FindingSource,
    OutboxEvent,
)
from .ingestion import (
    CHUNKER_VERSION,
    Chunk,
    IngestResult,
    KnowledgeIndex,
    Scope,
    chunk_spans,
    normalize_text,
)
from .jobs import Job, JobQueue
from .retrieval import (
    KnowledgeRetrievalSettings,
    SearchHit,
    TestDoubleEmbedderError,
    search_knowledge,
)

__all__ = [
    "CHUNKER_VERSION", "DIMENSION", "EMBEDDING_MODEL", "Chunk",
    "EVALUATION_REQUIRED_KINDS", "FINDING_EVENT_TYPE", "Finding",
    "FindingOutbox", "FindingSource", "HashEmbedder", "IngestResult",
    "Job", "JobQueue", "KINDS", "KnowledgeIndex",
    "KnowledgeRetrievalSettings", "LEGACY_OUTCOMES", "OutboxEvent",
    "STATUSES", "Scope", "SearchHit", "TestDoubleEmbedderError",
    "chunk_spans", "cosine", "embedding_fingerprint", "normalize_text",
    "search_knowledge",
]
