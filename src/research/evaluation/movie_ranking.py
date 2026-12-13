"""Prepare a bounded next-movie ranking task without passing future ratings to candidates."""

from collections import Counter, defaultdict
from hashlib import sha256
from itertools import islice
import json
import re
import ssl

from ..knowledge.public_references import _approved_connection
from .development_inputs import MAX_BUNDLE_BYTES, MAX_DEVELOPMENT_CASES, prepare_development_inputs
from .research_metrics import MAX_K, MAX_PUBLIC_INPUT_BYTES, MAX_SAMPLES

SOURCE = "https://files.grouplens.org/datasets/movielens/ml-100k/u.data"
NAME = "MovieLens 100K · chronological ranking subset · noncommercial research only"
LICENSE = "MovieLens 100K · acknowledge GroupLens · no redistribution or commercial use without permission"
SIZE = 1_979_173
DIGEST = "06416e597f82b7342361e41163890c81036900f418ad91315590814211dca490"
SYNTHETIC = "recursion:synthetic-movie-ranking-v1"
SYNTHETIC_NAME = "Synthetic movie ranking · simulated interactions only"


ORIGIN = "public_web"
WORKSPACE_SETTING = "RECURSION_MOVIELENS_RESEARCH_WORKSPACE"
REVISION = f"ranking-v3:{DIGEST}"


def matches_target(text):
    return bool(re.search(r"\b(?:movies?|films?|movielens)\b", text))


def matches_resource(text):
    return bool(re.search(r"\b(?:ratings?|interactions?|movielens|benchmark data|datasets?|ranking data)\b", text))


def supports_objective(text):
    return matches_target(text) and bool(re.search(
        r"\b(?:recomm?end\w*|ranking|rank|collaborative filtering)\b", text))


def _incompatible(text):
    return bool(re.search(r"\b(?:rmse|mae|rating prediction|predict ratings|noaa|netflix prize)\b", text))


def conflicts(text):
    return _incompatible(text) or bool(re.search(
        r"\b(?:commercial|redistribut\w*|(?:no|avoid|without) movielens|movielens (?!100k\b)\d+)", text))


def fetch_bundle():
    import certifi

    context = ssl.create_default_context(cafile=certifi.where())
    parsed, connection = _approved_connection(SOURCE, {"files.grouplens.org"}, context=context)
    connection.timeout = 20
    with connection:
        connection.request("GET", parsed.path, headers={"Accept-Encoding": "identity"})
        response = connection.getresponse()
        if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("MovieLens ratings unavailable.")
        raw = response.read(SIZE + 1)
    if len(raw) != SIZE or sha256(raw).hexdigest() != DIGEST:
        raise ValueError("Unexpected MovieLens release.")
    rows = [tuple(map(int, line.split(b"\t"))) for line in raw.splitlines()]
    if len(rows) != 100_000 or any(user > 943 or movie > 1682 for user, movie, _, _ in rows):
        raise ValueError("Incomplete ratings.")
    return prepare_ranking(rows, DIGEST)


def synthetic_bundle():
    """Reproducible interactions for testing only, never a substitute for measured ratings."""
    from random import Random

    rng = Random(27438)
    rows = []
    for user in range(1, 101):
        for step, movie in enumerate(rng.sample(range(1, 121), 50)):
            rating = rng.randint(4, 5) if user % 4 == movie % 4 else rng.randint(1, 4)
            rows.append((user, movie, rating, step + 1))
    return prepare_ranking(rows, sha256(json.dumps(rows).encode()).hexdigest(), synthetic=True)


