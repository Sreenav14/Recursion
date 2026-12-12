"""Deterministic study-local projections of completed specialist responses."""

from hashlib import sha256
from itertools import combinations
import re
from unicodedata import normalize

from ..kernel import fingerprint


def _opposes(left, right):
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


def snapshot(runs):
    """Publish in assignment order at round boundaries, independent of thread timing."""
    entries = []
    claims = {}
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
            entries.append({"id": identity, **entry})
    conflicts = []
    for left, right in combinations(entries, 2):
        previous = {p["id"]: p for p in left["matched_sources"]}
        changed = any(p["id"] in previous and previous[p["id"]] != p for p in right["matched_sources"])
        issue = {"entry_ids": [left["id"], right["id"]], "status": "unresolved"}
        if changed:
            conflicts.append(issue | {"kind": "source_changed"})
        elif _opposes(left["hypothesis"], right["hypothesis"]):
            conflicts.append(issue | {"kind": "opposing_statements"})
        else:
            pair = next(([a["claim"], b["claim"]] for a in claims[left["id"]] for b in claims[right["id"]]
                         if _opposes(a["claim"], b["claim"])), None)
            if pair:
                conflicts.append(issue | {"kind": "opposing_statements", "statements": pair})
    return {"entries": entries, "conflicts": conflicts}


def recall(memory, parent, question):
    """Place disputed findings and the parent first when the context must shrink."""
    disputed = {key for issue in memory["conflicts"] for key in issue["entry_ids"]}
    terms = set(re.findall(r"\w+", question.casefold()))

    def priority(entry):
        words = set(re.findall(r"\w+", entry["hypothesis"].casefold()))
        return entry["id"] in disputed, entry["specialist_id"] == parent, len(words & terms)

    leads = []
    for entry in sorted(memory["entries"], key=priority, reverse=True):
        lead = entry | {"disputed": entry["id"] in disputed}
        for issue in memory["conflicts"]:
            if issue.get("statements") and entry["id"] in issue["entry_ids"]:
                lead["disputed_claim"] = issue["statements"][issue["entry_ids"].index(entry["id"])]
                break
        leads.append(lead)
    return leads
