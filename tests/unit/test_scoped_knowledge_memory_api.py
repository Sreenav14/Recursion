"""No-spend HTTP checks for scoped research memory and knowledge projections."""

from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient

from research.api import Hs256Verifier, create_app
from research.api.contracts import ProjectView
from research.api.durable_reports import PostgresReportCatalog
from research.kernel import Scope, fingerprint
from research.persistence.research_intake import PostgresResearchIntake

from .test_api import AUDIENCE, ISSUER, SECRET, _headers


class ScopedKnowledgeMemoryApiTest(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.path = f"/api/v1/workspaces/{self.scope.workspace_id}/projects/{self.scope.project_id}"
        self.cursor = Mock()
        self.actor = uuid4()
        self.connect = Mock(side_effect=AssertionError("Test must not connect to PostgreSQL"))
        self.catalog = Mock(spec=PostgresReportCatalog)
        self.catalog.project.side_effect = self.lookup_project
        self.authorize = Mock(side_effect=lambda *a, **k: nullcontext((self.cursor, self.actor)))
        self.catalog.research = PostgresResearchIntake(self.authorize, self.connect)
        self.catalog.knowledge_usage.side_effect = PostgresReportCatalog.knowledge_usage.__get__(
            self.catalog, PostgresReportCatalog,
        )
        self.catalog._authorized.side_effect = self.authorize
        self.index = Mock()
        self.client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE),
                                            report_catalog=self.catalog, knowledge_index=self.index))
        self.addCleanup(self.client.close)

    def lookup_project(self, scope, who):
        if scope == self.scope and who.subject in {"alice", "reader"}:
            return ProjectView(id=scope.project_id, workspace_id=scope.workspace_id, name="Synthetic QA", durable=True)
        return None

    def test_memory_projects_scoped_terminal_rows_with_receipt_fingerprints(self):
        plan, digest = uuid4(), "a" * 64
        other_plan, other_digest = uuid4(), "b" * 64
        receipts = [{"fixture_internal_detail": "do not render this"}]
        self.cursor.fetchone.return_value = ("active",)
        self.cursor.fetchall.return_value = [
            (plan, digest, "Compare small algorithms", "algorithm_experimentation", "keep_baseline",
             "independent", receipts),
            (other_plan, other_digest, "Check incomplete investigation", "exploratory_research",
             "unknown-new-outcome", "run_status", []),
        ]
        result = self.client.get(self.path + "/research/memory", headers=_headers("reader"))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), [
            dict(plan_id=str(plan), plan_sha256=digest, objective="Compare small algorithms",
                 domain="algorithm_experimentation", outcome="keep_baseline", evidence="independent",
                 receipt_sha256=fingerprint([digest, "keep_baseline", "independent", receipts])),
            dict(plan_id=str(other_plan), plan_sha256=other_digest, objective="Check incomplete investigation",
                 domain="exploratory_research", outcome="inconclusive", evidence="run_status",
                 receipt_sha256=fingerprint([other_digest, "unknown-new-outcome", "run_status", []])),
        ])
        scope_query = self.cursor.execute.call_args.args
        self.assertEqual(scope_query[1], (self.scope.workspace_id, self.scope.project_id, None, None))
        self.assertEqual(self.authorize.call_args.args[0], self.scope.workspace_id)
        self.assertEqual(self.authorize.call_args.args[1].subject, "reader")
        self.assertEqual(self.authorize.call_args.kwargs, {"write": False})
        self.connect.assert_not_called()

    def test_findings_trim_query_and_use_exact_scope_and_limit(self):
        self.index.search_findings.return_value = [{"title": "Prior result", "score": 0.75}]
        response = self.client.get(self.path + "/knowledge/findings", params={"q": " result ", "limit": 2},
                                   headers=_headers("reader"))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"items": [{"title": "Prior result", "score": 0.75}]})
        self.index.search_findings.assert_called_once_with(self.scope, "result", 2)
        for params in ({"q": "  "}, {"q": "result", "limit": 101}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get(self.path + "/knowledge/findings", params=params,
                                                 headers=_headers()).status_code, 422)
        self.assertEqual(self.index.search_findings.call_count, 1)

    def test_usage_maps_exact_totals_without_float_conversion(self):
        self.cursor.fetchall.return_value = [("search", 2, 9007199254740993, 13, 1, 50)]
        response = self.client.get(self.path + "/knowledge/usage", headers=_headers("reader"))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"items": [{"operation": "search", "calls": 2,
                         "tokens": "9007199254740993", "spent_micros": "13",
                         "unsettled_calls": 1, "reserved_micros": "50"}]})
        self.assertEqual(self.cursor.execute.call_args.args[1], (self.scope.workspace_id, self.scope.project_id))

    def test_read_routes_require_authentication_and_project_lookup(self):
        wrong_project = self.path.replace(str(self.scope.project_id), str(uuid4()))
        for suffix in ("/research/memory", "/knowledge/findings?q=result", "/knowledge/usage"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.client.get(self.path + suffix).status_code, 401)
                self.assertEqual(self.client.get(wrong_project + suffix, headers=_headers()).status_code, 404)
        self.authorize.assert_not_called()
        self.index.search_findings.assert_not_called()

