"""Read approved public HTTPS references and discover related same-host pages."""

from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import re
import socket
from urllib.parse import urljoin, urlsplit

MAX_RESPONSE_BYTES = 131_072


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []
        self.links = []
        self.anchor = None
        self.navigation = []

    def handle_starttag(self, tag, attrs):
        if tag in {"style", "script", "template", "noscript"}:
            self.hidden.append(tag)
        if tag in {"head", "nav", "footer", "aside"}:
            self.navigation.append(tag)
        if not self.hidden and tag == "a" and len(self.links) < 80:
            href = dict(attrs).get("href")
            if href:
                self.anchor = (href, [])

    def handle_endtag(self, tag):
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
            if not self.navigation:
                self.parts.append(data)
            if self.anchor:
                self.anchor[1].append(data)


def _approved_connection(url, allowed_hosts):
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
    return parsed, _PinnedConnection(parsed.hostname, addresses[0])


def _fetch(url, allowed_hosts):
    parsed, connection = _approved_connection(url, allowed_hosts)
    with connection:
        connection.request("GET", parsed.path or "/", headers={"Accept": "text/plain, text/html", "Accept-Encoding": "identity"})
        response = connection.getresponse()
        media = response.headers.get_content_type()
        if response.status != 200 or media not in ("text/plain", "text/html") or response.getheader(
            "Content-Encoding", "identity"
        ).lower() != "identity":
            raise ValueError("The reference did not return approved plain text or HTML.")
        # References are excerpts. Read only a bounded prefix, including for large documentation pages.
        body = response.read(MAX_RESPONSE_BYTES)
    decoded = body.decode("utf-8", errors="replace")
    links = []
    if media == "text/html":
        parser = _VisibleText()
        parser.feed(decoded)
        decoded = " ".join(parser.parts)
        links = parser.links
    return " ".join(decoded.split())[:2200], links


class _PinnedConnection(HTTPSConnection):
    def __init__(self, host, address):
        super().__init__(host, timeout=4)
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


def collect_public_references(urls, allowed_hosts, *, objective=""):
    evidence, unresolved = [], []
    queue = list(dict.fromkeys(url for url in urls if url.startswith("https://")))[:3]
    if not queue and objective:
        queue = [f"https://{host}/" for host in sorted(allowed_hosts)[:2]]
    seen = set()
    while queue and len(seen) < 3:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            excerpt, links = _fetch(url, allowed_hosts)
            if not excerpt:
                raise ValueError("The reference contains no readable text.")
        except (HTTPException, OSError, ValueError):
            unresolved.append({"url": url, "reason": "reference_denied_or_unavailable"})
            continue
        digest = sha256(excerpt.encode("utf-8")).hexdigest()
        evidence.append({"id": f"public:{digest}", "name": urlsplit(url).hostname, "excerpt": excerpt,
                         "url": url, "retrieved_at": datetime.now(timezone.utc).isoformat(),
                         "excerpt_sha256": digest})
        if objective and len(seen) < 3:
            queue.extend(_same_host_links(url, links, objective)[:2])
    return evidence, unresolved


def fetch_public_dataset_bundle(url, allowed_hosts, *, expected_sha256):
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
    return prepared
