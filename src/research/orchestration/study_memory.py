"""Deterministic study-local projections of completed specialist responses."""

import re
from hashlib import sha256
from itertools import combinations
from unicodedata import normalize

from ..kernel import fingerprint


def _legacy_opposes(left, right):
    """Only flag an explicit polarity reversal. Never decide truth by word overlap."""
    def words(text):
        return normalize("NFKC", text).casefold().strip().rstrip(".").split()

    a, b = sorted((words(left), words(right)), key=len)
    if len(a) == len(b):
        changes = [(x, y) for x, y in zip(a, b, strict=True) if x != y]
        if len(changes) != 1 or len(a) < 3:
            return False
        # Identical surrounding text is essential. Related topics alone say
        # nothing about whether two specialists are making opposing claims.
        x, y = changes[0]
        return any(x in up and y in down or y in up and x in down for up, down in (
            ({"increases", "raises"}, {"decreases", "reduces", "lowers"}),
            ({"increase", "raise"}, {"decrease", "reduce", "lower"}),
            ({"higher", "greater"}, {"lower", "smaller"}),
            ({"improves"}, {"worsens", "degrades"}),
        ))
    if len(b) != len(a) + 1 or "not" in a or b.count("not") != 1:
        return False
    at = b.index("not")
    return (0 < at < len(b) - 1 and b[at - 1] in {
        "is", "are", "was", "were", "can", "could", "will", "would", "does", "do", "did", "should",
    } and a == b[:at] + b[at + 1:])


_CONTRACTIONS = {
    "can't": "can not", "cannot": "can not", "won't": "will not", "isn't": "is not",
    "aren't": "are not", "wasn't": "was not", "weren't": "were not",
    "doesn't": "does not", "don't": "do not", "didn't": "did not",
}
_DIRECTIONS = {
    "increase": "increase", "raise": "increase", "decrease": "decrease", "lower": "decrease",
    "reduce": "decrease", "improve": "improve", "worsen": "worsen", "degrade": "worsen",
}


def _normalized(value):
    raw = normalize("NFKC", value).casefold().strip().rstrip(".").replace("’", "'")
    return " ".join(_CONTRACTIONS.get(word, word) for word in raw.split())


def _opposes(left, right):
    """Compare explicit predicates only when their surrounding qualifications match."""
    a, b = _normalized(left), _normalized(right)
    if any(re.search(r"[?;]|\b(?:may|might|could|possibly|sometimes|if|unless|whether)\b", s) for s in (a, b)):
        return False
    if " not " in a and " not " in b:
        return False
    if _legacy_opposes(a, b):
        return True
    # "X improves Y" vs "X doesn't improve Y". Keep subject and object
    # verbatim, including any dataset, metric, time or cohort qualification.
    for positive, negative in ((a, b), (b, a)):
        if " not " in positive or negative.count(" not ") != 1:
            continue
        subject, _, tail = negative.partition(" does not ")
        verb, _, obj = tail.partition(" ")
        if subject and obj and verb in _DIRECTIONS:
            return any(positive == f"{subject} {base}s {obj}"
                       for base, direction in _DIRECTIONS.items() if direction == _DIRECTIONS[verb])
    return False


