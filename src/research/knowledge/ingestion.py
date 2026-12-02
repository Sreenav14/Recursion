"""Scoped ingestion: approved text/Markdown -> versioned deterministic chunks.

A source version is identified by the hash of its normalized content plus
the chunker identity, so re-ingesting unchanged content is idempotent and
changed content creates a new version. The previous version is retained
and marked stale; stale chunks are never returned by retrieval.
Chunk IDs follow the data architecture: SHA256 over the canonical source
version, splitter version/config, offsets and normalized chunk text hash.
Offsets are Unicode codepoint positions in the normalized text.
"""

import hashlib
from dataclasses import dataclass

from ..kernel.fingerprint import fingerprint
from ..kernel.scope import Scope
from .embeddings import Embedder, HashEmbedder, require_semantic_dimension

CHUNKER_VERSION = "structure-chunker-v1"
DEFAULT_CHUNK_SIZE = 800
DEFAULT_CHUNK_OVERLAP = 100


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    document_id: str
    version_id: str
    kind: str  # "source" or "finding"
    ordinal: int
    start: int
    end: int
    text: str
    content_hash: str
    embedding: tuple[float, ...]


@dataclass(frozen=True)
class IngestResult:
    version_id: str
    content_hash: str
    chunk_ids: tuple[str, ...]
    created: bool
    stale_version_id: str | None


@dataclass
class _Version:
    version_id: str
    scope: Scope
    document_id: str
    content_hash: str
    status: str  # "ready" or "stale"
    chunks: list[Chunk]


def normalize_text(text: str) -> str:
    if not isinstance(text, str):
        raise ValueError("document text must be a string")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _paragraph_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    start = None
    end = None
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped:
            if start is None:
                start = offset
            end = offset + len(line.rstrip("\n"))
        elif start is not None:
            spans.append((start, end))
            start = None
        offset += len(line)
    if start is not None:
        spans.append((start, end))
    return spans


def chunk_spans(text: str, *, chunk_size: int = DEFAULT_CHUNK_SIZE,
                chunk_overlap: int = DEFAULT_CHUNK_OVERLAP) -> list[tuple[int, int]]:
    """Deterministic structure-aware spans: pack paragraphs, hard-split long ones."""
    if type(chunk_size) is not int or chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer")
    if type(chunk_overlap) is not int or not 0 <= chunk_overlap < chunk_size:
        raise ValueError("chunk_overlap must satisfy 0 <= overlap < chunk_size")
    spans: list[tuple[int, int]] = []
    current: list[tuple[int, int]] = []

    def flush() -> None:
        if current:
            spans.append((current[0][0], current[-1][1]))
            current.clear()

    for start, end in _paragraph_spans(text):
        if end - start > chunk_size:
            flush()
            step = chunk_size - chunk_overlap
            position = start
            while position < end:
                piece_end = min(position + chunk_size, end)
                spans.append((position, piece_end))
                if piece_end == end:
                    break
                position += step
            continue
        if current and end - current[0][0] > chunk_size:
            flush()
        current.append((start, end))
    flush()
    return spans


