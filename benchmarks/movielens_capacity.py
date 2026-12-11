"""Audit bounded MovieLens 100K cohort proposals without using protected labels.

Rank all movies by training-only positive support. Using only pre-cutoff events,
prioritize recently active warm users with enough history and at least 50 unseen
items. Each tier is selected independently using the same predeclared rules;
changing the catalog can change which users qualify. The CLI emits aggregates,
never row-level data, development targets, or a protected-holdout report.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import argparse
import json
from zipfile import ZipFile

from benchmarks.bounded_movielens import DEV_END, TRAIN_END

MAX_ARCHIVE_MEMBER = 4 * 1024 * 1024
RELEVANT_RATING = 4
MIN_TRAIN_POSITIVES = 5
MIN_UNSEEN = 50


@dataclass(frozen=True)
class Tier:
    name: str
    users: int
    items: int
    positives_per_user: int


TIERS = (
    Tier("calibration", 96, 256, 24),
    Tier("intermediate", 256, 512, 48),
    Tier("wider", 943, 1000, 96),
)


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def read_train_and_development(path):
    """Skip post-development rows after examining the timestamp only.

    The public archive interleaves all timestamps in a single member. Consume
    timestamps to route the rows, but never decode or keep late IDs or ratings.
    """
    training = []
    development = []
    with ZipFile(path) as archive:
        member = archive.getinfo("ml-100k/u.data")
        if not 0 < member.file_size <= MAX_ARCHIVE_MEMBER:
            raise ValueError("Unexpected MovieLens ratings member size.")
        with archive.open(member) as stream:
            for line in stream:
                ids, raw_timestamp = line.rstrip(b"\r\n").rsplit(b"\t", 1)
                timestamp = int(raw_timestamp)
                if timestamp >= DEV_END:
                    continue
                user, movie, rating = map(int, ids.split(b"\t"))
                if not (1 <= user <= 943 and 1 <= movie <= 1682 and 1 <= rating <= 5):
                    raise ValueError("Invalid train/development rating.")
                target = training if timestamp < TRAIN_END else development
                target.append((user, movie, rating, timestamp))
    return training, development


def freeze_training(training, tier):
    """Freeze scope, train pairs, and masks using no development input."""
    seen = defaultdict(set)
    recent_positive = defaultdict(dict)
    for user, movie, rating, timestamp in training:
        if timestamp >= TRAIN_END:
            raise ValueError("Cohort selection must receive training rows only.")
        seen[user].add(movie)
        if rating >= RELEVANT_RATING:
            per_user = recent_positive[user]
            per_user[movie] = max(timestamp, per_user.get(movie, 0))
    count = Counter(movie for liked in recent_positive.values() for movie in liked)
    catalog = sorted(sorted(count, key=lambda i: (-count[i], i))[:tier.items])
    catalog_set = set(catalog)
    viable = []
    positives = {}
    masks = {}
    for user, liked in recent_positive.items():
        warm = [(timestamp, movie) for movie, timestamp in liked.items() if movie in catalog_set]
        mask = seen[user] & catalog_set
        if len(warm) >= MIN_TRAIN_POSITIVES and len(catalog_set) - len(mask) >= MIN_UNSEEN:
            # Stable ordering uses the latest relevant in-catalog training event.
            viable.append((-max(timestamp for timestamp, _ in warm), user))
            positives[user] = sorted(warm, key=lambda pair: (-pair[0], pair[1]))[:tier.positives_per_user]
            masks[user] = mask
    users = sorted(user for _, user in sorted(viable)[:tier.users])
    return {
        "catalog": catalog, "known_positive_movies": set(count), "known_users": set(seen),
        "viable_users": set(positives), "users": users,
        "pairs": [(user, movie) for user in users for movie in sorted(i for _, i in positives[user])],
        "masks": {user: masks[user] for user in users},
    }


def check_development_coverage(frozen, development):
    """Count disjoint reasons for missed positives, without changing frozen scope."""
    users = set(frozen["users"])
    catalog = set(frozen["catalog"])
    novel = defaultdict(set)
    occurrences = Counter({
        "no_train_user": 0, "warm_user_not_viable": 0, "viable_user_over_cap": 0,
        "item_has_no_train_positive": 0, "warm_item_outside_catalog": 0,
        "already_seen_in_train": 0, "eligible": 0,
    })
    dev_pairs = set()
    for user, movie, rating, timestamp in development:
        if not TRAIN_END <= timestamp < DEV_END:
            raise ValueError("Coverage must receive development rows only.")
        if rating < RELEVANT_RATING or (user, movie) in dev_pairs:
            continue
        dev_pairs.add((user, movie))
        if user not in frozen["known_users"]:
            status = "no_train_user"
        elif user not in frozen["viable_users"]:
            status = "warm_user_not_viable"
        elif user not in users:
            status = "viable_user_over_cap"
        elif movie not in frozen["known_positive_movies"]:
            status = "item_has_no_train_positive"
        elif movie not in catalog:
            status = "warm_item_outside_catalog"
        elif movie in frozen["masks"][user]:
            status = "already_seen_in_train"
        else:
            status = "eligible"
            novel[user].add(movie)
        occurrences[status] += 1
    return {
        "development_positive_pairs": len(dev_pairs),
        "exclusion_counts": dict(occurrences),
        "scorable_users": frozenset(novel),
    }


def audit_tier(training, development, tier):
    frozen = freeze_training(training, tier)
    coverage = check_development_coverage(frozen, development)
    users = {user: i for i, user in enumerate(frozen["users"])}
    movies = {movie: i for i, movie in enumerate(frozen["catalog"])}
    masks = {user: sorted(movies[i] for i in frozen["masks"][user]) for user in users}
    packet = {
        "catalog": list(movies.values()),
        "training": [[users[u], movies[i]] for u, i in frozen["pairs"]],
        "queries": [[users[u], masks[u]] for u in users],
    }
    scorable = coverage.pop("scorable_users")
    eligible_queries = [[users[u], masks[u]] for u in users if u in scorable]
    masks_available = [len(movies) - len(mask) for _, mask in eligible_queries]
    # Upper bound for canonical JSON containing @50 arrays of decimal-string
    # identifiers, plus one trailing newline as emitted by print().
    id_width = len(str(max(0, len(movies) - 1)))
    worst_output = 2 + max(0, len(scorable) - 1) + len(scorable) * (1 + 50 * (id_width + 3)) + 1
    train_only_digest = sha256(_encode({
        "catalog": frozen["catalog"], "users": frozen["users"], "pairs": frozen["pairs"],
        "seen": {u: sorted(frozen["masks"][u]) for u in users}
    })).hexdigest()
    return {
        "tier": tier.name, "selected_users": len(users), "catalog_items": len(movies),
        "items_with_selected_training_pair": len({i for _, i in frozen["pairs"]}),
        "training_positive_pairs": len(frozen["pairs"]),
        "scorable_development_queries": len(scorable),
        "min_eligible_items": min(masks_available, default=0),
        "max_eligible_items": max(masks_available, default=0),
        "all_label_free_queries_json_bytes": len(_encode(packet)),
        "scorable_queries_json_bytes": len(_encode(packet | {"queries": eligible_queries})),
        "max_rankings_at_50_json_bytes": worst_output,
        "training_scope_sha256": train_only_digest,
        **coverage,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", help="Path to the existing MovieLens 100K zip")
    args = parser.parse_args()
    training, development = read_train_and_development(args.archive)
    print(json.dumps({
        "training_rows": len(training), "development_rows": len(development),
        "tiers": [audit_tier(training, development, tier) for tier in TIERS],
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