def _resolve_accuracy(left, right, measurements):
    """Settle only a directly measured development predicate on an identical recipe and cohort."""
    a, b = (measurements.get(entry["id"]) for entry in (left, right))
    if not isinstance(a, dict) or a != b:
        return None
    if not all(isinstance(a.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", a[key])
               for key in ("cohort_sha256", "candidate_sha256")):
        return None
    total, baseline, candidate = (a.get(key) for key in ("case_count", "baseline_correct", "candidate_correct"))
    if not (all(type(n) is int for n in (total, baseline, candidate))
            and total > 0 and 0 <= baseline <= total and 0 <= candidate <= total):
        return None
    if a.get("status") != ("development_gain" if candidate > baseline else "no_development_gain"):
        return None
    predicates = []
    for entry in (left, right):
        predicate = re.fullmatch(
            r"(?:the )?candidate(?:'s)? development accuracy is (not )?(higher|lower) than (?:the )?baseline",
            _normalized(entry["hypothesis"]),
        )
        if not predicate:
            return None
        negated, direction = predicate.groups()
        measured = candidate > baseline if direction == "higher" else candidate < baseline
        predicates.append(measured != bool(negated))
    if sum(predicates) != 1:
        return None
    return {"kind": "development_accuracy", "status": "resolved", "measurement_sha256": fingerprint(a),
            "supported_entry_id": (left if predicates[0] else right)["id"]}


def _source_changed(left, right):
    previous = {p["id"]: p for p in left["matched_sources"]}
    return any(p["id"] in previous and previous[p["id"]] != p for p in right["matched_sources"])


def validate_resolutions(memory, audits):
    """Recompute v2 decisions from ordered audit rows, including the absence of a decision."""
    if not isinstance(memory, dict) or memory.get("version") != 2 or not isinstance(audits, list):
        return False
    entries = memory.get("entries")
    if not isinstance(entries, list) or len(entries) != len(audits):
        return False
    measurements = {}
    indices = {}
    expected = []
    try:
        for entry, audit in zip(entries, audits, strict=True):
            if not isinstance(entry, dict) or not isinstance(audit, dict):
                return False
            agent = entry["specialist_id"]
            if agent != audit["specialist_id"] or entry["title"] != audit["approach"]:
                return False
            index = indices.get(agent, 0)
            indices[agent] = index + 1
            if entry["id"] != fingerprint([index, {k: v for k, v in entry.items() if k != "id"}]):
                return False
            if audit.get("experiment_executed") is True:
                measurements[entry["id"]] = audit.get("experiment")
        for left, right in combinations(entries, 2):
            if _source_changed(left, right) or not _opposes(left["hypothesis"], right["hypothesis"]):
                continue
            resolution = _resolve_accuracy(left, right, measurements)
            if resolution:
                expected.append({"entry_ids": [left["id"], right["id"]], **resolution})
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
    return memory.get("resolutions") == expected


def snapshot(runs, *, version=2):
    """Publish in assignment order at round boundaries, independent of thread timing."""
    entries = []
    if version not in (1, 2):
        raise ValueError("Unsupported study memory version.")
    opposes = _legacy_opposes if version == 1 else _opposes
    claims, measurements = {}, {}
    for agent, spec, sources, result, audits in runs:
        for index, (approach, audit) in enumerate(zip(result.approaches, audits, strict=True)):
            matched = {c["evidence_id"] for c in audit["claims"] if c["quote_matched"]}
            pins = [{"id": s["id"], "version_id": s.get("version_id"),
                     "excerpt_sha256": sha256(s["excerpt"].encode()).hexdigest()}
                    for s in sources if s["id"] in matched]
            entry = {"specialist_id": agent, "role": spec.role, "title": approach.title,
                     "hypothesis": approach.hypothesis, "proposed_test": approach.proposed_test,
                     "open_questions": list(result.open_questions), "matched_sources": pins,
                     "unverified_citations": audit["unverified_citations"]}
            identity = fingerprint([index, entry])
            # Claims remain in the citation audit. References identify the exact
            # disputed statements without copying quotes into later prompts.
            claims[identity] = audit["claims"]
            if version == 2 and audit.get("experiment_executed") is True:
                measurements[identity] = audit.get("experiment")
            entries.append({"id": identity, **entry})
    conflicts, resolutions = [], []
    for left, right in combinations(entries, 2):
        issue = {"entry_ids": [left["id"], right["id"]], "status": "unresolved"}
        if _source_changed(left, right):
            conflicts.append(issue | {"kind": "source_changed"})
            continue
        if opposes(left["hypothesis"], right["hypothesis"]):
            resolution = _resolve_accuracy(left, right, measurements) if version == 2 else None
            if not resolution:
                conflicts.append(issue | {"kind": "opposing_statements"})
                continue
            resolutions.append(issue | resolution)
        # A measured hypothesis never settles a separate disagreement in claims.
        pair = next(([a["claim"], b["claim"]] for a in claims[left["id"]] for b in claims[right["id"]]
                     if opposes(a["claim"], b["claim"])), None)
        if pair:
            conflicts.append(issue | {"kind": "opposing_statements", "statements": pair})
    memory = {"entries": entries, "conflicts": conflicts}
    if version == 2:
        memory.update(version=version, resolutions=resolutions)
    return memory


def recall(memory, parent, question, *, criteria=()):
    """Place disputed findings and the parent first when the context must shrink."""
    disputed = {key for issue in memory["conflicts"] for key in issue["entry_ids"]}
    terms = set(re.findall(r"\w+", question.casefold()))

    def priority(entry):
        words = set(re.findall(r"\w+", entry["hypothesis"].casefold()))
        if not criteria:
            return entry["id"] in disputed, entry["specialist_id"] == parent, len(words & terms)
        words.update(re.findall(r"\w+", " ".join([
            entry["title"], entry["proposed_test"], *entry["open_questions"]]).casefold()))
        coverage = sum(bool(words & set(re.findall(r"\w+", criterion.casefold()))) for criterion in criteria)
        return (entry["id"] in disputed, entry["specialist_id"] == parent, len(words & terms),
                coverage, len(entry["matched_sources"]), -entry["unverified_citations"])

    ordered = sorted(memory["entries"], key=priority, reverse=True)
    if criteria:
        # Prefer distinct leads in bounded context. Keep duplicates and all
        # conflict records intact in durable memory; move equivalent leads last.
        seen, unique, repeated = set(), [], []
        for entry in ordered:
            identity = fingerprint({key: entry[key] for key in (
                "hypothesis", "proposed_test", "open_questions", "matched_sources", "unverified_citations")})
            if entry["id"] in disputed or entry["specialist_id"] == parent or identity not in seen:
                unique.append(entry)
            else:
                repeated.append(entry)
            seen.add(identity)
        ordered = unique + repeated
    leads = []
    for entry in ordered:
        lead = entry | {"disputed": entry["id"] in disputed}
        for issue in memory["conflicts"]:
            if issue.get("statements") and entry["id"] in issue["entry_ids"]:
                lead["disputed_claim"] = issue["statements"][issue["entry_ids"].index(entry["id"])]
                break
        leads.append(lead)
    return leads
