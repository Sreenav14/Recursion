"""Common benchmark validation and the public/synthetic development catalog."""

import json
import re
from dataclasses import dataclass
from uuid import UUID, uuid4

from .benchmark import BenchmarkInputs

SPLITS = ("development", "validation", "holdout")


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Repeated JSON object key")
    return obj


def parse_benchmark_jsonl(content: bytes, document_ids: set[str]) -> dict[str, BenchmarkInputs]:
    queries: dict[str, dict[str, str]] = {split: {} for split in SPLITS}
    labels: dict[str, dict[str, list[str]]] = {split: {} for split in SPLITS}
    seen_ids: set[str] = set()
    seen_queries: dict[str, str] = {}
    try:
        lines = content.decode("utf-8").split("\n")
    except UnicodeError as error:
        raise ValueError("Benchmark must be UTF-8 JSONL.") from error
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, object_pairs_hook=_unique_keys)
            if not isinstance(row, dict) or set(row) != {"id", "split", "query", "relevant_document_ids"}:
                raise ValueError
            question, split, query, relevant = (row[k] for k in ("id", "split", "query", "relevant_document_ids"))
            if (not isinstance(question, str) or not question.strip() or len(question) > 120
                    or split not in SPLITS or not isinstance(query, str) or not query.strip()
                    or len(query) > 2000 or not isinstance(relevant, list) or not relevant
                    or any(not isinstance(item, str) or item not in document_ids for item in relevant)
                    or len(relevant) != len(set(relevant))):
                raise ValueError
        except (ValueError, RecursionError) as error:
            raise ValueError(f"Invalid benchmark record on line {line_number}. Check the JSONL fields and corpus IDs.") from error
        canonical = " ".join(re.findall(r"\w+", query.casefold())) or query.strip()
        if question in seen_ids or (canonical in seen_queries and seen_queries[canonical] != split):
            raise ValueError(f"Repeated question ID or overlapping split query on line {line_number}.")
        if len(seen_ids) >= 10_000:
            raise ValueError("A benchmark can contain at most 10,000 questions.")
        seen_ids.add(question)
        seen_queries[canonical] = split
        queries[split][question] = query
        labels[split][question] = relevant
    return {
        split: BenchmarkInputs.freeze(split, queries[split], labels[split], document_ids)
        for split in SPLITS
    }


@dataclass(frozen=True)
class DatasetVersion:
    id: UUID
    dataset_id: UUID
    name: str
    scope: tuple[UUID, UUID]
    corpus_version_id: UUID
    splits: tuple[tuple[str, int, str], ...]


class DevelopmentDatasets:
    def __init__(self) -> None:
        self._versions: dict[UUID, DatasetVersion] = {}
        self._inputs: dict[UUID, dict[str, BenchmarkInputs]] = {}

    def versions(self, scope: tuple[UUID, UUID]) -> tuple[DatasetVersion, ...]:
        return tuple(item for item in self._versions.copy().values() if item.scope == scope)

    def get(self, scope: tuple[UUID, UUID], version_id: UUID) -> DatasetVersion:
        item = self._versions[version_id]
        if item.scope != scope:
            raise KeyError(version_id)
        return item

    def campaign_inputs(self, scope: tuple[UUID, UUID], version_id: UUID):
        version = self.get(scope, version_id)
        inputs = self._inputs[version.id]
        return inputs["validation"], inputs["holdout"]

    def development_inputs(self, scope: tuple[UUID, UUID], version_id: UUID) -> BenchmarkInputs:
        version = self.get(scope, version_id)
        return self._inputs[version.id]["development"]

    def import_jsonl(self, scope: tuple[UUID, UUID], name: str, corpus_id: UUID,
                     document_ids: set[str], content: bytes, *, dataset_id: UUID | None = None) -> DatasetVersion:
        inputs = parse_benchmark_jsonl(content, document_ids)
        version = DatasetVersion(
            uuid4(), dataset_id or uuid4(), name, scope, corpus_id,
            tuple((split, len(data.queries), data.content_digest) for split, data in inputs.items()))
        self._inputs[version.id] = inputs
        self._versions[version.id] = version
        return version
