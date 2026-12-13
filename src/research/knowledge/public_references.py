"""Read approved public HTTPS references and discover related same-host pages."""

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


def _approved_connection(url, allowed_hosts, *, context=None):
    parsed = urlsplit(url)
    if (len(url) > 1000 or parsed.scheme != "https" or parsed.hostname not in allowed_hosts or parsed.username is not None
            or parsed.password is not None or parsed.port not in (None, 443) or parsed.query or parsed.fragment
            or "\\" in url or any(ord(char) < 32 for char in url)):
        raise ValueError("The public reference is outside the approved HTTPS policy.")
    addresses = sorted({address[4][0] for address in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)})
    if not addresses or any(not ip_address(address).is_global or ip_address(address).is_multicast for address in addresses):
        raise ValueError("The approved host did not resolve exclusively to public addresses.")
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


def _fetch(url, allowed_hosts, *, objective=""):
    from .pdf_text import MAX_PDF_BYTES, configured_pdf_extractor, extract_pdf_text

    extractor = configured_pdf_extractor()
    parsed, connection = _approved_connection(url, allowed_hosts)
    with connection:
        accept = "text/plain, text/html" + (", application/pdf" if extractor else "")
        connection.request("GET", parsed.path or "/", headers={"Accept": accept, "Accept-Encoding": "identity"})
        response = connection.getresponse()
        media = response.headers.get_content_type()
        if response.status != 200 or media not in ("text/plain", "text/html", "application/pdf") or response.getheader(
            "Content-Encoding", "identity"
        ).lower() != "identity":
            raise ValueError("The reference did not return approved text, HTML or PDF.")
        if media == "application/pdf":
            if extractor is None:
                raise ValueError("PDF extraction is not enabled for this deployment.")
            body = response.read(MAX_PDF_BYTES + 1)
        else:
            # HTML/text references retain the existing bounded-prefix policy.
            body = response.read(MAX_RESPONSE_BYTES)
    if media == "application/pdf":
        pages = extract_pdf_text(body, extractor)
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


def collect_public_references(urls, allowed_hosts, *, objective="", alive=None):
    evidence, unresolved = [], []
    queue = list(dict.fromkeys(url for url in urls if url.startswith("https://")))[:3]
    discover = not queue and bool(objective)
    priority = 0
    if discover:
        # Visit named approved hosts before a link from another site can exhaust the read budget.
        words = set(re.findall(r"[a-z0-9]{4,}", objective.casefold()))
        named = sorted(host for host in allowed_hosts if words.intersection(host.split(".")[:-1]))
        priority = len(named)
        hosts = named + sorted(set(allowed_hosts).difference(named))
        queue = [f"https://{host}/" for host in hosts[:3]]
    seen = set()
    while queue and len(seen) < 3:
        if alive is not None and not alive():
            raise RuntimeError("The objective lease is no longer active.")
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        priority = max(0, priority - 1)
        try:
            fetched = _fetch(url, allowed_hosts, objective=objective)
            excerpt, links = fetched[:2]
            metadata = fetched[2] if len(fetched) == 3 else {}
        except (HTTPException, OSError, ValueError) as error:
            reason = "reference_timeout" if isinstance(error, TimeoutError) else "reference_denied_or_unavailable"
            unresolved.append({"url": url.split("?")[0].split("#")[0] if "@" not in url else "[redacted]", "reason": reason})
            continue
        if objective and len(seen) < 3:
            for link in _same_host_links(url, links, objective)[:2]:
                if link not in seen and link not in queue:
                    if discover:
                        queue.insert(priority, link)
                        break
                    queue.append(link)
        if not excerpt:
            unresolved.append({"url": url, "reason": "no_readable_passage"})
            continue
        digest = sha256(excerpt.encode("utf-8")).hexdigest()
        evidence.append({"id": f"public:{digest}", "name": urlsplit(url).hostname, "excerpt": excerpt,
                         "url": url, "retrieved_at": datetime.now(timezone.utc).isoformat(),
                         "excerpt_sha256": digest, **metadata})
    return evidence, unresolved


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
    for query in list(dict.fromkeys(queries))[:3]:
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 240:
            continue
        try:
            _, connection = _approved_connection(f"https://{host}/works", allowed_hosts)
            target = "/works?" + urlencode({"query.bibliographic": query, "rows": 3,
                "filter": "has-abstract:true", "select": "DOI,title,abstract,type"})
            with connection:
                connection.request("GET", target, headers={"Accept": "application/json, application/vnd.crossref-api-message+json",
                    "Accept-Encoding": "identity", "User-Agent": "RecursionResearch/1.0"})
                response = connection.getresponse()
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
        except (HTTPException, OSError, ValueError, KeyError, TypeError):
            unresolved.append({"url": f"https://{host}/works", "reason": "scholarly_index_unavailable"})
            continue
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
            evidence.append({"id": f"public:{digest}", "name": titles[0][:240],
                "excerpt": excerpt, "excerpt_sha256": digest,
                "url": f"https://{host}/works/{quote(doi, safe='/')}",
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "source_kind": "publisher_deposited_abstract", "doi": doi})
    return evidence[:3], unresolved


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
