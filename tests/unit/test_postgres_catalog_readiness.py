from unittest import TestCase
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from research.api.app import create_app
from research.api.durable_reports import PostgresReportCatalog


class PostgresCatalogReadinessTests(TestCase):
    def setUp(self):
        self.connect = MagicMock()
        self.connection = self.connect.return_value.__enter__.return_value
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.catalog = PostgresReportCatalog(self.connect)

    def test_batches_schema_checks_under_the_same_restricted_transaction(self):
        self.catalog.check_ready()
        self.connect.assert_called_once_with()
        self.connection.transaction.assert_called_once_with()
        self.cursor.execute.assert_called_once()
        statements = [q.strip() for q in self.cursor.execute.call_args.args[0].split(";") if q.strip()]
        self.assertEqual(statements[0], "SET LOCAL ROLE ar_control")
        self.assertEqual(len(statements[1:]), 18)
        self.assertTrue(all(query.startswith("SELECT ") for query in statements[1:]))
        self.assertIn("ar.confirmation_report_evidence", statements[-1])

    def test_does_not_swallow_a_catalog_probe_failure(self):
        self.cursor.execute.side_effect = RuntimeError("schema probe failed")
        with self.assertRaisesRegex(RuntimeError, "schema probe failed"):
            self.catalog.check_ready()

    def test_optional_research_probes_reuse_restricted_transaction(self):
        self.catalog.check_ready(include_research=True)
        self.connect.assert_called_once_with()
        self.connection.transaction.assert_called_once_with()
        catalog, research = (call.args[0] for call in self.cursor.execute.call_args_list)
        self.assertIn("SET LOCAL ROLE ar_control", catalog)
        self.assertNotIn("SET LOCAL ROLE", research)
        self.assertIn("objective_review FROM ar.research_runs", research)
        self.assertIn("FROM ar.research_lane_history", research)
        self.assertIn("FROM ar.objective_model_calls", research)

    def test_optional_research_permission_failure_propagates(self):
        self.cursor.execute.side_effect = [None, PermissionError("research denied")]
        with self.assertRaisesRegex(PermissionError, "research denied"):
            self.catalog.check_ready(include_research=True)

    def test_combined_schema_and_permission_failures_surface_as_safe_http_503(self):
        client = TestClient(create_app(MagicMock(), report_catalog=self.catalog,
                                       repository_fixture_enabled=True))
        for failure, outcomes in (
            ("schema", [RuntimeError("private schema diagnostic")]),
            ("permission", [None, PermissionError("private role diagnostic")]),
        ):
            with self.subTest(failure=failure):
                self.connect.reset_mock()
                self.cursor.execute.side_effect = outcomes
                response = client.get("/health/ready")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["code"], "CATALOG_UNAVAILABLE")
                self.assertNotIn("private", response.text)
                self.connect.assert_called_once_with()
