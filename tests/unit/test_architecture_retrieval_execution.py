"""RET-03 exact sealed feature and output contracts, without a provider or scorer."""

from hashlib import sha256
import json
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from research.experiments import architecture_retrieval_execution as ret


def _fixture():
    documents = [{"id": identifier, "text": f"Synthetic public text {identifier}"} for identifier in ret.DOCUMENT_IDS]
    packet = {
        "task": ret.TASK, "version": "recursion-intelligence-pilot-v1", "kind": "retrieval",
        "objective": "Synthetic projection smoke check", "documents": documents,
        "candidate_ids": list(ret.DOCUMENT_IDS), "development_labels": {"D01": ["dummy-development"]},
        "prior_development_rankings": {"D01": ["dummy-prior"]},
    }
    public = (json.dumps(packet, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    queries = {qid: f"synthetic held-back feature {qid}" for qid in ret.QUERY_IDS}
    return public, documents, queries


class RetrievalPilotProjectionTests(TestCase):
    def test_exact_canonical_packet_excludes_development_and_prior_metadata(self):
        public, documents, queries = _fixture()
        digest = sha256(public).hexdigest()
        with patch.object(ret, "PUBLIC_SHA256", digest):
            projected = ret.retrieval_pilot_guest_input(digest, public, queries=queries)
        expected = json.dumps({"task": ret.TASK, "documents": documents, "queries": queries},
                              sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                              allow_nan=False).encode("ascii")
        self.assertEqual(projected, expected)
        self.assertNotIn(b"labels", projected)
        self.assertNotIn(b"prior", projected)
        self.assertFalse(projected.endswith(b"\n"))

    def test_hash_mismatch_and_additional_private_query_keys_fail_closed(self):
        public, _, queries = _fixture()
        digest = sha256(public).hexdigest()
        with self.assertRaisesRegex(ValueError, "preregistered"):
            ret.retrieval_pilot_guest_input(digest, public, queries=queries)
        with patch.object(ret, "PUBLIC_SHA256", digest):
            with self.assertRaisesRegex(ValueError, "frozen confirmation query"):
                ret.retrieval_pilot_guest_input(digest, public, queries=queries | {"subgroups": "private"})
            with self.assertRaises(ValueError):
                ret.retrieval_pilot_guest_input(digest, public+b" ", queries=queries)

    def test_exact_query_keys_and_unique_up_to_three_document_ids(self):
        empty = {qid: [] for qid in ret.QUERY_IDS}
        for ranks in (empty, empty | {ret.QUERY_IDS[0]: list(ret.DOCUMENT_IDS[:3])}):
            self.assertEqual(ret.decode_retrieval_pilot_predictions(json.dumps(ranks).encode()), ranks)
        for ranks in (empty | {"metric": 1}, empty | {ret.QUERY_IDS[0]: ["outside"]},
                      empty | {ret.QUERY_IDS[0]: list(ret.DOCUMENT_IDS[:4])},
                      empty | {ret.QUERY_IDS[0]: [ret.DOCUMENT_IDS[0]] * 2}):
            with self.subTest(ranks=ranks), self.assertRaises(ValueError):
                ret.decode_retrieval_pilot_predictions(json.dumps(ranks).encode())
        with self.assertRaises(ValueError):
            ret.decode_retrieval_pilot_predictions(b'{"C01":[],"C01":[]}')

    def test_runner_and_evaluator_bypass_untouched_empirical_limits(self):
        self.assertEqual((ret.FORECAST_PILOT_BUDGET.wall_seconds, ret.FORECAST_PILOT_BUDGET.max_prediction_bytes),
                         (15, 4096))


class RetrievalPilotNativeBridgeTests(IsolatedAsyncioTestCase):
    async def test_complete_independent_feature_digest_checked_by_one_bridge(self):
        public, _, queries = _fixture()
        digest = sha256(public).hexdigest()
        with patch.object(ret, "PUBLIC_SHA256", digest):
            packet = ret.retrieval_pilot_guest_input(digest, public, queries=queries)

            async def bridge(_, **args):
                self.assertEqual(args["build_input"](), packet)
                self.assertEqual(args["task"], "RET-03")
                self.assertEqual(args["receipt_schema"], "retrieval-pilot-native-receipt-v1")
                self.assertIs(args["decode_output"], ret.decode_retrieval_pilot_predictions)
                return "verified fixture only"

            execute = AsyncMock(side_effect=bridge)
            args = dict(scope=None, attempt_id=None, manifest={}, expected_version=None, public_sha256=digest,
                        public_bytes=public, queries=queries, image_ref=None, active=lambda: True,
                        approved=lambda: True, host_ready=lambda _: True)
            with patch.object(ret, "_run_feature_pilot", execute):
                self.assertEqual(await ret.run_retrieval_pilot(
                    None, **args, query_features_sha256=sha256(packet).hexdigest()), "verified fixture only")
            execute.assert_awaited_once()
            with patch.object(ret, "_run_feature_pilot", AsyncMock(side_effect=bridge)):
                with self.assertRaisesRegex(PermissionError, "independent evaluator pin"):
                    await ret.run_retrieval_pilot(None, **args, query_features_sha256="0"*64)
