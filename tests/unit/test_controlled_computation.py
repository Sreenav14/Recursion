from contextlib import contextmanager
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from research.api.object_storage import sha256_hex
from research.evaluation import controlled_computation as computation
from research.evaluation.repository_fixtures import FIXTURES
from research.kernel import Scope
from research.kernel.research_contracts import ResearchLane, ResearchRun
from research.orchestration.research_coordinator import experiment_successor
from research.persistence import computation_reports
from research.persistence.experiment_slot import experiment_slot


class ControlledComputationTests(unittest.TestCase):
    def test_registered_followup_and_independent_confirmation(self):
        fixture = FIXTURES["controlled_dedup_v1"]
        first = fixture.experiment()
        self.assertEqual(first["candidate_history"][0]["status"], "rejected_changed_output")
        self.assertGreater(first["specialist"]["mismatched_cases"], 0)
        self.assertEqual(first["specialist"]["development_sha256"], first["development_sha256"])
        self.assertEqual(experiment_successor("experiment", first, fixture)[0], "adaptive")
        timing = {"baseline_ns": 100, "selected_ns": 60, "accepted": True}
        with patch.object(computation, "_compare", return_value=timing) as compare:
            followup = fixture.followup(first)
            result = fixture.confirm(followup["selected_candidate"])
        self.assertEqual(compare.call_count, 2)
        self.assertEqual(experiment_successor("adaptive", followup, fixture), ("confirmation", {}))
        with self.assertRaises(ValueError):
            experiment_successor("experiment", followup, fixture)
        with self.assertRaises(ValueError):
            experiment_successor("adaptive", first, fixture)
        self.assertEqual(result["status"], "confirmed_improvement")
        self.assertNotEqual(first["development_sha256"], result["confirmation_sha256"])
        with self.assertRaises(ValueError):
            fixture.confirm("sorted_set")
        with self.assertRaises(ValueError):
            fixture.followup(first | {"development_sha256": "changed"})

    def test_no_gain_and_forged_evaluator_receipts_cannot_advance(self):
        fixture = FIXTURES["controlled_dedup_v1"]
        with patch.object(computation, "_compare", return_value={"selected_ns": 100, "accepted": False}):
            result = fixture.followup(fixture.experiment())
        self.assertEqual(result["candidate_history"][-1]["status"], "no_gain")
        self.assertEqual(experiment_successor("adaptive", result, fixture), (None, {}))
        with self.assertRaises(ValueError):
            experiment_successor("adaptive", result | {"patch": {}}, fixture)

    def test_timing_slot_defers_when_busy_and_releases_on_failure(self):
        connection = Mock()
        connection.execute.return_value.fetchone.return_value = (False,)
        with experiment_slot(connection) as acquired:
            self.assertFalse(acquired)
        self.assertEqual(connection.execute.call_count, 1)
        connection.execute.return_value.fetchone.return_value = (True,)
        with self.assertRaises(RuntimeError), experiment_slot(connection) as acquired:
            self.assertTrue(acquired)
            raise RuntimeError("worker interrupted")
        self.assertIn("pg_advisory_unlock", connection.execute.call_args.args[0])

    def test_report_publisher_records_the_verified_version_once(self):
        scope, plan = Scope(workspace_id=uuid4(), project_id=uuid4()), uuid4()
        lane = ResearchLane(status="succeeded", attempt=1, evidence={"status": "no_qualifying_candidate"})
        run = ResearchRun(plan_id=plan, plan_sha256="a" * 64, fixture="controlled_dedup_v1",
                          investigation=lane, experiment=lane, confirmation_required=True)
        cursor, staging, storage = Mock(), Mock(), Mock()

        @contextmanager
        def transaction():
            yield cursor

        with (patch.object(computation_reports, "PostgresJobs") as jobs,
              patch.object(computation_reports.PostgresResearchRuns, "_view", return_value=run),
              patch.object(computation_reports, "store_versioned_json", return_value="exact-version") as store):
            jobs.return_value._transaction.side_effect = transaction
            content = computation_reports.computation_report_bytes(run)
            digest = sha256_hex(content)
            key = f"{scope.workspace_id}/{scope.project_id}/{plan}/computation-report/{digest}.json"
            cursor.fetchone.side_effect = [None, (plan,), None, ("ar-reports", key, "exact-version", digest, len(content))]
            computation_reports.publish_computation_report(Mock(), storage, scope, plan, staging)
            computation_reports.publish_computation_report(Mock(), storage, scope, plan, staging)
        store.assert_called_once_with(storage, "ar-reports", key, content)
        staging.registered.assert_called_once_with(cursor, "ar-reports", key, "exact-version")
        inserted = [call.args[1] for call in cursor.execute.call_args_list if "INSERT INTO ar.artifacts" in call.args[0]]
        self.assertEqual(len(inserted), 1)
        self.assertEqual(inserted[0][5:9], (key, "exact-version", digest, len(content)))
