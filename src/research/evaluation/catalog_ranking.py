"""Small, dependency free ranking helpers for dataset catalogs."""

from __future__ import annotations

import re
from collections.abc import Mapping


# These words commonly occur in catalog questions and metadata without helping
# distinguish one entry from another.
_FILLER = frozenset(
    "a an and are as at be by catalog collection data dataset datasets for from in "
    "is of on or regression regressions the to with benchmark benchmarks".split()
)
_TOKEN = re.compile(r"[a-z0-9]+")


def _stem(token: str) -> str:
    """Apply conservative English plural normalization."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def _tokens(text: object) -> set[str]:
    if not isinstance(text, str):
        return set()
    return {
        normalized
        for word in _TOKEN.findall(text.lower().replace("-", " "))
        if (normalized := _stem(word)) not in _FILLER
    }


def rank_candidates(query: str, candidates: list[dict]) -> list[dict]:
    """Return relevant catalog entries in deterministic relevance order.

    Titles carry more weight than descriptions. Entries without any meaningful
    query term are omitted; an empty or generic-only query returns no claims.
    Original mappings are returned untouched.
    """
    query_terms = _tokens(query)
    if not query_terms:
        return []

    ranked: list[tuple[float, int, str, str, dict]] = []
    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, Mapping):
            continue
        title_terms = _tokens(candidate.get("title"))
        description_terms = _tokens(candidate.get("description"))
        title_hits = query_terms & title_terms
        description_hits = query_terms & description_terms
        if not title_hits and not description_hits:
            continue

        # Reward coverage of distinct query concepts and place title evidence
        # above the same evidence found only in descriptive copy.
        score = 3 * len(title_hits) + len(description_hits - title_hits)
        coverage = len(title_hits | description_hits) / len(query_terms)
        score += coverage
        identifier = candidate.get("id")
        title = candidate.get("title")
        ranked.append(
            (-score, index, str(identifier or ""), str(title or ""), candidate)
        )

    # Stable catalog order resolves equal evidence without suggesting a
    # confidence difference between ambiguous matches.
    ranked.sort(key=lambda row: (row[0], row[1], row[2], row[3]))
    return [row[4] for row in ranked]