class KnowledgeIndex:
    """In-memory scoped index; scope is part of every stored key and query.

    ``test_corpus`` marks the index as a test/fixture corpus. A real
    corpus (the default) backed by a test-double embedder may ingest
    and serve BM25, but vector/hybrid retrieval refuses rather than
    present hash collisions as semantic relevance (see retrieval).
    """

    def __init__(self, embedder: Embedder | None = None, *, test_corpus: bool = False):
        self._embedder = embedder or HashEmbedder()
        require_semantic_dimension(self._embedder)
        self._test_corpus = test_corpus
        self._versions: dict[str, _Version] = {}
        self._current: dict[tuple[Scope, str], str] = {}
        self._findings: dict[tuple[Scope, str], Chunk] = {}
        self._finding_revisions: dict[tuple[Scope, str], int] = {}

    @property
    def embedder(self) -> Embedder:
        return self._embedder

    @property
    def test_corpus(self) -> bool:
        return self._test_corpus

    @property
    def embedder_is_test_double(self) -> bool:
        return bool(getattr(self._embedder, "test_double", False))

    def ingest(self, scope: Scope, document_id: str, text: str, *,
               chunk_size: int = DEFAULT_CHUNK_SIZE,
               chunk_overlap: int = DEFAULT_CHUNK_OVERLAP) -> IngestResult:
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError("document_id must be a non-empty string")
        normalized = normalize_text(text)
        if not normalized.strip():
            raise ValueError("document text must be non-empty")
        content_hash = _sha256(normalized)
        version_id = "sv-" + fingerprint({
            "workspace_id": str(scope.workspace_id), "project_id": str(scope.project_id),
            "document_id": document_id, "content_sha256": content_hash,
            "chunker": CHUNKER_VERSION, "chunk_size": chunk_size, "chunk_overlap": chunk_overlap,
            "embedding_model": self._embedder.model_version,
        })
        key = (scope, document_id)
        current_id = self._current.get(key)
        if current_id == version_id:
            version = self._versions[version_id]
            return IngestResult(version_id, content_hash,
                                tuple(chunk.chunk_id for chunk in version.chunks), False, None)
        chunks = []
        for ordinal, (start, end) in enumerate(
                chunk_spans(normalized, chunk_size=chunk_size, chunk_overlap=chunk_overlap)):
            chunk_text = normalized[start:end]
            chunk_hash = _sha256(chunk_text)
            chunk_id = fingerprint({
                "source_version_id": version_id, "splitter": CHUNKER_VERSION,
                "chunk_size": chunk_size, "chunk_overlap": chunk_overlap,
                "start": start, "end": end, "text_sha256": chunk_hash,
            })
            chunks.append(Chunk(chunk_id, document_id, version_id, "source", ordinal,
                                start, end, chunk_text, chunk_hash,
                                self._embedder.embed(chunk_text)))
        stale_id = None
        if current_id is not None:
            self._versions[current_id].status = "stale"
            stale_id = current_id
        self._versions[version_id] = _Version(version_id, scope, document_id,
                                              content_hash, "ready", chunks)
        self._current[key] = version_id
        return IngestResult(version_id, content_hash,
                            tuple(chunk.chunk_id for chunk in chunks), True, stale_id)

    def version_status(self, version_id: str) -> str | None:
        version = self._versions.get(version_id)
        return version.status if version is not None else None

    def index_finding(self, scope: Scope, finding_id: str, revision: int,
                      text: str, run_ref: str) -> bool:
        """Index one finding entry; a delayed older revision never overwrites a newer one."""
        if type(revision) is not int or revision < 1:
            raise ValueError("finding revision must be a positive integer")
        if not text.strip() or not run_ref.strip():
            raise ValueError("finding text and run_ref must be non-empty")
        key = (scope, finding_id)
        if self._finding_revisions.get(key, 0) >= revision:
            return False
        version_id = f"finding:{finding_id}@{revision}"
        chunk_id = fingerprint({
            "source_version_id": version_id, "splitter": CHUNKER_VERSION,
            "start": 0, "end": len(text), "text_sha256": _sha256(text),
        })
        self._findings[key] = Chunk(chunk_id, f"finding:{finding_id}", version_id,
                                    "finding", 0, 0, len(text), text, _sha256(text),
                                    self._embedder.embed(text))
        self._finding_revisions[key] = revision
        return True

    def active_chunks(self, scope: Scope) -> list[Chunk]:
        """Only ready versions and current findings under exactly this scope."""
        chunks = [chunk for version in self._versions.values()
                  if version.scope == scope and version.status == "ready"
                  for chunk in version.chunks]
        chunks.extend(chunk for (chunk_scope, _), chunk in self._findings.items()
                      if chunk_scope == scope)
        return sorted(chunks, key=lambda chunk: chunk.chunk_id)

    def fingerprint(self, scope: Scope) -> str:
        return fingerprint({
            "chunker": CHUNKER_VERSION, "embedding_model": self._embedder.model_version,
            "chunk_ids": [chunk.chunk_id for chunk in self.active_chunks(scope)],
        })
