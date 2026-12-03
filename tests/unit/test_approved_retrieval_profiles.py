from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock
from uuid import uuid4

from pydantic import ValidationError

from research.evaluation.protocol_policy import RetrievalConstraints, read_rankings
from research.experiments.candidate import require_protocol_ranker
from research.experiments.export_local_word_vectors import export_word_vectors
from research.experiments.local_word_vectors import LocalWordVectors
from research.kernel import Scope
from research.knowledge.embedding_usage import ApprovedEmbeddingRoute, EmbeddingAdmissionError, EmbeddingLimits, PostgresEmbeddingMeter
from research.knowledge.embeddings import LiteLLMEmbedder, UnexpectedEmbeddingCharge


class ApprovedRetrievalProfilesTests(unittest.TestCase):
    def test_local_model_binds_profile_to_exact_bytes_and_uses_word_vectors(self):
        content = b'{"dimension":2,"tokens":{"orchid":[1,0],"fern":[0,1]}}'
        model = LocalWordVectors(content, sha256(content).hexdigest())
        self.assertEqual(model.embed_many(["ORCHID", "Fern"]), [[1, 0], [0, 1]])
        self.assertAlmostEqual(model.embed_many(["orchid fern"])[0][0], 2 ** -0.5)
        self.assertEqual(require_protocol_ranker(model.profile_id, "opensearch-bm25", model.profile_id),
                         model.profile_id)
        with self.assertRaises(ValueError):
            require_protocol_ranker(model.profile_id, "opensearch-bm25")
        with self.assertRaises(ValueError):
            LocalWordVectors(content + b" ", sha256(content).hexdigest())

    def test_compact_export_preserves_learned_rows_and_model_identity(self):
        header = json.dumps({"embeddings.word_embeddings.weight": {
            "dtype": "F32", "shape": [3, 2], "data_offsets": [0, 24],
        }}).encode()
        checkpoint = pack("<Q", len(header)) + header + pack("<6f", 0.1, 0, 0, 0.2, 0.3, 0.3)
        vocab = b"orchid\nfern\n##fragment\n"
        with TemporaryDirectory() as root:
            path = Path(root)
            source, words = path / "model.safetensors", path / "vocab.txt"
            source.write_bytes(checkpoint)
            words.write_bytes(vocab)
            digests = {"checkpoint_sha256": sha256(checkpoint).hexdigest(), "vocab_sha256": sha256(vocab).hexdigest()}
            one, two = path / "one.rwv", path / "two.rwv"
            digest = export_word_vectors(source, words, one, **digests)
            self.assertEqual(digest, export_word_vectors(source, words, two, **digests))
            self.assertEqual(one.read_bytes(), two.read_bytes())
            model = LocalWordVectors(one.read_bytes(), digest)
            self.assertEqual(model.embed_many(["orchid", "fern"]), [[1, 0], [0, 1]])
            with self.assertRaises(ValueError):
                model.embed_many(["fragment"])
            broken = one.read_bytes()[:-1]
            with self.assertRaises(ValueError):
                LocalWordVectors(broken, sha256(broken).hexdigest())

    def test_ranking_policy_excludes_original_holdout_and_exact_label_objects(self):
        project = Scope(workspace_id=uuid4(), project_id=uuid4())
        generator = run_path(str(Path(__file__).resolve().parents[2] / "infrastructure/storage/ranking_policy.py"))
        deny, reads, writes = generator["ranking_policy"](project.workspace_id, project.project_id)["Statement"]
        self.assertEqual(deny["Effect"], "Deny")
        self.assertIn("arn:aws:s3:::ar-benchmarks/private/*/*/*/holdout/*", deny["Resource"])
        self.assertIn("arn:aws:s3:::ar-benchmarks/private/*/*/*/*/qrels-*", deny["Resource"])
        self.assertIn("arn:aws:s3:::ar-holdout-queries/*", deny["Resource"])
        self.assertFalse(any("ar-holdout-queries" in resource for resource in reads["Resource"]))
        self.assertEqual(reads["Action"], ["s3:GetObjectVersion"])
        self.assertTrue(all(resource.startswith("arn:aws:s3:::ar-artifacts/") for resource in writes["Resource"]))

    def test_unknown_official_measurement_constraints_fail_closed(self):
        with self.assertRaises(ValidationError):
            RetrievalConstraints.model_validate({"max_p95_ms": 20})
        with self.assertRaises(ValidationError):
            RetrievalConstraints.model_validate({"minimum_queries": True})

    def test_official_p95_uses_nearest_rank_and_requires_matching_question_timings(self):
        policy = RetrievalConstraints(maximum_p95_query_ms=18)
        envelope = {"measurement_policy": "single_pass_query_wall_ms_v1",
                    "rankings": {str(index): [] for index in range(20)},
                    "elapsed_ms": {str(index): index + 1 for index in range(20)}}
        rankings, measurements = read_rankings(envelope, policy)
        measured = policy.evaluate(len(rankings), **measurements)
        self.assertEqual(measured["maximum_p95_query_ms"], {"maximum_ms": 18, "observed_ms": 19, "passed": False})
        del envelope["elapsed_ms"]["1"]
        with self.assertRaisesRegex(ValueError, "lacks the required query measurements"):
            read_rankings(envelope, policy)

    def test_query_errors_count_as_misses_and_are_checked_against_the_frozen_limit(self):
        policy = RetrievalConstraints(maximum_query_error_rate=0)
        envelope = {"measurement_policy": "single_pass_query_wall_ms_v1",
                    "rankings": {"ok": ["doc"], "outage": []},
                    "query_errors": {"outage": "query_unavailable"}}
        rankings, measurements = read_rankings(envelope, policy)
        self.assertEqual(policy.evaluate(len(rankings), **measurements)["maximum_query_error_rate"],
                         {"maximum_rate": 0, "observed_rate": 0.5, "failed_queries": 1, "passed": False})
        self.assertTrue(RetrievalConstraints(maximum_query_error_rate=0.5)
                        .evaluate(2, **measurements)["maximum_query_error_rate"]["passed"])
        envelope["rankings"]["outage"] = ["doc"]
        with self.assertRaisesRegex(ValueError, "query error evidence"):
            read_rankings(envelope, policy)

    def test_query_cost_is_zero_only_for_registered_local_execution(self):
        policy = RetrievalConstraints(maximum_query_provider_cost_micros=0)
        for backend in ("opensearch-bm25", "opensearch-exact-cosine-v1:" + "a" * 64):
            _, evidence = read_rankings({"q": ["doc"]}, policy, backend=backend)
            self.assertEqual(policy.evaluate(1, **evidence)["maximum_query_provider_cost_micros"],
                             {"maximum_micros": 0, "observed_micros": 0, "basis": "registered_local_execution",
                              "passed": True})
        with self.assertRaisesRegex(ValueError, "no verified query provider-cost basis"):
            policy.evaluate(1, backend="unknown-hosted")

    def test_hosted_meter_without_approval_refuses_before_opening_a_database(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        transport, connect = MagicMock(), MagicMock()
        meter = PostgresEmbeddingMeter(connect, LiteLLMEmbedder("test/model", request=transport),
                                       EmbeddingLimits(10, 1000, 0, 0))
        with self.assertRaisesRegex(EmbeddingAdmissionError, "No hosted embedding approval"):
            meter.embed(scope, ["public fixture"])
        connect.assert_not_called()
        transport.assert_not_called()

    def test_provider_charge_hint_is_exposed_as_a_typed_uncertain_outcome(self):
        transport = MagicMock(return_value=SimpleNamespace(model="verified", _hidden_params={"response_cost": 0.015}))
        embedder = LiteLLMEmbedder("test/model", response_model="verified", request=transport)
        with self.assertRaises(UnexpectedEmbeddingCharge):
            embedder.embed_with_usage(["public fixture"])
        self.assertEqual(transport.call_args.kwargs["num_retries"], 0)

    def test_embedding_429_settles_known_decline_and_blocks_replay_until_due(self):
        from research.kernel import fingerprint
        from research.knowledge.embeddings import EmbeddingRateLimit
        from research.intelligence.gateway_errors import ProviderRateLimit

        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        connect = MagicMock()
        cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        texts = ["public fixture"]
        key = fingerprint(["build", texts])
        embedder = MagicMock(dimension=2, route_fingerprint="a" * 64)
        embedder.embed_with_usage.side_effect = EmbeddingRateLimit(ProviderRateLimit(retry_after_seconds=60))
        meter = PostgresEmbeddingMeter(connect, embedder, EmbeddingLimits(10, 1000, 0, 0))
        cursor.fetchone.side_effect = [None, (True,), (True,)]
        with self.assertRaises(EmbeddingAdmissionError) as waiting:
            meter.embed(scope, texts, build="build")
        self.assertEqual(waiting.exception.code, "embedding_quota_exhausted")
        due = waiting.exception.retry_at
        self.assertEqual(cursor.execute.call_args.args[1], (due, scope.workspace_id, scope.project_id, key))
        self.assertIn("declined_retry_at", cursor.execute.call_args.args[0])
        self.assertTrue(any("settle_embedding" in call.args[0] and ", 0, 0," in call.args[0]
                            for call in cursor.execute.call_args_list))
        cursor.fetchone.side_effect = [(0, None, "a" * 64, 1, due, True)]
        with self.assertRaises(EmbeddingAdmissionError) as replay:
            meter.embed(scope, texts, build="build")
        self.assertEqual(replay.exception.retry_at, due)
        embedder.embed_with_usage.assert_called_once()
        cursor.fetchone.side_effect = [(0, None, "a" * 64, 1, due, False), (True,), (True,)]
        embedder.embed_with_usage.side_effect = None
        embedder.embed_with_usage.return_value = ([(1.0, 0.0)], 1)
        self.assertEqual(meter.embed(scope, texts, build="build"), [(1.0, 0.0)])
        self.assertEqual(cursor.execute.call_args.args[1][2], fingerprint([key, 2]))

    def test_approved_meter_reserves_account_and_project_before_transport(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        approval = ApprovedEmbeddingRoute(scope, "account", "route", "rate-v1", now + timedelta(days=1),
                                          "privacy-evidence", "eligibility-evidence", "verified")
        connect = MagicMock()
        connection = connect.return_value.__enter__.return_value
        cursor = connection.cursor.return_value.__enter__.return_value
        req, tok, card = uuid4(), uuid4(), uuid4()
        cursor.fetchone.side_effect = [None, None, (card,), (True,), ("account", "route", req, tok, 7, None), (True,)]
        minute = uuid4()
        cursor.fetchall.side_effect = [[("requests_minute",)],
                                       [(req, 10, 0, 0, now + timedelta(hours=1), None, now)],
                                       [(tok, 100, 0, 0, now + timedelta(hours=1), None, now)],
                                       [(minute, 5, 0, 0, now + timedelta(minutes=1), None, now)],
                                       [("requests_minute", minute, 1)]]
        cursor.rowcount = 1

        def dispatch(**kwargs):
            self.assertEqual(connection.transaction.return_value.__exit__.call_count, 1)
            statements = [call.args[0] for call in cursor.execute.call_args_list]
            self.assertTrue(any("INSERT INTO ar.embedding_account_receipts" in sql for sql in statements))
            self.assertTrue(any("ar.reserve_embedding" in sql for sql in statements))
            self.assertTrue(any("INSERT INTO ar.embedding_quota_windows" in sql for sql in statements))
            return SimpleNamespace(model="verified", data=[{"index": 0, "embedding": [1, *([0] * 1535)]}],
                                   usage={"prompt_tokens": 4})

        meter = PostgresEmbeddingMeter(connect, LiteLLMEmbedder("test/model", response_model="verified", request=dispatch),
                                       EmbeddingLimits(10, 1000, 0, 0), approval=approval)
        self.assertEqual(meter.embed(scope, ["fixture"])[0][0], 1)
        self.assertTrue(any(call.args[1] == (7, 4, tok, 7) for call in cursor.execute.call_args_list if len(call.args) > 1))
        self.assertTrue(any(call.args[1] == (1, 1, minute, 1)
                            for call in cursor.execute.call_args_list if len(call.args) > 1))
