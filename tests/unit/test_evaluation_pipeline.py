import hashlib
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from research.evaluation.benchmark import (
    FrozenSplitRef,
    SplitObjectRef,
    VersionedObject,
    load_frozen_labels,
    load_frozen_split,
    load_versioned_object,
)
from research.evaluation.metrics import Metrics
from research.evaluation.records import (
    EVALUATOR_ROLE,
    AttemptRecord,
    InMemoryEvaluationWriter,
)
from research.evaluation.smoke import evaluate_opensearch_smoke, load_synthetic_fixture, run_smoke
from research.experiments.opensearch import BM25_CONFIGS, OpenSearchError, OpenSearchOperator


def search_hits(*ids):
    return {"timed_out": False, "_shards": {"failed": 0}, "hits": {"hits": [{"_id": i} for i in ids]}}


class OfficialEvaluationWriterTests(unittest.TestCase):
    def setUp(self):
        self.workspace, self.project, self.campaign = uuid4(), uuid4(), uuid4()
        self.experiment, self.attempt, self.split = uuid4(), uuid4(), uuid4()
        self.writer = InMemoryEvaluationWriter()
        self.writer.register_split(self.workspace, self.project, self.split, "development")
        self.writer.register_attempt(AttemptRecord(
            self.workspace, self.project, self.campaign, self.experiment, self.attempt,
            purpose="development", status="succeeded",
        ))

    def record(self, **overrides):
        call = {
            "role": EVALUATOR_ROLE,
            "workspace_id": self.workspace, "project_id": self.project,
            "campaign_id": self.campaign, "experiment_id": self.experiment,
            "attempt_id": self.attempt, "split_id": self.split, "stage": "development",
            "evaluation_key": "dev-1", "evaluator_build": "evaluator-test",
            "input_sha256": "a" * 64, "passed": True,
            "metrics": Metrics(recall_at_10=1.0, mrr_at_10=1.0, question_count=3),
        }
        call.update(overrides)
        return self.writer.record_evaluation(**call)

    def test_records_official_evaluation_with_metrics_and_fingerprint(self):
        evaluation = self.record()
        self.assertEqual(len(evaluation.fingerprint), 64)
        self.assertTrue(all(char in "0123456789abcdef" for char in evaluation.fingerprint))
        self.assertEqual(
            [(m.name, m.value, m.unit, m.sample_count) for m in evaluation.metrics],
            [("recall_at_10", 1.0, "ratio", 3), ("mrr_at_10", 1.0, "ratio", 3)],
        )
        stored = self.writer.evaluations_for(self.workspace, self.project, self.campaign, self.experiment)
        self.assertEqual(stored, (evaluation,))
        self.assertEqual(
            self.writer.evaluations_for(self.workspace, self.project, self.campaign, uuid4()), (),
        )

    def test_only_the_evaluator_role_may_write(self):
        for role in ("ar_control", "ar_execution", "ar_research", ""):
            with self.subTest(role=role), self.assertRaises(PermissionError):
                self.record(role=role)

    def test_requires_a_succeeded_attempt_of_the_same_experiment(self):
        failed_attempt = uuid4()
        self.writer.register_attempt(AttemptRecord(
            self.workspace, self.project, self.campaign, self.experiment, failed_attempt,
            purpose="development", status="failed",
        ))
        with self.assertRaisesRegex(ValueError, "succeeded attempt"):
            self.record(attempt_id=failed_attempt)
        with self.assertRaisesRegex(ValueError, "unknown attempt"):
            self.record(attempt_id=uuid4())
        with self.assertRaisesRegex(ValueError, "unknown attempt"):
            self.record(experiment_id=uuid4())

    def test_stage_must_match_attempt_purpose_and_protocol_split(self):
        with self.assertRaisesRegex(ValueError, "stage must match"):
            self.record(stage="validation")
        wrong_split = uuid4()
        self.writer.register_split(self.workspace, self.project, wrong_split, "validation")
        with self.assertRaisesRegex(ValueError, "split must match"):
            self.record(split_id=wrong_split)
        with self.assertRaisesRegex(ValueError, "unknown split"):
            self.record(split_id=uuid4())

    def test_confirmation_stage_reads_the_validation_split(self):
        attempt, split = uuid4(), uuid4()
        self.writer.register_attempt(AttemptRecord(
            self.workspace, self.project, self.campaign, self.experiment, attempt,
            purpose="confirmation", status="succeeded",
        ))
        self.writer.register_split(self.workspace, self.project, split, "validation")
        evaluation = self.record(
            attempt_id=attempt, split_id=split, stage="confirmation", evaluation_key="conf-1",
        )
        self.assertEqual(evaluation.stage, "confirmation")

    def test_duplicate_scoring_of_attempt_and_stage_is_rejected(self):
        self.record()
        with self.assertRaisesRegex(ValueError, "duplicate official evaluation"):
            self.record(evaluation_key="dev-2")
        with self.assertRaisesRegex(ValueError, "duplicate evaluation_key"):
            other_attempt = uuid4()
            self.writer.register_attempt(AttemptRecord(
                self.workspace, self.project, self.campaign, self.experiment, other_attempt,
                purpose="development", status="succeeded",
            ))
            self.record(attempt_id=other_attempt)


