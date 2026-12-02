import json
import ssl
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from research.evaluation.smoke import load_synthetic_fixture
from research.experiments.execution_smoke import collect_rankings
from research.experiments.opensearch import BM25_CONFIGS, OpenSearchError, OpenSearchOperator


def search_hits(*ids):
    return {"timed_out": False, "_shards": {"failed": 0}, "hits": {"hits": [{"_id": i} for i in ids]}}


class OpenSearchOperatorTests(unittest.TestCase):
    def setUp(self):
        self.operator = OpenSearchOperator("https://search.example:9200", "benchmark", "test-password")

    def test_request_uses_verified_tls_and_rejects_redirect_and_bad_credentials(self):
        for status in (302, 401):
            with self.subTest(status=status), patch("research.experiments.opensearch.HTTPSConnection") as connection:
                connection.return_value.getresponse.return_value.status = status
                with self.assertRaisesRegex(OpenSearchError, f"HTTP {status}"):
                    self.operator.version()
                tls = connection.call_args.kwargs["context"]
                self.assertTrue(tls.check_hostname)
                self.assertEqual(tls.verify_mode, ssl.CERT_REQUIRED)
                connection.return_value.close.assert_called_once()
        for endpoint in ("http://search.example", "https://user:pass@search.example", "https://search.example/sub"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                OpenSearchOperator(endpoint, "benchmark", "test-password")

    def test_owned_index_lifecycle_and_stable_search_contract(self):
        with patch.object(self.operator, "_request", side_effect=[
            {"acknowledged": True}, {"errors": False, "items": [{}]}, search_hits("a"), {"acknowledged": True},
        ]) as request:
            self.assertEqual(self.operator.rank({"a": "text"}, {"q": "query"}, BM25_CONFIGS[1], 10), {"q": ["a"]})
        create, bulk, search, delete = [call.args for call in request.call_args_list]
        index = create[1]
        self.assertTrue(index.startswith("/ar-cand-smoke-"))
        self.assertEqual(create[2]["settings"]["similarity"]["smoke_bm25"], {"type": "BM25", "k1": 1.2, "b": 0.75})
        self.assertEqual(bulk[1], f"{index}/_bulk?refresh=true")
        self.assertTrue(bulk[2].endswith(b"\n"))
        self.assertEqual([json.loads(line) for line in bulk[2].splitlines()], [
            {"index": {"_id": "a"}}, {"document_id": "a", "text": "text"},
        ])
        self.assertEqual(search[1], f"{index}/_search?allow_partial_search_results=false")
        self.assertEqual(search[2]["sort"], ["_score", {"document_id": "asc"}])
        self.assertEqual(search[2]["size"], 10)
        self.assertEqual(delete, ("DELETE", index))

    def test_partial_writes_and_searches_fail_and_clean_up(self):
        for steps, message in (
            ([{"errors": True, "items": [{}]}], "bulk indexing did not complete"),
            ([{"errors": False, "items": []}], "bulk indexing did not complete"),
            ([{"errors": False, "items": [{}]}, {"timed_out": True}], "search did not complete"),
            ([{"errors": False, "items": [{}]}, {"timed_out": False, "_shards": {"failed": 1}}],
             "search did not complete"),
        ):
            with self.subTest(message=message, steps=steps), patch.object(self.operator, "_request", side_effect=[
                {"acknowledged": True}, *steps, OpenSearchError("cleanup unavailable"),
            ]) as request:
                with self.assertRaisesRegex(OpenSearchError, message) as caught:
                    self.operator.rank({"a": "text"}, {"q": "query"}, BM25_CONFIGS[0], 10)
                self.assertEqual(request.call_args.args[0], "DELETE")
                self.assertIn("cleanup unavailable", caught.exception.__notes__[0])

    def test_campaign_chunks_collapse_to_parent_ids(self):
        hits = search_hits("chunk-1")
        hits["hits"]["hits"][0]["fields"] = {"document_id": ["parent"]}
        with patch.object(self.operator, "_request", side_effect=[
            {"acknowledged": True}, {"errors": False, "items": [{}, {}]},
            hits, {"acknowledged": True},
        ]) as request:
            result = self.operator.rank_chunks(
                iter([("chunk-1", "parent", "preamble"), ("chunk-2", "parent", "main text")]),
                {"d1": "query"}, b=0.4, limit=10)
        self.assertEqual(result, {"d1": ["parent"]})
        self.assertTrue(request.call_args_list[0].args[1].startswith("/ar-cand-campaign-"))
        self.assertEqual(request.call_args_list[2].args[2]["collapse"], {"field": "document_id"})
        self.assertEqual(request.call_args_list[-1].args[0], "DELETE")


class EvaluatorProcessTests(unittest.TestCase):
    def test_independent_cli_scores_rankings_and_rejects_tampered_protocol(self):
        fixture = load_synthetic_fixture()
        public_inputs = {key: fixture[key] for key in ("documents", "questions")}
        operator = Mock(spec=OpenSearchOperator)
        operator.version.return_value = "3.10.1"
        operator.rank.side_effect = [
            {"q1": [], "q2": ["recovery-check"], "q3": ["versioning"]},
            {"q1": ["restore"], "q2": ["recovery-check"], "q3": ["versioning"]},
        ]
        payload = collect_rankings(operator, public_inputs)
        with self.assertRaisesRegex(ValueError, "only documents and questions"):
            collect_rankings(operator, fixture)

        command = [sys.executable, "-m", "research.cli", "evaluate-smoke"]
        completed = subprocess.run(command, input=json.dumps(payload), text=True, capture_output=True, check=True)
        report = json.loads(completed.stdout)
        self.assertAlmostEqual(report["baseline"]["metrics"]["recall_at_10"], 2 / 3)
        self.assertEqual(report["candidate"]["metrics"]["recall_at_10"], 1)
        self.assertEqual(report["opensearch_version"], "3.10.1")
        self.assertEqual(report["verification_status"], "development_only")

        payload["runs"][1]["config"]["b"] = 0.5
        invalid = subprocess.run(command, input=json.dumps(payload), text=True, capture_output=True)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("unexpected retrieval configuration", invalid.stderr)
        self.assertEqual(invalid.stdout, "")
