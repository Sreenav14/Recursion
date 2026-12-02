"""Deterministic document-level metrics over candidate rankings."""

from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from statistics import mean

CUTOFF = 10
PROTOCOL_VERSION = "document-retrieval-smoke-v1"


@dataclass(frozen=True)
class Metrics:
    recall_at_10: float
    mrr_at_10: float
    question_count: int


def score_rankings(
    labels: Mapping[str, Set[str]],
    rankings: Mapping[str, Sequence[str]],
    *,
    document_ids: Set[str],
) -> Metrics:
    if not labels or labels.keys() != rankings.keys():
        raise ValueError("rankings must contain exactly the labeled question IDs")

    recall = []
    reciprocal_rank = []
    for question_id, relevant in labels.items():
        if not relevant or not relevant <= document_ids:
            raise ValueError(f"invalid relevance labels for {question_id}")
        ranking = rankings[question_id]
        if isinstance(ranking, str) or not isinstance(ranking, Sequence):
            raise ValueError(f"ranking for {question_id} must be a sequence of document IDs")
        seen = set()
        for doc_id in ranking:
            if not isinstance(doc_id, str) or doc_id not in document_ids or doc_id in seen:
                raise ValueError(f"ranking for {question_id} has an unknown or duplicate document ID")
            seen.add(doc_id)

        relevant_ranks = [
            rank for rank, doc_id in enumerate(ranking[:CUTOFF], start=1) if doc_id in relevant
        ]
        recall.append(len(relevant_ranks) / len(relevant))
        reciprocal_rank.append(1 / relevant_ranks[0] if relevant_ranks else 0.0)

    return Metrics(mean(recall), mean(reciprocal_rank), len(labels))
