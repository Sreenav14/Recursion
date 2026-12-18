import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from research.knowledge.public_references import discover_scholarly_abstracts
from research.knowledge.requirement_evidence import ApprovedReferenceReader, acquire_evidence
from .test_requirement_evidence import plan


class ScholarlyDiscoveryTests(TestCase):
    def test_fixed_index_encodes_query_and_returns_only_deposited_abstracts(self):
        query = "Orbital dynamics & stability"
        record = {"DOI": "10.1234/example", "title": ["Orbital stability"],
                  "abstract": "<jats:p>Orbital dynamics are investigated using perturbation theory.</jats:p>"}
        body = json.dumps({"message": {"items": [
            record, record, {"DOI": "10.1234/title", "title": ["Title only"]}]}}).encode()
        connection = Mock()
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        response = connection.getresponse.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "application/json"
        response.getheader.return_value = "identity"
        response.read.return_value = body
        with patch("research.knowledge.public_references._approved_connection",
                   return_value=(None, connection)) as connect:
            results, issues = discover_scholarly_abstracts([query], {"api.crossref.org"}, alive=lambda: True)
        connect.assert_called_once_with("https://api.crossref.org/works", {"api.crossref.org"})
        target = connection.request.call_args.args[1]
        self.assertEqual(parse_qs(urlsplit(target).query)["query.bibliographic"], [query])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["source_kind"], "publisher_deposited_abstract")
        self.assertEqual(results[0]["doi"], record["DOI"])
        self.assertNotIn("<jats:p>", results[0]["excerpt"])
        self.assertFalse(issues)

    def test_no_search_without_approved_host_or_when_offline(self):
        with patch("research.knowledge.public_references._approved_connection") as connect:
            self.assertEqual(discover_scholarly_abstracts(["orbital dynamics"], set(), alive=lambda: True), ([], []))
            connect.assert_not_called()
        study = plan(("Orbital dynamics", True)) | {"objective": "Review orbital dynamics",
                                                       "constraints": ["No internet access"]}
        study["objective_understanding"]["interpretation"]["needs"][0]["kind"] = "literature"
        with patch("research.knowledge.requirement_evidence.discover_scholarly_abstracts") as search:
            reader = ApprovedReferenceReader(study, frozenset({"api.crossref.org"}), lambda: True)
            acquire_evidence(study, lambda *_: [], reader, lambda: True, adaptive=True)
            search.assert_not_called()

    def test_literature_does_not_displace_other_required_sources(self):
        needs = [SimpleNamespace(resource="Orbital dynamics", purpose="Check theory", kind="literature", required=True),
                 SimpleNamespace(resource="Simulation API", purpose="Check usage", kind="public_reference", required=True)]
        study = {"objective": "Compare approaches", "objective_understanding": {
            "interpretation": {"needs": [vars(n) for n in needs]}}}
        reader = ApprovedReferenceReader(study, frozenset({"api.crossref.org", "docs.example.org"}), lambda: True)
        with patch("research.knowledge.requirement_evidence.discover_scholarly_abstracts",
                   return_value=([{"id": "abstract"}], [])), patch(
                   "research.knowledge.requirement_evidence.collect_public_references",
                   return_value=([{"id": "documentation"}], [])) as pages:
            results, _ = reader(needs, adaptive=True)
        self.assertEqual([r["id"] for r in results], ["abstract", "documentation"])
        self.assertEqual(pages.call_args.kwargs["read_limit"], 2)
        self.assertEqual(pages.call_args.args[1], {"docs.example.org"})

    def test_reader_sends_only_reviewed_public_literature_name(self):
        study = plan(("Orbital dynamics", True)) | {"objective": "Private project objective: evaluate orbital dynamics"}
        study["objective_understanding"]["interpretation"]["needs"][0]["kind"] = "literature"
        reader = ApprovedReferenceReader(study, frozenset({"api.crossref.org"}), lambda: True)
        with patch("research.knowledge.requirement_evidence.discover_scholarly_abstracts",
                   return_value=([{"id": "abstract"}], [])) as search:
            self.assertEqual(reader([SimpleNamespace(resource="Orbital dynamics", purpose="Check theory",
                                                     kind="literature", required=True)], adaptive=True),
                             ([{"id": "abstract"}], []))
        self.assertEqual(search.call_args.args[0], ["Orbital dynamics"])

    def test_web_discovery_uses_only_public_need_and_reads_validated_urls(self):
        study = plan(("Orbital dynamics", True)) | {"objective": "Private project: assess proprietary propulsion"}
        study["objective_understanding"]["interpretation"]["needs"][0]["kind"] = "public_reference"
        search = Mock(return_value=["https://docs.example.org/orbits", "https://unapproved.example/page"])
        reader = ApprovedReferenceReader(study, frozenset({"docs.example.org"}), lambda: True, search=search)
        with patch("research.knowledge.requirement_evidence.collect_public_references",
                   return_value=([{"id": "read"}], [])) as collect:
            results, issues = reader([SimpleNamespace(resource="Orbital dynamics", purpose="Check theory",
                kind="public_reference", required=True)], adaptive=True)
        self.assertEqual(results, [{"id": "read"}])
        self.assertEqual(issues, [])
        search.assert_called_once_with("Orbital dynamics")
        self.assertEqual(collect.call_args.args[0], ["https://docs.example.org/orbits"])
        self.assertEqual(collect.call_args.args[1], {"docs.example.org"})

    def test_explicit_urls_and_offline_rules_suppress_web_discovery(self):
        need = SimpleNamespace(resource="Orbital dynamics", purpose="Check theory",
                               kind="literature", required=True)
        search = Mock(return_value=[])
        for study in (
            {"objective": "Review orbital dynamics", "external_references": ["https://docs.example.org/paper"]},
            {"objective": "Review orbital dynamics", "constraints": ["Work offline"]},
        ):
            reader = ApprovedReferenceReader(study, frozenset({"docs.example.org", "api.crossref.org"}),
                lambda: True, search=search)
            with patch("research.knowledge.requirement_evidence.collect_public_references", return_value=([], [])):
                reader([need], adaptive=True)
        search.assert_not_called()

    def test_sensitive_or_unreviewed_term_never_leaves_reader(self):
        for term in ("someone@example.org", "Bearer credential", "https://private.invalid", "not reviewed"):
            need = SimpleNamespace(resource=term, purpose="Read", kind="literature", required=True)
            study = {"objective": "Compare", "objective_understanding": {"interpretation": {
                "needs": [] if term == "not reviewed" else [vars(need)]}}}
            search = Mock()
            reader = ApprovedReferenceReader(study, frozenset({"docs.example.org", "api.crossref.org"}),
                                             lambda: True, search)
            with patch("research.knowledge.public_references._approved_connection") as connect:
                evidence, issues = reader([need])
                self.assertFalse(evidence)
                self.assertEqual(issues[0]["reason"], "search_blocked_before_dispatch")
                self.assertNotIn(term, str(issues))
                search.assert_not_called()
                connect.assert_not_called()

    def test_web_leads_deduplicate_and_reserve_page_read(self):
        needs = [SimpleNamespace(resource=name, purpose="Check", kind="literature", required=True)
                 for name in ("orbital mechanics", "spaceflight", "navigation", "navigation")]
        study = {"objective": "Compare", "objective_understanding": {
            "interpretation": {"needs": [vars(n) for n in needs]}}}
        search = Mock(return_value=["https://docs.example.org/navigation"] * 3)
        reader = ApprovedReferenceReader(study, frozenset({"docs.example.org", "api.crossref.org"}),
                                         lambda: True, search)
        with patch("research.knowledge.requirement_evidence.discover_scholarly_abstracts",
                   return_value=([{"id": "abstract"}], [])) as scholarly, patch(
                   "research.knowledge.public_references._fetch", return_value=("navigation", [])) as fetch:
            evidence, issues = reader(needs, adaptive=True)
        self.assertFalse(issues)
        self.assertEqual(len(scholarly.call_args.args[0]), 2)
        fetch.assert_called_once()
        self.assertEqual(evidence[1]["excerpt"], "navigation")
        self.assertIn("excerpt_sha256", evidence[1])

    def test_denied_destination_does_not_leak_path_or_query(self):
        reader = ApprovedReferenceReader({"objective": "Read", "external_references": [
            "https://not-approved.example.org/private/path?key=123"]}, frozenset({"docs.example.org"}),
            lambda: True)
        self.assertEqual(reader(), ([], [{"url": "[redacted]", "reason": "reference_policy_denied"}]))

    def test_provider_return_and_policy_denial_have_distinct_receipts(self):
        need = SimpleNamespace(resource="Orbital dynamics", purpose="Check", kind="public_reference", required=True)
        study = {"objective": "Compare", "objective_understanding": {"interpretation": {"needs": [vars(need)]}}}
        search = Mock(return_value=["https://off-policy.example/page"])
        reader = ApprovedReferenceReader(study, frozenset({"docs.example.org"}), lambda: True,
                                         search, discovery_provider="brave")
        with patch("research.knowledge.requirement_evidence.collect_public_references", return_value=([], [])):
            _, issues = reader([need])
        self.assertEqual(issues, [{"url": "[web search]", "reason": "search_no_approved_hits"}])
        search.return_value = ["https://docs.example.org/page"]
        with patch("research.knowledge.public_references._fetch", return_value=("orbital dynamics", [])):
            result, issues = reader([need])
        self.assertEqual(result[0]["discovery_provider"], "brave")
        self.assertFalse(issues)
        with patch("research.knowledge.public_references._fetch", return_value=("", [])):
            result, issues = reader([need])
        self.assertFalse(result)
        self.assertEqual(issues[0]["reason"], "no_readable_passage")
        self.assertEqual(issues[0]["discovery_provider"], "brave")
