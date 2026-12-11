"""Trusted stdlib RET-01 guest driver. Candidate is a bounded data expression."""

import json
import re
import sys

FEATURES = ("overlap", "prefix_overlap", "bigram_overlap", "char3_overlap",
            "query_words", "doc_words", "exact_phrase", "doc_chars", "query_chars")
LIMIT = 10**9
CAP = 108
OPS = {"+": lambda a, b: a+b, "-": lambda a, b: a-b, "*": lambda a, b: a*b,
       "//": lambda a, b: a//b, "%": lambda a, b: a%b, "<": lambda a, b: int(a<b),
       "<=": lambda a, b: int(a<=b), ">": lambda a, b: int(a>b),
       ">=": lambda a, b: int(a>=b), "==": lambda a, b: int(a==b), "!=": lambda a, b: int(a!=b)}


def _bounded(value):
    if type(value) is not int or not -LIMIT <= value <= LIMIT:
        raise ValueError("Score intermediate exceeds the signed integer bound")
    return value


def _score(tree, features):
    if type(tree) is int:
        return _bounded(tree)
    if type(tree) is str:
        return features[tree]
    if tree[0] == "?":
        return _score(tree[2] if _score(tree[1], features) else tree[3], features)
    return _bounded(OPS[tree[0]](_score(tree[1], features), _score(tree[2], features)))


def _features(query, document):
    def grams(seq, n):
        return set(zip(*(seq[i:] for i in range(n))))

    q, d = (re.findall(r"[^\W_]+", s.lower()) for s in (query, document))
    a, b = (" ".join(seq) for seq in (q, d))
    return dict(zip(FEATURES, (len(set(q)&set(d)), len({word[:4] for word in q}&{word[:4] for word in d}),
               len(grams(q, 2)&grams(d, 2)), len(grams(a, 3)&grams(b, 3)), len(q), len(d),
               int(bool(a) and a in b), len(b), len(a)), strict=True))


def run(tree, payload):
    pairs = {}
    for qid, query in payload["queries"].items():
        row = {}
        for document in payload["documents"]:
            if len(row) >= CAP or document["id"] in row:
                raise ValueError("Document-scoring operation cap or duplicate")
            # Fresh single-pair state. Candidate sees only current pair-derived
            # features, never IDs, other records, ranking history or I/O.
            row[document["id"]] = _score(tree, _features(query, document["text"]))
        pairs[qid] = row
    return {"pair_scores": pairs, "scoring_calls": {qid: len(row) for qid, row in pairs.items()}}


def main(tree):
    with open(sys.argv[1], "rb") as f:
        payload = json.load(f)
    with open(sys.argv[2], "w", encoding="ascii") as f:
        json.dump(run(tree, payload), f, separators=(",", ":"), sort_keys=True, allow_nan=False)
