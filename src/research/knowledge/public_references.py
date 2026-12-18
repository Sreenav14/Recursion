"""Read approved public HTTPS references and discover related same-host pages."""

from bisect import bisect_left
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import re
import socket
from urllib.parse import quote, urlencode, urljoin, urlsplit

MAX_RESPONSE_BYTES = 131_072


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []
        self.links = []
        self.anchor = None
        self.navigation = []
        self.main = []
        self.content = []
        self.paragraphs = []
        self.in_paragraph = False

    def handle_starttag(self, tag, attrs):
        if tag in {"style", "script", "template", "noscript", "svg"}:
            self.hidden.append(tag)
        if self.hidden:
            return
        if tag in {"main", "article"}:
            self.main.append(tag)
        if tag == "p":
            self.in_paragraph = True
        if tag in {"head", "nav", "footer", "aside", "form"}:
            self.navigation.append(tag)
        if not self.hidden and tag == "a" and len(self.links) < 80:
            href = dict(attrs).get("href")
            if href:
                self.anchor = (href, [])

    def handle_endtag(self, tag):
        if tag == "p":
            self.in_paragraph = False
        if self.main and self.main[-1] == tag:
            self.main.pop()
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if self.navigation and self.navigation[-1] == tag:
            self.navigation.pop()
        if tag == "a" and self.anchor:
            href, label = self.anchor
            self.links.append((href, " ".join(label)[:240]))
            self.anchor = None

    def handle_data(self, data):
        if not self.hidden:
            if not self.navigation and not data.lstrip().startswith(('{"', '[{"')):
                self.parts.append(data)
                if self.main:
                    self.content.append(data)
                if self.in_paragraph:
                    self.paragraphs.append(data)
            if self.anchor:
                self.anchor[1].append(data)


class _ReferenceDenied(ValueError):
    """The destination failed policy checks before a network connection."""


def _approved_url(url, allowed_hosts):
    parsed = urlsplit(url)
    if (len(url) > 1000 or parsed.scheme != "https" or parsed.hostname not in allowed_hosts or parsed.username is not None
            or parsed.password is not None or parsed.port not in (None, 443) or parsed.query or parsed.fragment
            or "\\" in url or any(ord(char) < 32 for char in url)):
        raise _ReferenceDenied("The public reference is outside the approved HTTPS policy.")
    return parsed


def _approved_connection(url, allowed_hosts, *, context=None):
    parsed = _approved_url(url, allowed_hosts)
    addresses = sorted({address[4][0] for address in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)})
    if not addresses or any(not ip_address(address).is_global or ip_address(address).is_multicast for address in addresses):
        raise _ReferenceDenied("The approved host did not resolve exclusively to public addresses.")
    # TLS still verifies the requested hostname. The socket uses the already
    # validated address so a second lookup cannot change the destination.
    return parsed, _PinnedConnection(parsed.hostname, addresses[0], context=context)


def _passage(text, objective):
    """Keep one contiguous, quotable passage within the existing context budget."""
    text = " ".join(text.split())
    if len(text) <= 2200 or not objective:
        return text[:2200]
    terms = set(re.findall(r"[a-z0-9]{4,}", objective.casefold()))
    def score(start):
        return len(terms.intersection(re.findall(r"[a-z0-9]{4,}", text[start:start+2200].casefold())))
    starts = [*range(0, len(text) - 2200, 550), len(text) - 2200]
    start = max(starts, key=score)
    if start and text[start-1] != " ":
        space = text.find(" ", start, start+100)
        if space >= 0:
            start = space + 1
    return text[start:start+2200]


