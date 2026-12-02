"""Registered lexical operator for the synthetic development benchmark."""

import math
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass

OPERATOR_VERSION = "lexical-smoke-v1"


@dataclass(frozen=True)
class RetrievalConfig:
    normalize_length: bool

    def __post_init__(self) -> None:
        if type(self.normalize_length) is not bool:
            raise ValueError("normalize_length must be a boolean")


def _terms(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


class LexicalOperator:
    def __init__(self, documents: Mapping[str, str], config: RetrievalConfig):
        self._config = config
        self._index = {doc_id: Counter(_terms(text)) for doc_id, text in documents.items()}

    def retrieve(self, query: str, *, limit: int) -> list[str]:
        terms = set(_terms(query))
        matches = []
        for doc_id, counts in self._index.items():
            score = sum(counts[term] for term in terms)
            if score:
                weight = score / counts.total() if self._config.normalize_length else score
                matches.append((-weight, doc_id))
        return [doc_id for _, doc_id in sorted(matches)[:limit]]


class BM25Index:
    """Score text chunks in input order with a fixed k1 and configurable b."""

    def __init__(self, texts: list[str]):
        self._lengths = []
        self._postings: dict[str, list[tuple[int, int]]] = {}
        for index, text in enumerate(texts):
            counts = Counter(_terms(text))
            self._lengths.append(counts.total())
            for term, count in counts.items():
                self._postings.setdefault(term, []).append((index, count))
        self._average = sum(self._lengths) / len(texts) if texts else 0

    def scores(self, query: str, *, b: float, k1: float = 1.2) -> dict[int, float]:
        scores: dict[int, float] = {}
        for term in sorted(set(_terms(query))):
            postings = self._postings.get(term, ())
            if not postings:
                continue
            df = len(postings)
            idf = math.log1p((len(self._lengths) - df + 0.5) / (df + 0.5))
            for index, count in postings:
                norm = 1 - b + b * self._lengths[index] / self._average
                score = idf * count * (k1 + 1) / (count + k1 * norm)
                scores[index] = scores.get(index, 0.0) + score
        return scores
