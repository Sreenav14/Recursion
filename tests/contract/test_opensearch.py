import json
import ssl
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from research.evaluation.smoke import load_synthetic_fixture
from research.experiments.candidate import OpenSearchCandidateRanker, UnsupportedCandidate
from research.experiments.config import CandidateConfig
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

    def test_development_review_uses_its_own_index_family_with_same_ranking(self):
        operator = OpenSearchOperator("https://search.example", "development", "test-password",
                                      development_review=True)
        hits = search_hits("chunk")
        hits["hits"]["hits"][0]["fields"] = {"document_id": ["parent"]}
        with patch.object(operator, "_request", side_effect=[
            {"acknowledged": True}, {"errors": False, "items": [{}]}, hits, {"acknowledged": True},
        ]) as request:
            self.assertEqual(operator.rank_chunks([("chunk", "parent", "text")], {"q": "query"}, b=0.4, limit=10),
                             {"q": ["parent"]})
            self.assertTrue(request.call_args_list[0].args[1].startswith("/ar-cand-development-"))
            self.assertEqual(request.call_args_list[2].args[2]["collapse"], {"field": "document_id"})
            with self.assertRaisesRegex(OpenSearchError, "outside"):
                operator._search("/ar-cand-campaign-unsuitable", "query", 10, collapse=True)
            self.assertEqual(request.call_count, 4)

    def test_semantic_rankings_fuse_unique_document_ids_and_use_pinned_dimensions(self):
        def parent_hits(*ids):
            response = search_hits(*ids)
            for hit, ident in zip(response["hits"]["hits"], ids, strict=True):
                hit["fields"] = {"document_id": [ident]}
            return response

        embedding = Mock(dimension=1536, local_only=True, test_double=False)
        embedding.embed_many.side_effect = lambda texts: [[1.0, *([0.0] * 1535)] for _ in texts]
        documents = {"keyword": "exact query", "concept": "similar meaning", "joint": "relevant text"}
        ranker = OpenSearchCandidateRanker(self.operator, embedding=embedding)
        acknowledgements = [{"acknowledged": True}, {"errors": False, "items": [{}, {}, {}]}]
        for mode, rrf, expected in (
            ("vector", None, ["concept", "joint"]),
            ("hybrid", 60, ["joint", "concept", "keyword"]),
        ):
            result = [*acknowledgements, parent_hits("concept", "joint")]
            if mode == "hybrid":
                result.append(parent_hits("keyword", "joint"))
            result.append({"acknowledged": True})
            with patch.object(self.operator, "_request", side_effect=result) as request:
                config = CandidateConfig(retrieval_mode=mode, rrf_k=rrf)
                self.assertEqual(ranker(documents, {"q": "query"}, config), {"q": expected})
                payload = request.call_args_list[0].args[2]
                self.assertEqual(payload["mappings"]["properties"]["vector"]["dimension"], 1536)
                vector_search = request.call_args_list[2].args[2]
                self.assertEqual(vector_search["query"]["script_score"]["script"]["params"]["space_type"],
                                 "cosinesimil")
                self.assertEqual(vector_search["collapse"], {"field": "document_id"})
                self.assertEqual(request.call_args_list[-1].args[0], "DELETE")

    def test_campaign_ranker_refuses_hosted_or_malformed_vectors(self):
        with self.assertRaisesRegex(UnsupportedCandidate, "local-only"):
            OpenSearchCandidateRanker(self.operator, embedding=Mock(dimension=1536, test_double=False, local_only=False))
        embedding = Mock(dimension=1536, local_only=True, test_double=False, embed_many=Mock(return_value=[[1.0]]))
        ranker = OpenSearchCandidateRanker(self.operator, embedding=embedding)
        with patch.object(self.operator, "_request", side_effect=[{"acknowledged": True}, {"acknowledged": True}]) as request:
            with self.assertRaisesRegex(ValueError, "invalid vectors"):
                ranker({"doc": "text"}, {"q": "query"}, CandidateConfig(retrieval_mode="vector"))
            self.assertEqual([call.args[0] for call in request.call_args_list], ["PUT", "DELETE"])

    def test_query_wall_timing_excludes_index_creation_and_upload(self):
        hits = search_hits("chunk")
        hits["hits"]["hits"][0]["fields"] = {"document_id": ["doc"]}
        timings = {}
        with (
            patch.object(self.operator, "_request", side_effect=[
                {"acknowledged": True}, {"errors": False, "items": [{}]}, hits, {"acknowledged": True},
            ]),
            patch("research.experiments.opensearch.perf_counter", side_effect=[1.0, 1.015]),
        ):
            self.operator.rank_chunks([("chunk", "doc", "text")], {"q": "query"}, b=0.75, limit=10,
                                      query_times=timings)
        self.assertAlmostEqual(timings["q"], 15.0)

    def test_query_outage_is_measured_but_auth_failure_aborts_the_batch(self):
        hits = search_hits("chunk")
        hits["hits"]["hits"][0]["fields"] = {"document_id": ["doc"]}
        setup = [{"acknowledged": True}, {"errors": False, "items": [{}]}]
        closed = {"acknowledged": True}
        errors = {}
        with patch.object(self.operator, "_request", side_effect=[
            *setup, OpenSearchError("unavailable", status=503), hits, closed,
        ]):
            observed = self.operator.rank_chunks([("chunk", "doc", "text")], {"lost": "query", "ok": "query"},
                                                 b=0.75, limit=10, query_errors=errors)
        self.assertEqual(observed, {"lost": [], "ok": ["doc"]})
        self.assertEqual(errors, {"lost": "query_unavailable"})
        errors.clear()
        with patch.object(self.operator, "_request", side_effect=[*setup, OpenSearchError("denied", status=403), closed]):
            with self.assertRaisesRegex(OpenSearchError, "denied"):
                self.operator.rank_chunks([("chunk", "doc", "text")], {"lost": "query"},
                                          b=0.75, limit=10, query_errors=errors)
        self.assertFalse(errors)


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