class FrozenBenchmarkReadTests(unittest.TestCase):
    def setUp(self):
        self.queries = {"q1": "backup restore", "q2": "checksum integrity"}
        self.qrels = {"q1": ["restore"], "q2": ["recovery-check"]}
        self.store = {}
        objects = []
        for kind, payload in (("queries", self.queries), ("qrels", self.qrels)):
            data = json.dumps(payload, sort_keys=True).encode()
            version = f"v-{kind}-1"
            self.store[("ar-benchmarks", f"split/{kind}.json", version)] = VersionedObject(version, data)
            objects.append(SplitObjectRef(
                kind=kind, bucket="ar-benchmarks", object_key=f"split/{kind}.json",
                object_version=version, sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data),
            ))
        self.ref = FrozenSplitRef(uuid4(), uuid4(), uuid4(), "development", tuple(objects))
        self.fetch = lambda bucket, key, version: self.store.get((bucket, key, version))

    def test_loads_verified_queries_and_labels(self):
        queries, labels = load_frozen_split(self.ref, self.fetch)
        self.assertEqual(queries, self.queries)
        self.assertEqual(labels, {qid: set(ids) for qid, ids in self.qrels.items()})
        self.assertEqual(load_frozen_labels(self.ref, self.fetch), labels)

    def test_digest_mismatch_is_a_hard_failure(self):
        qrels = self.ref.object("qrels")
        key = ("ar-benchmarks", qrels.object_key, qrels.object_version)
        original = self.store[key].data
        tampered = original.replace(b"restore", b"restorX")  # same length, different bytes
        self.assertEqual(len(tampered), len(original))
        self.store[key] = VersionedObject(qrels.object_version, tampered)
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            load_frozen_labels(self.ref, self.fetch)

    def test_version_mismatch_is_a_hard_failure(self):
        qrels = self.ref.object("qrels")
        key = ("ar-benchmarks", qrels.object_key, qrels.object_version)
        original = self.store[key]
        self.store[key] = VersionedObject("v-qrels-999", original.data)
        with self.assertRaisesRegex(ValueError, "version mismatch"):
            load_versioned_object(qrels, self.fetch)

    def test_missing_object_is_a_hard_failure(self):
        with self.assertRaisesRegex(ValueError, "benchmark object is missing"):
            load_frozen_labels(self.ref, lambda bucket, key, version: None)

    def test_labels_outside_the_frozen_queries_are_rejected(self):
        qrels = self.ref.object("qrels")
        data = json.dumps({"qX": ["restore"]}).encode()
        key = ("ar-benchmarks", qrels.object_key, qrels.object_version)
        self.store[key] = VersionedObject(qrels.object_version, data)
        tampered = FrozenSplitRef(self.ref.workspace_id, self.ref.project_id, self.ref.split_id,
                                  "development", (
                                      self.ref.object("queries"),
                                      SplitObjectRef("qrels", "ar-benchmarks", qrels.object_key,
                                                     qrels.object_version,
                                                     hashlib.sha256(data).hexdigest(), len(data)),
                                  ))
        with self.assertRaisesRegex(ValueError, "outside the frozen queries"):
            load_frozen_split(tampered, self.fetch)


