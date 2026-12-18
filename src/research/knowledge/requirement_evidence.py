"""Match reviewed needs to scoped excerpts without granting access to resources."""

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Callable
from urllib.parse import quote, urlsplit

from ..kernel.research_contracts import ReviewedObjective
from .brave_search import SearchUnavailable
from .public_references import (
    _approved_url, collect_public_references, discover_scholarly_abstracts, public_query_allowed,
)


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
    if any(excluded for _, excluded in _user_link_clauses(plan)):
        # Do not rediscover an explicitly forbidden URL through another query.
        return True
    if adaptive:
        instructions = [" ".join(item.casefold().split()) for item in instructions]
        if any(re.search(
            r"\b(?:offline|air[- ]gapped|no downloads?|no outbound (?:requests?|access)|"
            r"(?:use |rely on )?only (?:the )?(?:project|uploaded|local|supplied|provided) "
            r"(?:data(?:sets?)?|files?|documents?|references?|sources?|records?)|"
            r"(?:project|local|supplied|provided|uploaded) (?:data(?:sets?)?|records?) only|"
            r"(?:no|without|avoid|never|do not|don['â€™]t) (?:any )?(?:public|external|online) "
            r"(?:datasets?|requests?|searches|websites?|sites?|resources?|pages?|downloads?))\b",
            item,
        ) for item in instructions):
            return True
    restricted = re.compile(
        r"\b(?:offline only|work offline|stay offline|offline research|local[- ]only|"
        r"(?:project|local|provided|uploaded) (?:sources|documents|references|files) only|"
        r"(?:only use|use only) (?:the )?(?:project|local|provided|uploaded) (?:sources|documents|references|files)|"
        r"(?:no|without|avoid|never|do not|don['â€™]t) (?:(?:use|access|search|browse|fetch|read) )?"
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
                r"\b(?:avoid|exclude|without|never|no|do not|don['â€™]t) (?:use |access |read |visit |search )?"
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


def _user_link_clauses(plan):
    review = plan.get("objective_understanding") or {}
    fields = [plan.get("objective", ""), *(item["answer"] for item in review.get("clarification_answers", []))]
    for field in fields:
        for match in re.finditer(r"""https://[^\s<>"'\x60]+""", field):
            clause = re.split(r"[.!?;]\s|\n", field[:match.start()])[-1]
            # A source can be excluded on either side of the literal link.
            tail = "" if match.group().endswith((".", "!", "?", ";")) else field[match.end():]
            clause += " " + re.split(r"[.!?;]\s|\n", tail, maxsplit=1)[0]
            url = match.group().rstrip(".,;:)]}")
            yield url, bool(re.search(r"\b(?:no|not|without|avoid|exclude|never|don['\u2019]t)\b", clause, re.I))


def _literal_public_urls(plan, hosts):
    """Only original user text can supply literal destinations."""
    found = {}
    for url, excluded in _user_link_clauses(plan):
        if excluded:
            continue
        try:
            _approved_url(url, hosts)
        except ValueError:
            continue
        found.setdefault(url, None)
    return list(found)[:3]


def _source_only_urls(plan):
    """Recognize explicit source-only instructions tied to a user-supplied link."""
    review = plan.get("objective_understanding") or {}
    fields = [plan.get("objective", ""), *(item["answer"] for item in review.get("clarification_answers", []))]
    exclusive = re.compile(
        r"^\s*(?:(?:please|then)\s+)?(?:use|using|read|reading|cite|citing|"
        r"(?:rely|relying)\s+on|(?:base|basing)\s+(?:the|your)\s+(?:answer|analysis|report)\s+on)"
        r"\s+(?:only|exclusively)\b|^\s*only\s+(?:use|read|cite|rely\s+on)\b", re.I)
    pinned = {}
    for field in fields:
        for clause in re.split(r"[.!?;]\s|\n", field):
            if not exclusive.search(clause):
                continue
            for url, excluded in _user_link_clauses({"objective": clause}):
                if not excluded:
                    pinned.setdefault(url, None)
    return tuple(pinned)[:3]


def _direct_public_urls(plan, hosts):
    pinned = _source_only_urls(plan)
    if pinned:
        return list(pinned)
    explicit = plan.get("external_references", [])
    literal = _literal_public_urls(plan, hosts)
    return list(dict.fromkeys([*explicit, *literal]))[:3]


def _passage_goals_from_checks(checks):
    """Use substantive checks as local ranking hints, not coverage claims."""
    meta = set(
        "answer cite clear clearly concise compare correct describe determine discuss distinguish explain "
        "findings format identify include list outline provide report reported response show state summarize "
        "summary support unsupported accurate accuracy relevant reference references source sources "
        "citation citations claims claim evidence verify verified use uses only specific specified documentation "
        "link links url urls exact excerpts excerpt quotation quotations brief separate separately "
        "with and the for from that this each check checks two any result results identified "
        "under words beyond".split()
    )
    goals = {}
    for check in checks[:12]:
        if not isinstance(check, str):
            continue
        check = re.sub(r"https?://\S+", "", check[:600])
        words = re.findall(r"[a-z]{3,}[a-z0-9]*", check.casefold())
        topical = tuple(dict.fromkeys(word for word in words if word not in meta))
        if len(topical) >= 2:
            goals.setdefault(frozenset(topical), " ".join(topical))
        if len(goals) == 3:
            break
    return tuple(goals.values())


def _ordered_objective_passage_goals(objective):
    # Only explicit, separately ordered clauses. Do not infer topics from arbitrary prose.
    checks = re.split(r"(?:^|[.!?;]\s+|\n)\s*(?:first|second|third)[,:]\s+", objective[:6000], flags=re.I)
    return _passage_goals_from_checks(checks[1:])

@dataclass(frozen=True)
class ApprovedReferenceReader:
    """Use missing requirements for local ranking within the existing host and read limits."""
    plan: dict
    hosts: frozenset[str]
    alive: Callable[[], bool]
    search: Callable[[str], list[str]] | None = None
    discovery_provider: str | None = None

    def _discovered_urls(self, queries, allowed_hosts):
        """Search once per unique reviewed term; never copy query text into diagnostics."""
        if self.search is None or not allowed_hosts:
            return [], []
        found, issues = [], []
        for query in queries[:3]:
            if not self.alive():
                raise RuntimeError("The objective lease is no longer active.")
            try:
                candidates = self.search(query)
            except SearchUnavailable as error:
                issues.append({"url": "[web search]", "reason": str(error)})
                break
            except Exception:
                issues.append({"url": "[web search]", "reason": "search_unavailable"})
                break
            if not isinstance(candidates, list):
                issues.append({"url": "[web search]", "reason": "search_unreadable"})
                break
            accepted = False
            for candidate in candidates[:20]:
                if not isinstance(candidate, str):
                    continue
                try:
                    parsed = urlsplit(candidate)
                    if (parsed.scheme == "https" and parsed.hostname in allowed_hosts
                            and parsed.username is None and parsed.password is None
                            and parsed.port in (None, 443) and not parsed.query and not parsed.fragment
                            and "\\" not in candidate and len(candidate) <= 1000
                            and not any(ord(char) < 32 for char in candidate)):
                        accepted = True
                        if candidate not in found:
                            found.append(candidate)
                except ValueError:
                    continue
                if len(found) >= 3:
                    return found, issues
            if not accepted:
                issues.append({"url": "[web search]", "reason":
                               "search_no_approved_hits" if candidates else "search_no_matches"})
        return found, issues

    def __call__(self, missing=(), *, adaptive=False):
        if public_lookup_restricted(self.plan, adaptive=adaptive):
            return [], []
        urls = _direct_public_urls(self.plan, self.hosts)
        focus = [need for need in missing if need.required] or missing
        terms = " ".join(f"{need.resource} {need.purpose}" for need in focus)
        hosts = self.hosts
        if adaptive:
            permitted = hosts
            hosts, terms = _approved_selection(self.plan | {"external_references": urls}, hosts, focus, terms)
            if not urls and any(getattr(need, "kind", None) == "literature" for need in focus):
                scholarly, _ = _approved_selection(self.plan, permitted, focus, "crossref")
                hosts = hosts | (scholarly & {"api.crossref.org"})
        elif terms and not any(url.startswith("https://") for url in urls):
            # A named host only narrows the trusted set. Never derive a URL from a need.
            words = set(re.findall(r"[a-z0-9]{4,}", terms.casefold()))
            named = {host for host in hosts if words.intersection(host.casefold().split(".")[:-1])}
            if named:
                hosts = named
        # Only the approved public reader can search an explicitly enabled
        # index. Send reviewed literature names, not the whole objective,
        # private passages, constraints, or evaluation inputs.
        reviewed = (self.plan.get("objective_understanding") or {}).get("interpretation", {}).get("needs", ())
        approved = {(item.get("kind"), item["resource"]) for item in reviewed}
        issues, literature, web = [], [], []
        for need in focus if not urls else ():
            kind = getattr(need, "kind", None)
            if kind not in ("literature", "public_reference"):
                continue
            if ((kind, need.resource) not in approved
                    or not public_query_allowed(need.resource)):
                issues.append({"url": "[public search]", "reason": "search_blocked_before_dispatch"})
                continue
            if kind == "literature" and "api.crossref.org" in hosts:
                literature.append(need.resource)
            else:
                web.append(need.resource)
        if issues and not (web or literature):
            return [], issues
        remaining = hosts - {"api.crossref.org"} if literature else hosts
        queries = list(dict.fromkeys(web + literature))
        discovered, failures = self._discovered_urls(queries, remaining)
        issues.extend(failures)
        abstracts, reserved = [], 0
        if literature:
            queries = list(dict.fromkeys(literature))[:2 if remaining and (web or discovered) else 3]
            reserved = len(queries)
            abstracts, failures = discover_scholarly_abstracts(queries, hosts, alive=self.alive)
            issues.extend(failures)
            if not remaining or reserved == 3 or (abstracts and not web and not discovered):
                return abstracts, issues
        page_terms = " ".join(f"{need.resource} {need.purpose}" for need in focus
                              if getattr(need, "kind", None) != "literature")
        passage_goals = tuple(dict.fromkeys(need.resource for need in focus))
        source_only = bool(_source_only_urls(self.plan))
        if source_only and len(passage_goals) == 1:
            review = (self.plan.get("objective_understanding") or {}).get("interpretation", {})
            explicit_goals = _ordered_objective_passage_goals(self.plan["objective"])
            if len(explicit_goals) < 2:
                explicit_goals = _passage_goals_from_checks(review.get("success_criteria", ()))
            if len(explicit_goals) > 1:
                passage_goals = explicit_goals
        options = {"passage_goals": passage_goals} if len(passage_goals) > 1 else {}
        if source_only:
            options["follow_links"] = False
        pages, failures = collect_public_references(
            [*urls, *discovered], remaining, objective=page_terms or terms or self.plan["objective"],
            alive=self.alive, read_limit=3 - reserved, **options)
        if self.discovery_provider:
            leads = set(discovered)
            pages = [(page | {"discovery_provider": self.discovery_provider}) if page.get("url") in leads else page
                     for page in pages]
            failures = [(failure | {"discovery_provider": self.discovery_provider}) if failure.get("url") in leads else failure
                        for failure in failures]
        return (abstracts[:reserved] + pages + abstracts[reserved:])[:3], issues + failures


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


def _literature_provenance(source):
    # Only trusted readers populate these metadata. A text match or uploaded
    # document version alone is not scholarly provenance.
    url = source.get("url")
    if not isinstance(url, str) or not source.get("retrieved_at"):
        return False
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.port not in (None, 443)
                or parsed.query or parsed.fragment):
            return False
    except ValueError:
        return False
    if source.get("source_kind") == "publisher_deposited_abstract":
        doi = source.get("doi")
        return (parsed.hostname == "api.crossref.org" and isinstance(doi, str)
                and bool(re.fullmatch(r"10\.[0-9]{4,9}/[^\s?#<>\\]+", doi))
                and parsed.path == "/works/" + quote(doi, safe="/"))
    if source.get("source_kind") == "pdf_extracted_passage":
        digest = source.get("document_sha256")
        page, total = source.get("page_number"), source.get("extracted_pages")
        return (isinstance(digest, str) and bool(re.fullmatch(r"[0-9a-f]{64}", digest))
                and type(page) is int and type(total) is int and 1 <= page <= total)
    return False


