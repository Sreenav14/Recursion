import json
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from research.kernel import Scope
from research.api.auth import Principal
from research.api.durable_reports import PostgresReportCatalog
from research.persistence.report_publication import publish_confirmed_report


class TestConfirmedReportPublication(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.campaign, self.finalization, self.protocol, self.dataset, self.source, self.version = (
            uuid4() for _ in range(6))
        self.read, self.write = MagicMock(), MagicMock()
        self.values = (self.finalization, 8, self.protocol, self.dataset, 0.1, 500, 0.5, 0.75,
                       {"bm25_b": 0.75}, {"bm25_b": 0.0}, True, True, 10, 10)
        self.frozen = (uuid4(), "a" * 64, "b" * 64, "c" * 64, "opensearch-bm25-v1", "evaluator-v1",
                       {"holdout": "d" * 64, "validation": "e" * 64})
        self.read.fetchone.side_effect = [None, self.values, self.frozen]
        self.read.fetchall.side_effect = [[(self.source, self.version, "1" * 64)], [("opensearch-bm25",)],
                                         [(uuid4(), uuid4(), "confirmation", "opensearch-bm25", "3.1.0",
                                           "3" * 64, ["2" * 64])],
                                         [("private-validation-v1:fixture",)], [("4" * 64,)],
                                         [("route", uuid4(), "rate-v1", 2, 500, 1, 0)],
                                         [(uuid4(), uuid4(), "candidate", 0.75, 10, True)], []]
        self.stored = MagicMock(return_value="stored-version")

    def publish(self):
        cursors = iter((self.read, self.write))

        @contextmanager
        def transaction(*args):
            yield next(cursors)

        with (
            patch("research.persistence.report_publication.PostgresJobs._transaction", transaction),
            patch("research.persistence.report_publication.store_versioned_json", self.stored),
        ):
            return publish_confirmed_report(object(), object(), scope=self.scope, campaign_id=self.campaign)

    def test_records_only_public_aggregate_report_and_exact_artifacts(self):
        self.write.fetchone.side_effect = [("finalizing", 8), None, self.values, (uuid4(),), (uuid4(),), (7,)]
        report = self.publish()
        self.assertEqual(report.outcome, "verified_improvement")
        self.assertEqual(report.verification_status, "independently_evaluated")
        self.assertTrue(report.verify_fingerprint())
        self.assertEqual(self.stored.call_count, 2)
        payload = json.loads(self.stored.call_args_list[0].args[-1])
        self.assertEqual(payload["reproducibility"]["source_versions"], {str(self.source): str(self.version)})
        provenance = payload["reproducibility"]["provenance"]
        self.assertEqual(provenance["split_digests"]["holdout"], "d" * 64)
        self.assertEqual(provenance["ranking_attempts"][0]["engine_version"], "3.1.0")
        self.assertEqual(provenance["ranking_attempts"][0]["ranking_artifact_sha256"], ["2" * 64])
        self.assertEqual(provenance["ranking_attempts"][0]["runtime_build_sha256"], "3" * 64)
        self.assertEqual(provenance["confirmation_runtime_builds"], ["4" * 64])
        self.assertEqual(provenance["provider_usage"][0]["unresolved_attempts"], 1)
        self.assertEqual(provenance["validation_aggregates"][0]["sample_count"], 10)
        self.assertEqual(provenance["source_digests"], {str(self.source): "1" * 64})
        self.assertEqual(payload["winner_holdout_recall_at_10"], 0.75)
        self.assertEqual(payload["recommended_config"]["bm25_b"], 0.0)
        self.assertEqual((payload["evaluation_stage"], payload["outcome_reason"]), ("confirmation", "confirmed_gain"))
        self.assertFalse(report.model_copy(update={"outcome_reason": "evaluation_inconclusive"}).verify_fingerprint())
        self.assertEqual(payload["retrieval_backend"], "opensearch-bm25")
        self.assertEqual(payload["confirmation_sample_counts"], {"baseline": 10, "candidate": 10})
        self.assertNotIn("private_object_key", payload)
        calls = [call.args[0] for call in self.write.execute.call_args_list]
        self.assertTrue(any("INSERT INTO ar.reports" in statement for statement in calls))
        self.assertTrue(any("UPDATE ar.campaigns" in statement for statement in calls))
        self.assertEqual([row[4] for row in self.write.executemany.call_args.args[1]],
                         ["campaign.completed", "report.published"])

    def test_revision_change_during_staging_cannot_publish(self):
        self.write.fetchone.side_effect = [("finalizing", 9), None]
        with self.assertRaisesRegex(ValueError, "changed during report staging"):
            self.publish()
        self.assertEqual(self.write.execute.call_count, 2)

    def test_confirmation_at_threshold_retains_baseline(self):
        self.values = (*self.values[:7], 0.6, *self.values[8:])
        self.read.fetchone.side_effect = [None, self.values, self.frozen]
        self.write.fetchone.side_effect = [("finalizing", 8), None, self.values, (uuid4(),), (uuid4(),), (7,)]
        report = self.publish()
        self.assertEqual(report.outcome, "no_verified_improvement")
        self.assertEqual(report.outcome_reason, "confirmation_gain_below_threshold")
        self.assertEqual(report.recommended_config.bm25_b, 0.75)
        self.assertEqual(report.winner_config["bm25_b"], 0.0)

    def test_ineligible_confirmation_is_inconclusive_even_above_threshold(self):
        self.values = (*self.values[:11], False, *self.values[12:])
        self.read.fetchone.side_effect = [None, self.values, self.frozen]
        self.write.fetchone.side_effect = [("finalizing", 8), None, self.values, (uuid4(),), (uuid4(),), (7,)]
        report = self.publish()
        self.assertEqual(report.outcome, "inconclusive")
        self.assertEqual(report.outcome_reason, "confirmation_constraints_failed")
        self.assertEqual(report.confirmation_eligible, {"baseline": True, "candidate": False})
        self.assertEqual(report.recommended_config.bm25_b, 0.75)

    def test_existing_report_replays_without_storage_writes(self):
        self.write.fetchone.side_effect = [("finalizing", 8), None, self.values, (uuid4(),), (uuid4(),), (7,)]
        published = self.publish()
        self.stored.reset_mock()
        self.read.fetchone.side_effect = [(published.model_dump(mode="json"),)]
        self.assertEqual(self.publish(), published)
        self.stored.assert_not_called()

    def test_missing_membership_does_not_query_report_tables(self):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = None
        catalog = PostgresReportCatalog(lambda: connection)
        self.assertIsNone(catalog.get(self.scope, self.campaign, Principal(
            subject="outsider", issuer="issuer", workspace_ids=frozenset({self.scope.workspace_id}))))
        self.assertEqual(cursor.execute.call_count, 3)
        membership_query = cursor.execute.call_args
        self.assertIn("account.disabled_at IS NULL", membership_query.args[0])
        self.assertEqual(membership_query.args[1], (self.scope.workspace_id, "issuer", "outsider"))

    def test_persisted_event_projection_redacts_private_fields_and_keeps_sequence(self):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (uuid4(), "viewer")
        now = datetime.now(timezone.utc)
        cursor.fetchall.return_value = [
            (3, "attempt.completed", 1, {"stage": "confirmation", "score": 1.0}, now),
            (4, "campaign.completed", 1, {"status": "completed", "outcome": "inconclusive", "score": 1.0}, now),
        ]
        catalog = PostgresReportCatalog(lambda: connection)
        snapshot = SimpleNamespace(event_sequence=4)
        with patch.object(catalog, "_campaigns", return_value=[snapshot]):
            _, events = catalog.campaign_events(self.scope, Principal(subject="viewer", issuer="issuer"),
                                                self.campaign, 2)
        self.assertEqual([(event.sequence, event.event_type, event.payload) for event in events], [
            (3, "campaign.activity", {}),
            (4, "campaign.completed", {"status": "completed", "outcome": "inconclusive"}),
        ])
        self.assertEqual(cursor.execute.call_args.args[1], (self.scope.workspace_id, self.scope.project_id,
                                                            self.campaign, 2, 4))
