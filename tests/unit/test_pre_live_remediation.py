import unittest
from contextlib import contextmanager
from decimal import Decimal
from struct import pack
from time import time
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4
from zlib import compress

from fastapi.testclient import TestClient

from research.agents.contracts import BaselineEvidence
from research.api import create_app
from research.api.auth import Hs256Verifier, TokenError, sign_hs256_token
from research.api.contracts import ExperimentView, ProjectView
from research.api.durable_inspection import PostgresInspection
from research.api.runtime_mode import ApiMode, validate_api_environment
from research.evaluation.development_review import review_candidates, work_development_review
from research.experiments.candidate import require_protocol_ranker
from research.experiments.config import CandidateConfig
from research.experiments.opensearch import OpenSearchError
from research.intelligence.gateway import GatewayRequest
from research.kernel import Scope
from research.knowledge.embedding_usage import EmbeddingAdmissionError, _cached_vectors
from research.knowledge.durable_findings import deliver_finding, enqueue_finding
from research.knowledge.opensearch import OpenSearchKnowledgeIndex
from research.persistence.campaigns import PostgresCampaignCommands
from research.persistence.validation_ranking import _read_holdout_download, _read_inputs


class PreLiveTests(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.verifier = Hs256Verifier("s" * 32, "issuer", "audience")

    def test_durable_launch_requires_scoped_settings_and_demo_is_explicit(self):
        env = {"RECURSION_API_JWT_SECRET": "s" * 32}
        with self.assertRaisesRegex(ValueError, "RECURSION_API_REPORT_CATALOG_DSN"):
            validate_api_environment(env)
        self.assertEqual(validate_api_environment({**env, "RECURSION_API_MODE": "demo"}), ApiMode.DEMO)
        with self.assertRaisesRegex(ValueError, "PostgreSQL"):
            create_app(self.verifier, runtime_mode=ApiMode.DURABLE)
        with self.assertRaisesRegex(ValueError, "model dependencies"):
            create_app(self.verifier, runtime_mode=ApiMode.DEMO, model_runtime=object())
        app = create_app(self.verifier, runtime_mode=ApiMode.DEMO)
        self.assertEqual(TestClient(app).get("/health/live").headers["X-Recursion-Mode"], "demo")

    def test_minimum_gain_conflict_does_not_create_or_replay_campaign(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = (Decimal("0.05"),)
        with self.assertRaisesRegex(ValueError, "match the saved protocol"):
            PostgresCampaignCommands(None, self.scope).create_and_start(
                cursor, actor_id=uuid4(), idempotency_key="x", objective="Compare",
                hypothesis="Improve recall", protocol_id=uuid4(), baseline=CandidateConfig(),
                candidates=[CandidateConfig(bm25_b=0)], budget_limit_micros=0, minimum_gain=0.15,
            )
        self.assertEqual(cursor.execute.call_count, 2)

    def test_registered_backend_mismatch_precedes_storage_reads(self):
        require_protocol_ranker("opensearch-bm25-v1", "opensearch-bm25")
        commands = MagicMock(scope=self.scope)
        cursor = commands.jobs._transaction.return_value.__enter__.return_value
        cursor.fetchone.return_value = ("opensearch-bm25-v1",)
        s3 = MagicMock()
        for stage in ("validation", "confirmation"):
            with self.assertRaisesRegex(ValueError, "frozen protocol"):
                _read_inputs(commands, s3, uuid4(), [], stage, "local-bm25")
        s3.get_object.assert_not_called()

    def test_holdout_worker_refuses_original_benchmark_object_even_with_a_database_reference(self):
        commands = MagicMock(scope=self.scope)
        cursor = commands.jobs._transaction.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [
            ("opensearch-bm25-v1",),
            (uuid4(), 1, "ar-benchmarks", "private/holdout", "v1", "0" * 64, 25),
        ]
        s3 = MagicMock()
        with self.assertRaisesRegex(ValueError, "released query object"):
            _read_inputs(commands, s3, uuid4(), [], "confirmation", "opensearch-bm25", job=MagicMock())
        s3.get_object.assert_not_called()
        self.assertIn("ar.active_holdout_download", cursor.execute.call_args.args[0])

    def test_holdout_capability_cannot_change_origin_path_or_version(self):
        endpoint = "http://object-store:9000"
        for url in (
            "http://another-store:9000/ar-holdout-queries/pinned?versionId=v1",
            endpoint + "/ar-benchmarks/pinned?versionId=v1",
            endpoint + "/ar-holdout-queries/pinned?versionId=v2",
        ):
            with self.subTest(url=url), patch("research.persistence.validation_ranking.HTTPConnection") as transport:
                with self.assertRaisesRegex(ValueError, "exact released query object"):
                    _read_holdout_download(endpoint, ("ar-holdout-queries", "pinned", "v1", "0" * 64, 25, url))
                transport.assert_not_called()

    def test_holdout_capability_reads_matching_version_and_rejects_changed_content(self):
        from hashlib import sha256

        endpoint = "http://object-store:9000"
        body = b'{"q":"fixture"}'
        url = endpoint + "/ar-holdout-queries/pinned?versionId=v1&X-Amz-Signature=test"
        row = ("ar-holdout-queries", "pinned", "v1", sha256(body).hexdigest(), len(body), url)
        with patch("research.persistence.validation_ranking.HTTPConnection") as transport:
            connection = transport.return_value
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.getheader.side_effect = {"x-amz-version-id": "v1",
                                              "x-amz-server-side-encryption": "AES256"}.__getitem__
            response.read.return_value = body
            self.assertEqual(_read_holdout_download(endpoint, row), body)
            transport.assert_called_with("object-store", 9000, timeout=10)
            connection.request.assert_called_with("GET", "/ar-holdout-queries/pinned?versionId=v1&X-Amz-Signature=test")
            response.read.assert_called_with(len(body) + 1)
            response.read.return_value = body.replace(b"fixture", b"changed")
            with self.assertRaisesRegex(ValueError, "integrity verification"):
                _read_holdout_download(endpoint, row)

    def test_review_releases_claim_transaction_before_transport_and_fences_commit(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(uuid4(), 4), ("queued",)]
        active = False

        @contextmanager
        def transaction(*_):
            nonlocal active
            self.assertFalse(active)
            active = True
            try:
                yield cursor
            finally:
                active = False

        def evaluate(*_, renew):
            self.assertFalse(active)
            renew()
            return {"questions_checked": 1}

        cursor.rowcount = 1
        with (
            patch("research.evaluation.development_review.evaluator_cursor", transaction),
            patch("research.evaluation.development_review._snapshot", return_value=object()),
            patch("research.evaluation.development_review._evaluate", side_effect=evaluate),
        ):
            self.assertTrue(work_development_review(None, None, None, self.scope, ranker=object()))
        _, claim, renewal, commit = cursor.execute.call_args_list
        self.assertEqual(claim.args[1][0], commit.args[1][-1])
        self.assertIn("r.lease_until > clock_timestamp()", commit.args[0])
        self.assertIn("r.claim_token = %s", renewal.args[0])
        self.assertIn("c.row_version = r.revision", commit.args[0])

    def test_experiment_filters_and_anchor_reach_database_before_limit(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = (1,)
        cursor.fetchall.return_value = []

        @contextmanager
        def authorize(*_):
            yield cursor, None

        after = UUID(int=150)
        result = PostgresInspection(authorize).experiments(
            self.scope, None, uuid4(), status="succeeded", kind="candidate", after=after, limit=52)
        self.assertEqual(result, [])
        sql, params = cursor.execute.call_args.args
        for predicate in ("e.id >= %s", "e.kind = %s", "state.public_status = %s"):
            self.assertLess(sql.index(predicate), sql.index("ORDER BY e.id LIMIT"))
        self.assertEqual(params[-7:], (after, after, "candidate", "candidate", "succeeded", "succeeded", 52))

    def test_durable_filtered_pages_include_matches_beyond_row_101(self):
        catalog = MagicMock()
        catalog.project.return_value = ProjectView(id=self.scope.project_id, workspace_id=self.scope.workspace_id,
                                                   name="Scoped", durable=True)
        client = TestClient(create_app(self.verifier, report_catalog=catalog, runtime_mode=ApiMode.DURABLE))
        token = sign_hs256_token("s" * 32, {"iss": "issuer", "aud": "audience", "sub": "tester", "exp": time() + 60})
        headers = {"Authorization": f"Bearer {token}"}
        campaign = uuid4()
        rows = [ExperimentView(id=UUID(int=number), kind="candidate", config=CandidateConfig(),
                               status="planned" if number <= 150 else "succeeded")
                for number in range(1, 251)]

        def read_page(scope, who, ident, *, after=None, limit, status, kind):
            self.assertEqual((scope, who.subject, ident), (self.scope, "tester", campaign))
            return [row for row in rows if row.status == status and row.kind == kind
                    and (after is None or row.id >= after)][:limit]

        catalog.inspection.experiments.side_effect = read_page
        url = f"/api/v1/workspaces/{self.scope.workspace_id}/projects/{self.scope.project_id}/campaigns/{campaign}/experiments"
        cursor = None
        seen = []
        for _ in range(4):
            params = {"limit": 25, "status": "succeeded", "kind": "candidate"}
            if cursor is not None:
                params["cursor"] = cursor
            response = client.get(url, headers=headers, params=params)
            self.assertEqual(response.status_code, 200, response.text)
            page = response.json()
            seen.extend(item["id"] for item in page["items"])
            cursor = page["next_cursor"]
        self.assertIsNone(cursor)
        self.assertEqual(seen, [str(row.id) for row in rows[150:]])

    def test_development_sample_is_frozen_and_independent_of_input_order(self):
        queries = {f"q{number:02}": f"Question {number}" for number in range(40)}
        labels = {key: {"doc"} for key in queries}
        ranker = MagicMock(side_effect=lambda docs, prompts, config: {key: ["doc"] for key in prompts})
        inputs = [{"doc": "content"}, {"doc": "reference"}, [(uuid4(), "baseline", {})], ranker]
        for ordered in (queries, dict(reversed(list(queries.items())))):
            review = review_candidates(MagicMock(queries=ordered, labels=labels), *inputs, sample_seed="frozen-split")
            self.assertEqual(review["questions_checked"], 25)
            self.assertEqual(review["sample_policy"], "frozen-hash-sample-v1")
        first, second = [list(call.args[1]) for call in ranker.call_args_list]
        self.assertEqual(first, second)
        self.assertNotEqual(set(first), set(list(queries)[:25]))

    def test_operation_identity_changes_with_effective_output_cap(self):
        evidence = BaselineEvidence(recall_at_10=0.3, mrr_at_10=0.2, question_count=3)
        first = GatewayRequest(kind="plan", objective="Compare", baseline=evidence, max_output_tokens=128)
        second = GatewayRequest(kind="plan", objective="Compare", baseline=evidence, max_output_tokens=256)
        self.assertNotEqual(first.operation_digest("plan"), second.operation_digest("plan"))
        self.assertNotEqual(first.operation_digest("plan"), first.operation_digest("alternate"))

    def test_embedding_cache_rejects_non_finite_and_oversized_payloads(self):
        self.assertEqual(_cached_vectors(compress(pack("!ff", 1.0, 0.0)), 1, 2), [(1.0, 0.0)])
        for payload in (pack("!ff", float("nan"), 0.0), bytes(1024 * 1024)):
            with self.assertRaises(EmbeddingAdmissionError):
                _cached_vectors(compress(payload), 1, 2)

    def test_bearer_with_non_ascii_or_padded_segments_fails_cleanly(self):
        for token in ("☃.e30.dA", "e30=.e30.dA"):
            with self.assertRaises(TokenError):
                self.verifier.verify(token)

    def test_finding_claim_commits_before_projection_and_acks_with_lease(self):
        cursor = MagicMock()
        event, finding, campaign = (uuid4() for _ in range(3))
        cursor.fetchone.side_effect = [(event, finding, campaign, 2, "title", "body", "observation", "active"),
                                      ("publishing", 3, 1)]
        active = False

        @contextmanager
        def transaction(_):
            nonlocal active
            self.assertFalse(active)
            active = True
            try:
                yield cursor
            finally:
                active = False

        def publish(*_):
            self.assertFalse(active)
            raise OpenSearchError("temporary unavailability", status=503)

        with patch("research.knowledge.durable_findings.PostgresJobs._transaction", transaction):
            self.assertTrue(deliver_finding(None, self.scope, MagicMock(publish_finding=publish)))
        claim, ack = cursor.execute.call_args_list[-2:]
        self.assertEqual(ack.args[1][0], "pending")
        self.assertEqual(ack.args[1][-2:], (claim.args[1][0], 3))
        enqueue_finding(cursor, (self.scope.workspace_id, self.scope.project_id, campaign), finding)
        sql = cursor.execute.call_args.args[0]
        self.assertIn("attempt_count)", sql)
        self.assertIn("clock_timestamp(), 0)", sql)

    def test_projection_replay_cannot_replace_same_revision_with_different_content(self):
        operator = MagicMock()
        index = OpenSearchKnowledgeIndex(operator, MagicMock())
        finding, body = uuid4(), {"title": "safe"}
        for version, stored, conflict in ((2, body, False), (3, {}, False), (2, {}, True)):
            operator._request.side_effect = [{}, OpenSearchError("conflict", status=409),
                                             {"_version": version, "_source": stored}]
            if conflict:
                with self.assertRaisesRegex(OpenSearchError, "conflicts with stored content"):
                    index.publish_finding(self.scope, finding, 2, body)
            else:
                index.publish_finding(self.scope, finding, 2, body)
            self.assertIn("version_type=external&", operator._request.call_args_list[-2].args[1])