def _requires_full_text(need):
    full_text = r"(?:full[- ]texts?|(?:full|complete|entire) (?:article|paper|publication))"
    if re.search(r"\babstracts?\s+(?:(?:is|are)\s+)?(?:acceptable|sufficient|fine|allowed|only)\b",
                 f"{need.resource} {need.purpose}", re.I):
        return False
    for text, pattern in (
        (need.resource, rf"\b{full_text}\b"),
        (need.purpose, rf"\b(?:require|read|inspect|consult|retrieve|extract from)\s+(?:the )?{full_text}\b"),
    ):
        for clause in re.split(r"[.!?;\n]", text):
            if re.search(pattern, clause, re.I) and not re.search(
                rf"\b(?:no|not|never|without|exclude|avoid|skip|don['\u2019]t)\b[^,]*\b{full_text}\b"
                r"|\b(?:if|when|where)\s+(?:(?:it|they)\s+(?:is|are)\s+)?(?:publicly\s+)?available\b"
                r"|\b(?:optional|not required)\b", clause, re.I,
            ):
                return True
    return False


def _score(need, source, *, adaptive=False, objective="", lead=False):
    kind = getattr(need, "kind", None)
    if not accepts_excerpt(need) or (kind == "project_knowledge" and not source.get("version_id")):
        return 0
    url = source.get("url")
    if kind == "public_reference" and not (source.get("retrieved_at") and isinstance(url, str) and url.startswith("https://")):
        return 0
    if kind == "literature" and not lead:
        if not _literature_provenance(source):
            return 0
        # Abstracts can guide discovery, not satisfy an explicitly requested
        # full-text source. A PDF passage is still only candidate evidence.
        if source.get("source_kind") == "publisher_deposited_abstract" and _requires_full_text(need):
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
    if not isinstance(source, dict):
        return False
    identity, text = source.get("id"), source.get("excerpt")
    if not isinstance(identity, str) or not identity.strip() or not isinstance(text, str) or not text.strip():
        return False
    try:
        return sha256(text.encode()).hexdigest() == source.get("excerpt_sha256")
    except UnicodeEncodeError:
        return False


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

    pinned = _source_only_urls(plan)
    project = {}
    for index, need in sorted(enumerate(needs), key=lambda pair: not pair[1].required):
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        if (pinned or index in bound or not accepts_excerpt(need) or need.kind == "public_reference"
                or any(_score(need, item, **scoring) for item in project.values())):
            continue
        # Search text never becomes a network destination, repository or command.
        query = f"{need.resource} {need.purpose}"[:240]
        hits = gather(f"need-{index}", query)
        ranked = [(_score(need, hit, **scoring), hit) for hit in hits if hit.get("version_id") and _valid(hit)]
        ranked = [item for item in ranked if item[0]]
        if not ranked and need.kind == "literature":
            ranked = [(score, hit) for hit in hits if hit.get("version_id") and _valid(hit)
                      and (score := _score(need, hit, lead=True, **scoring))]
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
    requested = set(pinned) if pinned else {url for url in plan.get("external_references", []) if url.startswith("https://")}
    if isinstance(collect_public, ApprovedReferenceReader):
        requested.update(_direct_public_urls(plan, collect_public.hosts))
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
                  and (source["url"] in requested or any(_score(need, source, lead=True, **scoring) for need in missing))]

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
