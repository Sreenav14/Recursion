"""Match reviewed needs to scoped excerpts without granting access to resources."""

from hashlib import sha256
import re

from ..kernel.research_contracts import ReviewedObjective


def _terms(text):
    words = set(re.findall(r"[^\W_]{3,}", text.casefold())) - {
        "and", "the", "for", "with", "that", "from", "this", "are", "can", "how", "use",
        "data", "source", "sources", "evidence", "reference", "documentation", "research",
    }
    # Treat e.g. "agent" and "agents" as one hit without counting both.
    return {word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "is", "us"))
            else word for word in words}


def _score(need, source):
    words = _terms(source["excerpt"])
    specific = _terms(need.resource)
    overlap = words & specific
    purpose = words & _terms(need.purpose)
    if (specific and not overlap) or len(overlap | purpose) < min(2, len(specific) or 2):
        return 0
    return 2 * len(overlap) + len(purpose)


def _valid(source):
    text = source.get("excerpt")
    return (bool(source.get("id")) and isinstance(text, str) and bool(text.strip())
            and sha256(text.encode()).hexdigest() == source.get("excerpt_sha256"))


def acquire_evidence(plan, gather, collect_public, alive):
    """Only the worker can supply the scoped index and approved public reader."""
    review = plan.get("objective_understanding")
    needs = ReviewedObjective.model_validate(review).interpretation.needs if review else None
    if needs is None:
        sources, issues = collect_public() if collect_public else ([], [])
        return {"public_sources": sources, "unresolved_references": issues}

    project = {}
    for index, need in sorted(enumerate(needs), key=lambda pair: not pair[1].required):
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        if any(_score(need, item) for item in project.values()):
            continue
        # Search text never becomes a network destination, repository or command.
        query = f"{need.resource} {need.purpose}"[:240]
        hits = gather(f"need-{index}", query)
        ranked = [(_score(need, hit), hit) for hit in hits if hit.get("version_id") and _valid(hit)]
        if ranked:
            score, best = max(ranked, key=lambda pair: pair[0])
            if score:
                project.setdefault(best["id"], best)

    if not alive():
        raise RuntimeError("The objective lease is no longer active.")
    missing = [need for need in needs if not any(_score(need, item) for item in project.values())]
    public, issues = [], []
    requested = any(url.startswith("https://") for url in plan.get("external_references", []))
    read = bool(collect_public and (missing or requested))
    if read:
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        public, issues = collect_public()
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        public = [source for source in public if _valid(source) and source.get("retrieved_at")
                  and source.get("url", "").startswith("https://")
                  and (requested or any(_score(need, source) for need in missing))]

    return {"project_sources": list(project.values()), "public_sources": public,
            "unresolved_references": issues, "resource_matches": match_resources(needs, [*project.values(), *public]),
            "public_lookup": "attempted" if read else "not_needed" if collect_public else "not_authorized"}


def match_resources(needs, candidates):
    unique = {source["id"]: source for source in candidates if _valid(source)}
    matches = []
    for need in needs:
        scores = {key: _score(need, source) for key, source in unique.items()}
        ids = sorted((key for key in scores if scores[key]), key=scores.get, reverse=True)
        matches.append({"resource": need.resource, "required": need.required, "source_ids": ids,
                        "status": "candidate_evidence" if ids else "no_match"})
    return matches
