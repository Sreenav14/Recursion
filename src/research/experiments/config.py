"""The canonical candidate configuration (FEATURE-MAP contract freeze, WO-2).

One typed shape for "a retrieval configuration a candidate proposes",
replacing the four incompatible shapes that grew up in parallel:
``SpecialistFinding.proposed_config`` as a single string literal, the
lexical operator's ``RetrievalConfig(normalize_length: bool)``, the
OpenSearch ``BM25Config(b)``, and the knowledge store's second, unrelated
``RetrievalConfig`` (renamed ``KnowledgeRetrievalSettings``).

Field names and bounds follow the feature specification §9.1
(``chunk_size`` 128–2048, ``chunk_overlap`` 0–256 and < ``chunk_size``,
``retrieval_mode`` in bm25/vector/hybrid, fixed ``top_k`` of 10 — the
ranking cutoff a candidate may not alter — and ``rrf_k`` 10–100, required
exactly for hybrid). ``bm25_b`` is the BM25 length-normalization parameter
the legacy bool derives from: ``normalize_length = bm25_b > 0``.

Converters are plain functions at the package boundaries. The legacy
configs stay as the M2 smoke path's internal representation, untouched,
so smoke reports and fingerprints do not change.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..kernel.fingerprint import fingerprint
from .opensearch import BM25Config
from .retrieval import RetrievalConfig as LexicalConfig


class CandidateConfig(BaseModel):
    """A candidate's proposed retrieval configuration, strictly validated."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    schema_version: Literal[1] = 1
    chunk_size: int = Field(default=512, ge=128, le=2048)
    chunk_overlap: int = Field(default=64, ge=0, le=256)
    retrieval_mode: Literal["bm25", "vector", "hybrid"] = "bm25"
    top_k: Literal[10] = 10
    rrf_k: int | None = Field(default=None, ge=10, le=100)
    bm25_b: float = Field(default=0.75, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _valid_combination(self) -> "CandidateConfig":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        if (self.retrieval_mode == "hybrid") != (self.rrf_k is not None):
            raise ValueError("rrf_k is required for hybrid retrieval and only there")
        return self

    def fingerprint(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


# The work-order name for the same model; one class, two spellings.
CanonicalConfig = CandidateConfig


def validate_candidate(raw: dict) -> CandidateConfig:
    """Validate a free-form campaign candidate dict into the canonical config.

    This is the entry point the campaigns layer calls at freeze time: an
    unknown or typo'd key raises ``ValidationError`` here instead of
    silently running the baseline configuration.
    """
    return CandidateConfig.model_validate(raw)


def to_lexical(config: CandidateConfig) -> LexicalConfig:
    """Canonical → the lexical smoke operator's legacy config."""
    return LexicalConfig(normalize_length=config.bm25_b > 0)


def to_opensearch(config: CandidateConfig) -> BM25Config:
    """Canonical → the registered OpenSearch BM25 config.

    Only the registered ``b`` values (0.0, 0.75) are accepted, enforced by
    ``BM25Config`` itself; any other ``bm25_b`` raises ``ValueError``.
    """
    return BM25Config(b=config.bm25_b)


def to_knowledge(config: CandidateConfig):
    """Canonical → the knowledge store's search settings.

    ``chunk_size``/``chunk_overlap`` are ingest-time parameters and are
    read off the canonical config by the ingestion caller; the settings
    object carries only the search-side fields.
    """
    from ..knowledge.retrieval import KnowledgeRetrievalSettings

    return KnowledgeRetrievalSettings(
        retrieval_mode=config.retrieval_mode, top_k=config.top_k, rrf_k=config.rrf_k,
    )