def prepare_ranking(rows, digest, *, synthetic=False):
    pairs = set()
    source_users = set()
    source_items = set()
    for user, movie, rating, stamp in rows:
        if (user < 1 or movie < 1 or rating not in range(1, 6)
                or stamp <= 0 or (user, movie) in pairs):
            raise ValueError("Invalid user, item, rating, timestamp or duplicate interaction.")
        pairs.add((user, movie))
        source_users.add(user)
        source_items.add(movie)
    if not rows:
        raise ValueError("No ratings.")
    # One global time boundary. Equal timestamps never straddle the split.
    cutoff = sorted(row[3] for row in rows)[len(rows) * 4 // 5]
    histories, positives = defaultdict(set), defaultdict(dict)
    past = []
    for user, movie, rating, stamp in rows:
        if stamp < cutoff:
            histories[user].add(movie)
            past.append((stamp, user, movie, rating))
        elif rating >= 4:
            positives[user][movie] = rating - 3

    # Keep the latest observed ratings in a bounded training window. Candidate
    # pools depend only on training popularity and prior user history.
    # Reserve the same fraction of the transport budget as the temporal
    # training split. Count serialized bytes rather than assuming row sizes.
    remaining = MAX_PUBLIC_INPUT_BYTES * 4 // 5
    training = []
    for _, user, movie, rating in sorted(past, reverse=True):
        row = [user, movie, rating]
        remaining -= len(json.dumps(row, separators=(",", ":"))) + 1
        if remaining < 0:
            break
        training.append(row)
    training.reverse()
    counts = Counter(movie for _, movie, _ in training)
    users = Counter(user for user, _, _ in training)
    popular = sorted(counts, key=lambda movie: (-counts[movie], movie))
    development, cases = [], []
    case_limit = min(MAX_SAMPLES, MAX_DEVELOPMENT_CASES)
    excluded = Counter()
    eligible = 0
    included_positive_counts = []
    for user in sorted(users):
        pool = list(islice((movie for movie in popular if movie not in histories[user]), MAX_K))
        if len(pool) < 2:
            excluded["small_pool_users"] += 1
            continue
        future = positives.get(user)
        if not future:
            excluded["no_positive_users"] += 1
            continue
        grades = {str(movie): future[movie] for movie in pool if movie in future}
        if not grades:
            excluded["missed_positive_users"] += 1
            continue
        eligible += 1
        if len(cases) == case_limit:
            continue
        ids = list(map(str, sorted(pool)))
        query = {"sample_id": f"user-{user}", "candidate_ids": ids}
        development.append({**query, "user": user})
        cases.append({**query, "target": grades})
        included_positive_counts.append(len(future))
    if not cases:
        raise ValueError("No eligible future positive ratings.")
    source = {"origin": "synthetic" if synthetic else "public_web",
              "reference": SYNTHETIC if synthetic else SOURCE,
              "license": "Generated test data only" if synthetic else LICENSE, "source_sha256": digest}
    schema = {"format": "movie-ranking-v1", "columns": ["user", "movie", "rating"],
              "cutoff": cutoff, "relevance": "rating 4 = 1, rating 5 = 2, unobserved or lower = 0"}
    features = {"schema": schema, "training": training, "development": development,
                "origin": source["origin"]}
    coverage = {
        "source_rows": len(rows), "source_users": len(source_users), "source_items": len(source_items),
        "cutoff": cutoff, "pre_cutoff_rows": len(past),
        "training_rows": len(training), "training_users": len(users), "training_items": len(counts),
        "future_positive_rows": sum(map(len, positives.values())),
        "no_training_users": len(source_users) - len(users),
        "small_pool_users": excluded["small_pool_users"], "no_positive_users": excluded["no_positive_users"],
        "missed_positive_users": excluded["missed_positive_users"], "eligible_users": eligible,
        "case_limit_exclusions": eligible - len(cases), "pool_limit": MAX_K,
    }

    def encode(count):
        features["development"] = development[:count]
        # Source metadata is retained on the dataset version. Keep all
        # future-label statistics outside the candidate feature object.
        source["coverage"] = coverage | {
            "byte_limit_exclusions": len(cases) - count, "included_users": count,
            "included_future_positives": sum(included_positive_counts[:count]),
            "included_pool_positives": sum(len(case["target"]) for case in cases[:count]),
        }
        return json.dumps({"source": source, "feature_schema": schema, "features": features,
                          "development_cases": cases[:count]}, separators=(",", ":"), sort_keys=True).encode()
    low, high = 0, len(cases)
    while low < high:
        mid = (low + high + 1) // 2
        if (len(encode(mid)) <= MAX_BUNDLE_BYTES
                and len(json.dumps(features, separators=(",", ":")).encode()) <= MAX_PUBLIC_INPUT_BYTES):
            low = mid
        else:
            high = mid - 1
    if not low:
        raise ValueError("No ranking case fits the evaluator input budget.")
    content = encode(low)
    prepare_development_inputs(content, source_sha256=sha256(content).hexdigest())
    return content


class SyntheticMovies:
    SOURCE = SYNTHETIC
    NAME = SYNTHETIC_NAME
    ORIGIN = "synthetic"
    REVISION = "ranking-v3"
    fetch_bundle = staticmethod(synthetic_bundle)
    matches_target = staticmethod(matches_target)
    matches_resource = staticmethod(matches_resource)
    supports_objective = staticmethod(supports_objective)

    @staticmethod
    def conflicts(text):
        return _incompatible(text) or bool(re.search(r"\b(?:movielens|real|measured)\b", text))
