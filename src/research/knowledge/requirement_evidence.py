"""Match reviewed needs to scoped excerpts without granting access to resources."""

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Callable

from ..kernel.research_contracts import ReviewedObjective
from .public_references import collect_public_references, discover_scholarly_abstracts


def _instructions(plan):
    review = plan.get("objective_understanding") or {}
    interpretation = review.get("interpretation", {})
    return [
        plan.get("objective", ""), *plan.get("constraints", []),
        *interpretation.get("declared_constraints", []),
        *interpretation.get("explicit_constraint_quotes", []),
        *(item["answer"] for item in review.get("clarification_answers", [])),
    ]


def public_lookup_restricted(plan, *, adaptive=False):
    """Explicit user restrictions can narrow an approved read, never authorize one."""
    instructions = _instructions(plan)
    if adaptive:
        instructions = [" ".join(item.casefold().split()) for item in instructions]
        if any(re.search(
            r"\b(?:offline|air[- ]gapped|no downloads?|no outbound (?:requests?|access)|"
            r"(?:use |rely on )?only (?:the )?(?:project|uploaded|local|supplied|provided) "
            r"(?:data(?:sets?)?|files?|documents?|references?|sources?|records?)|"
            r"(?:project|local|supplied|provided|uploaded) (?:data(?:sets?)?|records?) only|"
            r"(?:no|without|avoid|never|do not|don['’]t) (?:any )?(?:public|external|online) "
            r"(?:datasets?|requests?|searches|websites?|sites?|resources?|pages?|downloads?))\b",
            item,
        ) for item in instructions):
            return True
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


def _approved_selection(plan, hosts, focus, terms):
    """Rank existing hosts from unresolved needs, using project context to resolve generic terms."""
    def named(text):
        words = set(re.findall(r"[a-z0-9]{4,}", text.casefold()))
        return {host for host in hosts if words.intersection(host.casefold().split(".")[:-1])}

    project = " ".join(_instructions(plan)).casefold()
    excluded = set()
    for host in hosts:
        for label in host.split(".")[:-1]:
            if len(label) >= 4 and re.search(
                r"\b(?:avoid|exclude|without|never|no|do not|don['’]t) (?:use |access |read |visit |search )?"
                r"(?:https://)?(?:www\.)?" + re.escape(label) + r"\b", project,
            ):
                excluded.add(host)
    available = hosts - excluded
    if any(url.startswith("https://") for url in plan.get("external_references", ())):
        return available, terms or plan.get("objective", "")
    selected = named(terms)
    if not selected:
        # A general requirement such as "recovery guarantees" needs the
        # project's subject to pick relevant passages and follow-up links.
        selected = named(project)
        terms = " ".join(filter(None, (terms, plan.get("objective", ""))))
    elif any(not named(f"{need.resource} {need.purpose}") for need in focus):
        selected.update(named(project))
    return available.intersection(selected) if selected else available, terms


@dataclass(frozen=True)
class ApprovedReferenceReader:
    """Use missing requirements for local ranking within the existing host and read limits."""
    plan: dict
    hosts: frozenset[str]
    alive: Callable[[], bool]

    def __call__(self, missing=(), *, adaptive=False):
        if public_lookup_restricted(self.plan, adaptive=adaptive):
            return [], []
        urls = self.plan.get("external_references", [])
        focus = [need for need in missing if need.required] or missing
        terms = " ".join(f"{need.resource} {need.purpose}" for need in focus)
        hosts = self.hosts
        if adaptive:
            hosts, terms = _approved_selection(self.plan, hosts, focus, terms)
        elif terms and not any(url.startswith("https://") for url in urls):
            # A named host only narrows the trusted set. Never derive a URL from a need.
            words = set(re.findall(r"[a-z0-9]{4,}", terms.casefold()))
            named = {host for host in hosts if words.intersection(host.casefold().split(".")[:-1])}
            if named:
                hosts = named
        # Only the approved public reader can search an explicitly enabled
        # index. Send reviewed literature names, not the whole objective,
        # private passages, constraints, or evaluation inputs.
        literature = [need.resource for need in focus if getattr(need, "kind", None) == "literature"]
        if literature and "api.crossref.org" in hosts and not urls:
            evidence, issues = discover_scholarly_abstracts(literature, hosts, alive=self.alive)
            if evidence:
                return evidence, issues
            remaining = hosts - {"api.crossref.org"}
            pages, failures = collect_public_references(urls, remaining,
                objective=terms or self.plan["objective"], alive=self.alive)
            return pages, issues + failures
        return collect_public_references(urls, hosts, objective=terms or self.plan["objective"], alive=self.alive)