class OpenSearchFailureGateTests(unittest.TestCase):
    def setUp(self):
        self.operator = OpenSearchOperator("https://search.example:9200", "benchmark", "test-password")

    def test_partial_bulk_write_for_multiple_documents_fails_and_cleans_up(self):
        with patch.object(self.operator, "_request", side_effect=[
            {"acknowledged": True},
            {"errors": False, "items": [{}]},  # two documents, only one item back
            {"acknowledged": True},
        ]) as request:
            with self.assertRaisesRegex(OpenSearchError, "bulk indexing did not complete"):
                self.operator.rank({"a": "one", "b": "two"}, {"q": "query"}, BM25_CONFIGS[0], 10)
        self.assertEqual(request.call_args.args[0], "DELETE")

    def test_unacknowledged_index_creation_stops_before_indexing(self):
        with patch.object(self.operator, "_request", return_value={"acknowledged": False}) as request:
            with self.assertRaisesRegex(OpenSearchError, "was not acknowledged"):
                self.operator.rank({"a": "text"}, {"q": "query"}, BM25_CONFIGS[0], 10)
        self.assertEqual(request.call_count, 1)

    def test_wrong_credentials_fail_the_run(self):
        with patch.object(self.operator, "_request", side_effect=OpenSearchError("PUT returned HTTP 401")):
            with self.assertRaisesRegex(OpenSearchError, "HTTP 401"):
                self.operator.rank({"a": "text"}, {"q": "query"}, BM25_CONFIGS[0], 10)

    def test_malformed_search_response_fails_and_cleans_up(self):
        with patch.object(self.operator, "_request", side_effect=[
            {"acknowledged": True}, {"errors": False, "items": [{}]},
            {"unexpected": "shape"}, {"acknowledged": True},
        ]) as request:
            with self.assertRaisesRegex(OpenSearchError, "invalid search response"):
                self.operator.rank({"a": "text"}, {"q": "query"}, BM25_CONFIGS[0], 10)
        self.assertEqual(request.call_args.args[0], "DELETE")

    def test_cross_index_family_access_is_refused_before_any_request(self):
        with patch.object(self.operator, "_request") as request:
            with self.assertRaisesRegex(OpenSearchError, "outside /ar-cand-smoke-"):
                self.operator._search("/ar-knowledge-private", "query", 10)
        request.assert_not_called()

    def test_every_request_stays_inside_the_owned_index_family(self):
        with patch.object(self.operator, "_request", side_effect=[
            {"acknowledged": True}, {"errors": False, "items": [{}]}, search_hits("a"),
            {"acknowledged": True},
        ]) as request:
            self.operator.rank({"a": "text"}, {"q": "query"}, BM25_CONFIGS[1], 10)
        for call in request.call_args_list:
            self.assertTrue(call.args[1].startswith("/ar-cand-smoke-"), call.args[1])


class MeasurementRecordTests(unittest.TestCase):
    def test_default_smoke_report_is_unchanged_and_byte_stable(self):
        plain = run_smoke()
        self.assertNotIn("measurements", plain)
        self.assertEqual(plain, run_smoke())
        self.assertEqual(
            json.dumps(plain, indent=2, sort_keys=True), json.dumps(run_smoke(), indent=2, sort_keys=True),
        )

    def test_measured_smoke_adds_only_the_measurements_key(self):
        plain = run_smoke()
        measured = run_smoke(measure=True)
        self.assertEqual({key: value for key, value in measured.items() if key != "measurements"}, plain)
        runs = measured["measurements"]["runs"]
        self.assertEqual(set(runs), {"baseline", "candidate"})
        for record in runs.values():
            self.assertGreaterEqual(record["elapsed_ms"], 0)
            self.assertEqual(record["searches"], 3)
            self.assertEqual(record["documents_indexed"], 13)
            self.assertEqual(record["operator_version"], "lexical-smoke-v1")

    def test_measured_opensearch_report_keeps_old_keys_and_adds_counts(self):
        fixture = load_synthetic_fixture()
        public_inputs = {key: fixture[key] for key in ("documents", "questions")}
        payload = {
            "opensearch_version": "3.10.1",
            "inputs_sha256": hashlib.sha256(json.dumps(
                public_inputs, sort_keys=True, separators=(",", ":"),
            ).encode()).hexdigest(),
            "runs": [
                {"config": {"b": 0.0, "k1": 1.2, "analyzer": "standard", "shards": 1},
                 "rankings": {"q1": [], "q2": ["recovery-check"], "q3": ["versioning"]}},
                {"config": {"b": 0.75, "k1": 1.2, "analyzer": "standard", "shards": 1},
                 "rankings": {"q1": ["restore"], "q2": ["recovery-check"], "q3": ["versioning"]}},
            ],
        }
        plain = evaluate_opensearch_smoke(payload)
        measured = evaluate_opensearch_smoke(payload, measure=True)
        self.assertNotIn("measurements", plain)
        self.assertEqual({key: value for key, value in measured.items() if key != "measurements"}, plain)
        self.assertGreaterEqual(measured["measurements"]["scoring_elapsed_ms"], 0)
        self.assertEqual(measured["measurements"]["runs"]["baseline"]["searches"], 3)
        self.assertEqual(measured["measurements"]["runs"]["candidate"]["documents_ranked"], 3)


if __name__ == "__main__":
    unittest.main()