def _html_passages(text, objective, passage_goals):
    """Cover distinct requirements within the existing per-page text budget."""
    text = " ".join(text.split())
    goals = tuple(dict.fromkeys(goal for goal in passage_goals if goal))[:3]
    if len(text) <= 2200 or len(goals) < 2:
        return (_passage(text, objective),)

    width = 2200 // len(goals)
    starts = [*range(0, len(text) - width, max(1, width // 4)), len(text) - width]
    def tokens(value):
        return [word for word in re.findall(r"[a-z0-9]{3,}", value.casefold()) if word not in common]
    common = {"and", "the", "for", "with", "from", "that", "this", "are", "can", "how",
              "use", "page", "source", "evidence", "documentation", "research"}
    windows = []
    for start in starts:
        words = tokens(text[start:start+width])
        windows.append((start, set(words), set(zip(words, words[1:]))))
    chosen = []
    dropped_weak_supplement = False
    for goal in goals:
        goal_tokens = tokens(goal)
        terms = set(goal_tokens)
        goal_pairs = set(zip(goal_tokens, goal_tokens[1:]))
        if not terms:
            continue
        offsets = [match.start() for match in re.finditer(r"[a-z0-9]{3,}", text, re.IGNORECASE)
                   if match.group().casefold() in terms]
        best, rank = None, (0, 0, 0)
        for start, vocabulary, pairs in windows:
            overlap = len(terms & vocabulary)
            if not overlap or any(abs(start - prior) < width for prior in chosen):
                continue
            first, end = bisect_left(offsets, start), bisect_left(offsets, start + width)
            if first == end:
                continue
            # A single loose hit can seed exploration, but should not use
            # a supplemental receipt for a multi-term research goal.
            if chosen and len(terms) > 1 and overlap < 2:
                dropped_weak_supplement = True
                continue
            # Prefer a whole passage rather than putting match terms against its edge.
            margin = min(offsets[first] - start, start + width - offsets[end - 1])
            # Nearby ordered topic terms outrank a bag of scattered matches.
            quality = (len(goal_pairs & pairs), overlap, margin)
            if quality > rank:
                best, rank = start, quality
        if best is not None:
            chosen.append(best)
    if len(chosen) < 2 and not dropped_weak_supplement:
        return (_passage(text, objective),)
    return tuple(text[start:start+width] for start in chosen)


class _ReferenceReadFailed(ValueError):
    def __init__(self, reason, status=None):
        super().__init__(reason)
        self.reason = reason
        self.status = status if type(status) is int and 100 <= status <= 599 else None


def _fetch(url, allowed_hosts, *, objective="", passage_goals=()):
    from .pdf_text import MAX_PDF_BYTES, configured_pdf_extractor, extract_pdf_text

    extractor = configured_pdf_extractor()
    parsed, connection = _approved_connection(url, allowed_hosts)
    with connection:
        accept = "text/plain, text/html" + (", application/pdf" if extractor else "")
        connection.request("GET", parsed.path or "/", headers={"Accept": accept, "Accept-Encoding": "identity"})
        response = connection.getresponse()
        media = response.headers.get_content_type()
        if response.status != 200:
            raise _ReferenceReadFailed("reference_http_status", response.status)
        if media not in ("text/plain", "text/html", "application/pdf"):
            raise _ReferenceReadFailed("reference_media_unsupported")
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise _ReferenceReadFailed("reference_encoding_unsupported")
        if media == "application/pdf":
            if extractor is None:
                raise _ReferenceReadFailed("reference_pdf_extractor_unavailable")
            body = response.read(MAX_PDF_BYTES + 1)
        else:
            # HTML/text references retain the existing bounded-prefix policy.
            body = response.read(MAX_RESPONSE_BYTES)
    if media == "application/pdf":
        try:
            pages = extract_pdf_text(body, extractor)
        except ValueError:
            raise _ReferenceReadFailed("reference_pdf_unreadable") from None
        terms = set(re.findall(r"[a-z0-9]{4,}", objective.casefold()))
        ranked = [(index, _passage(page, objective)) for index, page in enumerate(pages, 1) if page.strip()]
        page, excerpt = max(ranked, key=lambda item: (len(terms & set(re.findall(
            r"[a-z0-9]{4,}", item[1].casefold()))), -item[0]))
        return excerpt, [], {"source_kind": "pdf_extracted_passage", "document_sha256": sha256(body).hexdigest(),
                             "page_number": page, "extracted_pages": len(pages)}
    decoded = body.decode("utf-8", errors="replace")
    links = []
    if media == "text/html":
        parser = _VisibleText()
        parser.feed(decoded)
        paragraphs = " ".join(parser.paragraphs)
        decoded = " ".join(parser.content) or (paragraphs if len(paragraphs.strip()) >= 200 else " ".join(parser.parts))
        if len(body) == MAX_RESPONSE_BYTES and not parser.content and len(paragraphs.strip()) < 200:
            # Large shells can fill the entire read budget before any article content.
            decoded = ""
        links = parser.links
        if passage_goals:
            return _html_passages(decoded, objective, passage_goals), links
    return _passage(decoded, objective), links


class _PinnedConnection(HTTPSConnection):
    def __init__(self, host, address, *, context=None):
        super().__init__(host, timeout=4, context=context)
        self._create_connection = lambda _, timeout, source_address: socket.create_connection(
            (address, 443), timeout, source_address)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _same_host_links(source_url, links, objective):
    source_host = urlsplit(source_url).hostname
    terms = set(re.findall(r"[a-z0-9]{4,}", objective.lower()))
    candidates = []
    for href, label in links:
        try:
            url = urljoin(source_url, href)
            parsed = urlsplit(url)
            words = set(re.findall(r"[a-z0-9]{4,}", (label + " " + parsed.path).lower()))
            match = len(words & terms)
            if (match and parsed.scheme == "https" and parsed.hostname == source_host
                and not (parsed.username or parsed.password or parsed.query or parsed.fragment)):
                candidates.append((-match, url))
        except ValueError:
            continue
    return [url for _, url in sorted(candidates)]


def collect_public_references(urls, allowed_hosts, *, objective="", alive=None, read_limit=3, passage_goals=(),
                              follow_links=True):
    if type(read_limit) is not int or not 0 <= read_limit <= 3:
        raise ValueError("Invalid public read budget")
    evidence, unresolved, extras = [], [], []
    queue = list(dict.fromkeys(url for url in urls if url.startswith("https://")))[:3]
    discover = follow_links and not queue and bool(objective)
    priority = 0
    if discover:
        # Visit named approved hosts before a link from another site can exhaust the read budget.
        words = set(re.findall(r"[a-z0-9]{4,}", objective.casefold()))
        named = sorted(host for host in allowed_hosts if words.intersection(host.split(".")[:-1]))
        priority = len(named)
        hosts = named + sorted(set(allowed_hosts).difference(named))
        queue = [f"https://{host}/" for host in hosts[:3]]
    seen = set()
    while queue and len(seen) < read_limit:
        if alive is not None and not alive():
            raise RuntimeError("The objective lease is no longer active.")
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        priority = max(0, priority - 1)
        try:
            options = {"passage_goals": passage_goals} if passage_goals else {}
            fetched = _fetch(url, allowed_hosts, objective=objective, **options)
            excerpt, links = fetched[:2]
            metadata = fetched[2] if len(fetched) == 3 else {}
        except _ReferenceDenied:
            unresolved.append({"url": "[redacted]", "reason": "reference_policy_denied"})
            continue
        except (HTTPException, OSError, ValueError) as error:
            detail = {"url": url.split("?")[0].split("#")[0] if "@" not in url else "[redacted]",
                      "reason": "reference_unavailable"}
            if isinstance(error, _ReferenceReadFailed):
                detail["reason"] = error.reason
                if error.status is not None:
                    detail["http_status"] = error.status
            elif isinstance(error, TimeoutError):
                detail["reason"] = "reference_timeout"
            elif isinstance(error, (HTTPException, OSError)):
                detail["reason"] = "reference_transport_unavailable"
            unresolved.append(detail)
            continue
        if follow_links and objective and len(seen) < read_limit:
            for link in _same_host_links(url, links, objective)[:2]:
                if link not in seen and link not in queue:
                    if discover:
                        queue.insert(priority, link)
                        break
                    queue.append(link)
        passages = tuple(dict.fromkeys(filter(None, excerpt))) if isinstance(excerpt, tuple) else (excerpt,)
        if not passages or not passages[0]:
            unresolved.append({"url": url, "reason": "no_readable_passage"})
            continue
        retrieved_at = datetime.now(timezone.utc).isoformat()
        for index, passage in enumerate(passages):
            digest = sha256(passage.encode("utf-8")).hexdigest()
            (evidence if index == 0 else extras).append({
                "id": f"public:{digest}", "name": urlsplit(url).hostname, "excerpt": passage,
                "url": url, "retrieved_at": retrieved_at, "excerpt_sha256": digest, **metadata,
            })
    # Reserve one slot per successful page before filling unused slots with
    # additional passages; the independent page-read budget is unchanged.
    return (evidence + extras)[:3], unresolved


def public_query_allowed(query):
    """Reject suspect terms intact rather than sending truncated sensitive fragments."""
    return (isinstance(query, str) and 0 < len(query.strip()) <= 240
            and query.isprintable() and not re.search(
                r"@|://|\\|\b(?:bearer|password|secret|api[_ -]?key|access[_ -]?token)\b|"
                r"\b(?:sk-|ghp_|AKIA)[\w-]{8,}|[\w-]{36,}", query, re.I))


def discover_scholarly_abstracts(queries, allowed_hosts, *, alive):
    """Find publisher-deposited abstracts via a fixed, approved scholarly index.

    Search strings are reviewed public literature requirements, never URLs,
    private source excerpts, credentials, or candidate instructions.
    An index entry is not a full-text review or verification of a claim.
    """
    import json

    host = "api.crossref.org"
    if host not in allowed_hosts:
        return [], []
    evidence, unresolved, seen = [], [], set()
    overflow = []
    for query in list(dict.fromkeys(queries))[:3]:
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        if not public_query_allowed(query):
            unresolved.append({"url": f"https://{host}/works", "reason": "search_policy_denied"})
            continue
        try:
            _, connection = _approved_connection(f"https://{host}/works", allowed_hosts)
            target = "/works?" + urlencode({"query.bibliographic": query, "rows": 3,
                "filter": "has-abstract:true", "select": "DOI,title,abstract,type"})
            with connection:
                connection.request("GET", target, headers={"Accept": "application/json, application/vnd.crossref-api-message+json",
                    "Accept-Encoding": "identity", "User-Agent": "RecursionResearch/1.0"})
                response = connection.getresponse()
                if response.status == 429:
                    unresolved.append({"url": f"https://{host}/works", "reason": "scholarly_rate_limited"})
                    break
                if (response.status != 200 or response.headers.get_content_type() not in (
                        "application/json", "application/vnd.crossref-api-message+json")
                        or response.getheader("Content-Encoding", "identity").lower() != "identity"):
                    raise ValueError("Unexpected scholarly index response.")
                body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ValueError("Scholarly index response exceeded its limit.")
            data = json.loads(body)
            items = data["message"]["items"]
            if not isinstance(items, list):
                raise ValueError("Invalid scholarly index response.")
        except _ReferenceDenied:
            unresolved.append({"url": f"https://{host}/works", "reason": "reference_policy_denied"})
            break
        except (HTTPException, OSError, ValueError, KeyError, TypeError, RecursionError):
            unresolved.append({"url": f"https://{host}/works", "reason": "scholarly_index_unavailable"})
            continue
        if not items:
            unresolved.append({"url": f"https://{host}/works", "reason": "scholarly_no_matches"})
            continue
        first = True
        for item in items[:3]:
            if not isinstance(item, dict):
                continue
            doi = item.get("DOI")
            titles = item.get("title")
            abstract = item.get("abstract")
            if (not isinstance(doi, str) or not re.fullmatch(r"10\.[0-9]{4,9}/[^\s?#<>\\]+", doi)
                    or len(doi) > 240 or doi.casefold() in seen
                    or not isinstance(titles, list) or not titles or not isinstance(titles[0], str)
                    or not isinstance(abstract, str) or not abstract.strip()):
                continue
            # Do not promote title-only hits to research evidence.
            parser = _VisibleText()
            parser.feed(abstract)
            text = " ".join(parser.parts)
            if not text.strip():
                continue
            seen.add(doi.casefold())
            excerpt = _passage(text, query)
            digest = sha256(excerpt.encode("utf-8")).hexdigest()
            (evidence if first else overflow).append({"id": f"public:{digest}", "name": titles[0][:240],
                "excerpt": excerpt, "excerpt_sha256": digest,
                "url": f"https://{host}/works/{quote(doi, safe='/')}",
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "source_kind": "publisher_deposited_abstract", "doi": doi})
            first = False
        if first and not any(isinstance(item, dict) and isinstance(item.get("DOI"), str)
                             and item["DOI"].casefold() in seen for item in items[:3]):
            unresolved.append({"url": f"https://{host}/works", "reason": "no_readable_passage"})
    return (evidence + overflow)[:3], unresolved


def fetch_public_tabular_source(url, allowed_hosts, *, expected_sha256):
    """Read a complete pinned UTF-8 numerical table, never execute remote content."""
    from ..evaluation.development_inputs import MAX_BUNDLE_BYTES

    if type(expected_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise ValueError("A public table requires its exact source digest.")
    parsed, connection = _approved_connection(url, allowed_hosts)
    with connection:
        connection.request("GET", parsed.path or "/", headers={
            "Accept": "text/csv, text/tab-separated-values, text/plain, application/octet-stream, application/json, application/x-ndjson",
            "Accept-Encoding": "identity"})
        response = connection.getresponse()
        if (response.status != 200 or response.headers.get_content_type() not in (
                "text/csv", "text/tab-separated-values", "text/plain", "application/octet-stream",
                "application/json", "application/x-ndjson", "application/ndjson")
                or response.getheader("Content-Encoding", "identity").lower() != "identity"):
            raise ValueError("The approved source did not return a numerical table.")
        raw = response.read(MAX_BUNDLE_BYTES + 1)
    if not 1 <= len(raw) <= MAX_BUNDLE_BYTES or sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("The public table did not match its exact bounded source digest.")
    return raw


def fetch_public_dataset_bundle(url, allowed_hosts, *, expected_sha256, return_content=False):
    """Fetch a complete pinned development bundle through the existing HTTPS policy."""
    from ..evaluation.development_inputs import MAX_BUNDLE_BYTES, prepare_development_inputs

    if type(expected_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise ValueError("A versioned public dataset bundle requires its exact digest.")
    parsed, connection = _approved_connection(url, allowed_hosts)
    with connection:
        connection.request("GET", parsed.path or "/", headers={"Accept": "application/json", "Accept-Encoding": "identity"})
        response = connection.getresponse()
        if (response.status != 200 or response.headers.get_content_type() != "application/json"
                or response.getheader("Content-Encoding", "identity").lower() != "identity"):
            raise ValueError("The authorized public dataset did not return a JSON bundle.")
        body = response.read(MAX_BUNDLE_BYTES + 1)
    from ..evaluation.research_metrics import _strict_json

    prepared = prepare_development_inputs(body, source_sha256=expected_sha256)
    declared = _strict_json(prepared.source_declaration.decode("ascii"))
    if (declared["origin"], declared["reference"]) != ("public_web", url):
        raise ValueError("Public dataset provenance does not match the approved source.")
    return body if return_content else prepared
