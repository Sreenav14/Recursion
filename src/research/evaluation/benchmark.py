"""Evaluator-only reads of frozen benchmark objects, by exact version.

Mirrors migration 0002's vault.split_objects: every split has a queries and
a qrels object in the ar-benchmarks bucket, each pinned by object version,
SHA-256 digest and size. Any mismatch is a hard failure — the evaluator
never scores against bytes other than the frozen ones. The object fetcher
is injected; the S3/Postgres wiring is a live integration gate.
"""

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping, Set
from dataclasses import dataclass
from types import MappingProxyType
from uuid import UUID

from ..kernel.fingerprint import fingerprint

BENCHMARK_BUCKET = "ar-benchmarks"
OBJECT_KINDS = ("queries", "qrels")


@dataclass(frozen=True)
class SplitObjectRef:
    kind: str
    bucket: str
    object_key: str
    object_version: str
    sha256: str
    size_bytes: int

    def __post_init__(self) -> None:
        if self.kind not in OBJECT_KINDS:
            raise ValueError(f"unknown split object kind: {self.kind}")
        if self.bucket != BENCHMARK_BUCKET:
            raise ValueError("benchmark objects live in the ar-benchmarks bucket")
        if not self.object_key.strip() or not self.object_version.strip() or self.object_version == "null":
            raise ValueError("benchmark object needs a key and a real object version")
        if len(self.sha256) != 64 or any(char not in "0123456789abcdef" for char in self.sha256):
            raise ValueError("benchmark object sha256 must be a lowercase SHA-256 hex digest")
        if self.size_bytes <= 0:
            raise ValueError("benchmark object size must be positive")


@dataclass(frozen=True)
class FrozenSplitRef:
    workspace_id: UUID
    project_id: UUID
    split_id: UUID
    split: str
    objects: tuple[SplitObjectRef, ...]

    def __post_init__(self) -> None:
        if self.split not in ("development", "validation", "holdout"):
            raise ValueError(f"unknown benchmark split: {self.split}")
        kinds = [item.kind for item in self.objects]
        if sorted(kinds) != sorted(OBJECT_KINDS):
            raise ValueError("a frozen split needs exactly one queries and one qrels object")

    def object(self, kind: str) -> SplitObjectRef:
        return next(item for item in self.objects if item.kind == kind)


@dataclass(frozen=True)
class VersionedObject:
    version: str
    data: bytes


# (bucket, object_key, object_version) -> the stored object, or None.
ObjectFetcher = Callable[[str, str, str], VersionedObject | None]


def load_versioned_object(ref: SplitObjectRef, fetch: ObjectFetcher) -> bytes:
    """Fetch one frozen object and verify version, size and digest exactly."""
    found = fetch(ref.bucket, ref.object_key, ref.object_version)
    if found is None:
        raise ValueError(f"benchmark object is missing: {ref.object_key}@{ref.object_version}")
    if found.version != ref.object_version:
        raise ValueError(
            f"benchmark object version mismatch for {ref.object_key}: "
            f"expected {ref.object_version}, got {found.version}"
        )
    if len(found.data) != ref.size_bytes:
        raise ValueError(f"benchmark object size mismatch for {ref.object_key}")
    if hashlib.sha256(found.data).hexdigest() != ref.sha256:
        raise ValueError(f"benchmark object digest mismatch for {ref.object_key}")
    return found.data


def _parse_object_map(raw: bytes, kind: str) -> dict[str, object]:
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise ValueError(f"benchmark {kind} object is not valid JSON") from error
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError(f"benchmark {kind} object must be a non-empty JSON object")
    return parsed


def load_frozen_labels(ref: FrozenSplitRef, fetch: ObjectFetcher) -> dict[str, set[str]]:
    """Load the verified qrels object as question -> relevant document IDs."""
    parsed = _parse_object_map(load_versioned_object(ref.object("qrels"), fetch), "qrels")
    labels = {}
    for question_id, doc_ids in parsed.items():
        if (
            not isinstance(doc_ids, list) or not doc_ids
            or any(not isinstance(doc_id, str) or not doc_id for doc_id in doc_ids)
            or len(set(doc_ids)) != len(doc_ids)
        ):
            raise ValueError(f"invalid relevance labels for {question_id}")
        labels[question_id] = set(doc_ids)
    return labels


def load_frozen_queries(ref: FrozenSplitRef, fetch: ObjectFetcher) -> dict[str, str]:
    """Load the verified queries object as question -> query text."""
    parsed = _parse_object_map(load_versioned_object(ref.object("queries"), fetch), "queries")
    for question_id, text in parsed.items():
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"invalid query text for {question_id}")
    return parsed


def load_frozen_split(
    ref: FrozenSplitRef, fetch: ObjectFetcher,
) -> tuple[dict[str, str], dict[str, set[str]]]:
    """Load both verified objects; labels must belong to the frozen queries."""
    queries = load_frozen_queries(ref, fetch)
    labels = load_frozen_labels(ref, fetch)
    if not labels.keys() <= queries.keys():
        raise ValueError("benchmark labels reference questions outside the frozen queries")
    if labels.keys() != queries.keys():
        raise ValueError("benchmark labels must cover all frozen queries")
    return queries, labels


@dataclass(frozen=True)
class BenchmarkInputs:
    queries: Mapping[str, str]
    labels: Mapping[str, Set[str]]
    content_digest: str
    exposure_digest: str

    @classmethod
    def freeze(cls, split: str, queries: Mapping[str, str],
               labels: Mapping[str, Iterable[str]], document_ids: Set[str]) -> "BenchmarkInputs":
        if not queries or queries.keys() != labels.keys():
            raise ValueError(f"{split} queries and labels must cover the same non-empty question set")
        copied_queries = dict(queries)
        copied_labels = {}
        for qid, query in copied_queries.items():
            if not qid.strip() or not query.strip():
                raise ValueError(f"{split} contains an empty query or question ID")
            ids = labels[qid]
            if isinstance(ids, str):
                raise ValueError(f"{split} labels must be a collection of document IDs")
            relevant = frozenset(ids)
            if not relevant or not relevant <= document_ids:
                raise ValueError(f"{split} labels must name documents in the frozen corpus")
            copied_labels[qid] = relevant
        digest = fingerprint({qid: [query, sorted(copied_labels[qid])]
                              for qid, query in copied_queries.items()})
        # Treat a relabelled copy of the same opened questions as one exposure.
        exposed_queries = sorted({" ".join(query.casefold().split())
                                  for query in copied_queries.values()})
        return cls(MappingProxyType(copied_queries), MappingProxyType(copied_labels),
                   digest, fingerprint(exposed_queries))
