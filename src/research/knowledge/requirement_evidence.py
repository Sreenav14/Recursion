"""Match reviewed needs to scoped excerpts without granting access to resources."""

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Callable

from ..kernel.research_contracts import ReviewedObjective
from .public_references import collect_public_references


def public_lookup_restricted(plan):
    """Explicit user restrictions can narrow an approved read, never authorize one."""
    review = plan.get("objective_understanding") or {}
    interpretation = review.get("interpretation", {})
    instructions = [
        plan.get("objective", ""), *plan.get("constraints", []),
        *interpretation.get("declared_constraints", []),
        *interpretation.get("explicit_constraint_quotes", []),
        *(item["answer"] for item in review.get("clarification_answers", [])),
    ]
    restricted = re.compile(
        r"\b(?:offline only|work offline|stay offline|offline research|local[- ]only|"
        r"(?:project|local|provided|uploaded) (?:sources|documents|references|files) only|"
        r"(?:only use|use only) (?:the )?(?:project|local|provided|uploaded) (?:sources|documents|references|files)|"
        r"(?:no|without|avoid|never|do not|don['’]t) (?:(?:use|access|search|browse|fetch|read) )?"
        r"(?:the )?(?:web|internet|network|(?:online|external|public) (?:access|sources|references|research|"
        r"search|requests|calls|downloads|documents|data|lookups)))\b",
        re.I,
    )
    return any(text.strip().casefold() == "offline" or restricted.search(text) for text in instructions)


@dataclass(frozen=True)
class ApprovedReferenceReader:
    """Use missing requirements for local ranking within the existing host and read limits."""
    plan: dict
    hosts: frozenset[str]
    alive: Callable[[], bool]

    def __call__(self, missing=()):
        if public_lookup_restricted(self.plan):
            return [], []
        urls = self.plan.get("external_references", [])
        focus = [need for need in missing if need.required] or missing
        terms = " ".join(f"{need.resource} {need.purpose}" for need in focus)
        hosts = self.hosts
        if terms and not any(url.startswith("https://") for url in urls):
            # A named host only narrows the trusted set. Never derive a URL from a need.
            words = set(re.findall(r"[a-z0-9]{4,}", terms.casefold()))
            named = {host for host in hosts if words.intersection(host.casefold().split(".")[:-1])}
            if named:
                hosts = named
        return collect_public_references(urls, hosts, objective=terms or self.plan["objective"], alive=self.alive)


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
    if public_lookup_restricted(plan):
        collect_public = None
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
    requested = {url for url in plan.get("external_references", []) if url.startswith("https://")}
    read = bool(collect_public and (missing or requested))
    if read:
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        public, issues = (collect_public(missing) if isinstance(collect_public, ApprovedReferenceReader)
                          else collect_public())
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        public = [source for source in public if _valid(source) and source.get("retrieved_at")
                  and source.get("url", "").startswith("https://")
                  and (source["url"] in requested or any(_score(need, source) for need in missing))]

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
