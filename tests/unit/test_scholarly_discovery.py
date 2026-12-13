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
