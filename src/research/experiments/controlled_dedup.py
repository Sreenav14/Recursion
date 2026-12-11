"""Registered implementations for the bounded integer-deduplication experiment."""

from random import Random


def list_membership(values):
    result = []
    for value in values:
        if value not in result:
            result.append(value)
    return result


def sorted_set(values):
    return sorted(set(values))


def ordered_dictionary(values):
    return list(dict.fromkeys(values))


def workloads(seed):
    random = Random(seed)
    return ((), (5, -1, 5, 2, -1), tuple(range(127, -1, -1)),
            *(tuple(random.randrange(-size // 2, size // 2) for _ in range(size)) for size in (256, 768)))