def _terms(text):
    words = set(re.findall(r"[^\W_]{3,}", text.casefold())) - {
        "and", "the", "for", "with", "that", "from", "this", "are", "can", "how", "use",
        "data", "source", "sources", "evidence", "reference", "documentation", "research",
    }
    # Treat e.g. "agent" and "agents" as one hit without counting both.
    return {word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "is", "us"))
            else word for word in words}


def accepts_excerpt(need):
    # A document about an asset cannot establish that the asset was prepared.
    return getattr(need, "kind", None) in (None, "literature", "public_reference", "project_knowledge")


def _score(need, source, *, adaptive=False, objective=""):
    kind = getattr(need, "kind", None)
    if not accepts_excerpt(need) or (kind == "project_knowledge" and not source.get("version_id")):
        return 0
    url = source.get("url")
    if kind == "public_reference" and not (source.get("retrieved_at") and isinstance(url, str) and url.startswith("https://")):
        return 0
    words = _terms(source["excerpt"])
    specific = _terms(need.resource)
    overlap = words & specific
    purpose = words & _terms(need.purpose)
    if (specific and not overlap) or len(overlap | purpose) < min(2, len(specific) or 2):
        return 0
    score = 2 * len(overlap) + len(purpose)
    if not adaptive:
        return score
    # Generic purpose words cannot compensate for a different named resource.
    # Prefer exact resource overlap, then purpose and project relevance.
    if len(specific) > 1 and len(overlap) < 2:
        return 0
    return (len(overlap), len(purpose), len(_terms(objective) & words))


def _valid(source):
    text = source.get("excerpt")
    return (bool(source.get("id")) and isinstance(text, str) and bool(text.strip())
            and sha256(text.encode()).hexdigest() == source.get("excerpt_sha256"))


def acquire_evidence(plan, gather, collect_public, alive, *, adaptive=False, bound=()):
    """Only the worker can supply the scoped index and approved public reader."""
    review = plan.get("objective_understanding")
    needs = ReviewedObjective.model_validate(review).interpretation.needs if review else None
    if public_lookup_restricted(plan, adaptive=adaptive):
        collect_public = None
    scoring = {"adaptive": adaptive, "objective": plan.get("objective", "")}
    if needs is None:
        if adaptive and isinstance(collect_public, ApprovedReferenceReader):
            sources, issues = collect_public(adaptive=True)
        else:
            sources, issues = collect_public() if collect_public else ([], [])
        return {"public_sources": sources, "unresolved_references": issues}

    project = {}
    for index, need in sorted(enumerate(needs), key=lambda pair: not pair[1].required):
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        if (index in bound or not accepts_excerpt(need) or need.kind == "public_reference"
                or any(_score(need, item, **scoring) for item in project.values())):
            continue
        # Search text never becomes a network destination, repository or command.
        query = f"{need.resource} {need.purpose}"[:240]
        hits = gather(f"need-{index}", query)
        ranked = [(_score(need, hit, **scoring), hit) for hit in hits if hit.get("version_id") and _valid(hit)]
        ranked = [item for item in ranked if item[0]]
        if ranked:
            score, best = max(ranked, key=lambda pair: pair[0])
            if score:
                project.setdefault(best["id"], best)

    if not alive():
        raise RuntimeError("The objective lease is no longer active.")
    missing = [need for index, need in enumerate(needs)
               if index not in bound and accepts_excerpt(need) and getattr(need, "kind", None) != "project_knowledge"
               and not any(_score(need, item, **scoring) for item in project.values())]
    public, issues = [], []
    requested = {url for url in plan.get("external_references", []) if url.startswith("https://")}
    read = bool(collect_public and (missing or requested))
    if read:
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        public, issues = (collect_public(missing, adaptive=adaptive) if isinstance(collect_public, ApprovedReferenceReader)
                          else collect_public())
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        public = [source for source in public if _valid(source) and source.get("retrieved_at")
                  and source.get("url", "").startswith("https://")
                  and (source["url"] in requested or any(_score(need, source, **scoring) for need in missing))]

    return {"project_sources": list(project.values()), "public_sources": public,
            "unresolved_references": issues, "resource_matches": match_resources(needs, [*project.values(), *public], **scoring),
            "public_lookup": "attempted" if read else "not_needed" if collect_public else "not_authorized"}


def match_resources(needs, candidates, *, adaptive=False, objective=""):
    unique = {source["id"]: source for source in candidates if _valid(source)}
    matches = []
    for need in needs:
        scores = {key: _score(need, source, adaptive=adaptive, objective=objective) for key, source in unique.items()}
        ids = sorted((key for key in scores if scores[key]), key=scores.get, reverse=True)
        matches.append({"resource": need.resource, "required": need.required, "source_ids": ids,
                        "status": "candidate_evidence" if ids else "no_match"})
    return matches
