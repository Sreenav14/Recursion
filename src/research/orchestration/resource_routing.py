"""Route reviewed evidence needs only within already admitted assignments."""

import re


def _words(text):
    return set(re.findall(r"[^\W_]{3,}", text.casefold())) - {
        "and", "the", "for", "with", "review", "check", "compare", "evidence", "research",
    }


def assign_needs(needs, matches, specs, admitted):
    """Prioritize missing requirements, then distribute leads by topic and workload."""
    topics = {i: _words(f"{specs[i].role} {specs[i].question}") for i in admitted}
    routes = {i: [] for i in admitted}
    if not routes:
        return routes
    order = sorted(range(len(needs)), key=lambda n: (not needs[n].required, bool(matches[n]["source_ids"])))
    for n in order:
        subject = _words(needs[n].resource)
        purpose = _words(needs[n].purpose)

        def priority(i):
            relevance = 2 * len(subject & topics[i]) + len(purpose & topics[i])
            return relevance, -len(routes[i]), -i

        routes[max(routes, key=priority)].append(n)
    return routes


def prioritize_sources(indices, matches, internal, public):
    """Give each assigned need a first candidate before filling spare context.

    Keep existing per-origin ceilings. A match is a lead, never proof or access.
    """
    pool = {}
    for row in [*internal, *public]:
        pool.setdefault(row["id"], row)
    project = {row["id"] for row in internal}
    remaining = {True: 2 if public else 5, False: len(public)}
    selected = {}

    def take(key):
        origin = key in project
        if key in pool and remaining[origin] and key not in selected:
            selected[key] = pool[key]
            remaining[origin] -= 1
            return True
        return False

    for index in indices:
        candidates = matches[index]["source_ids"]
        if not selected.keys().isdisjoint(candidates):
            continue
        for key in candidates:
            if take(key):
                break
    for key in pool:
        take(key)
    return list(selected.values())
