import hashlib
import io
import json
import unittest
from unittest.mock import MagicMock
from uuid import uuid4

from research.evaluation.benchmark import BenchmarkInputs
from research.evaluation.private_validation import score_private_validation
from research.kernel import Scope


class TestPrivateValidation(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.protocol_id = uuid4()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.s3 = MagicMock()
        queries = {"v1": "seedling care"}
        qrels = {"v1": ["doc"]}
        self.digest = BenchmarkInputs.freeze("validation", queries, qrels, {"doc"}).content_digest
        self.bodies = {kind: json.dumps(data).encode() for kind, data in (("queries", queries), ("qrels", qrels))}
        self.objects = [
            (kind, "ar-benchmarks", kind, "exact-version", hashlib.sha256(body).hexdigest(), len(body))
            for kind, body in self.bodies.items()
        ]
        self.cursor.fetchall.side_effect = [self.objects, [("doc",)]]
        self.s3.get_object.side_effect = lambda **request: {
            "Body": io.BytesIO(self.bodies[request["Key"]]), "VersionId": request["VersionId"],
            "ServerSideEncryption": "AES256",
        }

    def score(self, rankings):
        return score_private_validation(self.connection, self.s3, scope=self.scope,
                                        protocol_id=self.protocol_id, rankings=rankings)

    def test_scores_aggregate_using_scoped_protocol_and_pinned_encrypted_versions(self):
        self.cursor.fetchone.side_effect = [(False,), (uuid4(), uuid4(), self.digest, 1)]
        metrics = self.score({"v1": ["doc"]})
        self.assertEqual((metrics.recall_at_10, metrics.mrr_at_10, metrics.question_count), (1, 1, 1))
        protocol_query = self.cursor.execute.call_args_list[3].args
        self.assertIn("split.split = 'validation'", protocol_query[0])
        self.assertEqual(protocol_query[1], (self.scope.workspace_id, self.scope.project_id, self.protocol_id))
        self.assertEqual([call.kwargs["VersionId"] for call in self.s3.get_object.call_args_list],
                         ["exact-version", "exact-version"])

    def test_missing_protocol_denies_object_access(self):
        self.cursor.fetchone.side_effect = [(False,), None]
        with self.assertRaisesRegex(ValueError, "No supported frozen validation protocol"):
            self.score({"v1": ["doc"]})
        self.s3.get_object.assert_not_called()

    def test_manifest_mismatch_cannot_produce_a_score(self):
        self.cursor.fetchone.side_effect = [(False,), (uuid4(), uuid4(), "0" * 64, 1)]
        with self.assertRaisesRegex(ValueError, "frozen manifest"):
            self.score({"v1": ["doc"]})
