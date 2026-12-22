"""Scoped, no-spend API seam for automatically prepared Python evaluation."""

from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from research.api import Hs256Verifier, create_app
from research.api.contracts import ProjectView
from research.api.durable_reports import PostgresReportCatalog
from research.kernel import Problem, Scope
from research.persistence.python_plan_review import PythonPlanReviews

from .test_api import AUDIENCE, ISSUER, SECRET, _headers


class PythonEvaluationEntryPointTest(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.actor, self.plan = uuid4(), uuid4()
        self.digest = "a" * 64
        self.now = datetime.now(timezone.utc)
        self.cursor = Mock()
        self.path = (f"/api/v1/workspaces/{self.scope.workspace_id}/projects/{self.scope.project_id}"
                     f"/research/intakes/{self.plan}/python-review")
        self.body = {"plan_sha256": self.digest, "revision": 1}
        self.catalog = Mock(spec=PostgresReportCatalog)
        self.catalog.project.side_effect = lambda scope, who: (
            ProjectView(id=scope.project_id, workspace_id=scope.workspace_id, name="Scoped QA", durable=True)
            if scope == self.scope and who.subject in {"alice", "viewer"} else None
        )
        self.catalog.research = Mock()
        self.setup_cursor = Mock()
        self.setup_cursor.fetchone.return_value = None
        self.catalog.research._project.side_effect = lambda *args, **kwargs: nullcontext(
            (self.setup_cursor, self.actor),
        )
        self.catalog.research_runs = Mock()
        self.catalog.python_plan_reviews = PythonPlanReviews(
            Mock(return_value=nullcontext((self.cursor, self.actor))),
        )
        self.catalog.python_evaluation_packages = Mock()
        self.catalog.python_evaluation_packages.discover.return_value = SimpleNamespace(
            status="missing_assets", suggested_metric="rmse", suggested_k=None, suggested_metric_reason=None,
            automatic_setup_blocker="approved_runtime_required", private_targets=[314159],
        )
        self.client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=self.catalog))
        self.addCleanup(self.client.close)

    def test_authenticated_prepare_only_returns_actionable_exact_scoped_runtime_blocker(self):
        self.cursor.fetchone.side_effect = [
            (True,), (self.digest, 1, "true", "owner", {"python_evaluation_draft": True, "revision": 1}), None, (True,), None, None, (True,),
            ("pending", None, self.now, None),
        ]
        saved = self.client.post(self.path, json=self.body, headers=_headers())
        self.assertEqual(saved.status_code, 202, saved.text)
        self.assertEqual(saved.json()["status"], "pending")
        self.assertIsNone(saved.json()["automatic_start"])
        inserts = [(args[0], args[1]) for args, _ in self.cursor.execute.call_args_list if "INSERT INTO" in args[0]]
        self.assertEqual(len(inserts), 1)
        self.assertIn("ar.python_plan_review_requests", inserts[0][0])
        self.assertEqual(inserts[0][1], (self.scope.workspace_id, self.scope.project_id, self.plan, self.digest, self.actor))
        self.cursor.fetchone.side_effect = [
            (self.digest,), (True,), ("pending", None, self.now, None), (False,), (False,),
        ]
        status = self.client.get(self.path, headers=_headers())
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual((status.json()["status"], status.json()["suggested_evaluation_metric"],
                          status.json()["automatic_setup_blocker"]),
                         ("pending", "rmse", "approved_runtime_required"))
        self.assertNotIn("314159", status.text)
        self.assertIsNone(status.json()["automatic_start"])
        self.catalog.research_runs.approve.assert_not_called()

    def test_review_discovery_lock_is_retryable_without_dispatch(self):
        from psycopg.errors import LockNotAvailable

        rows = [(self.digest,), (True,), ("pending", None, self.now, None), (False,), (False,)]
        self.cursor.fetchone.side_effect = rows * 2
        packages = self.catalog.python_evaluation_packages
        packages.discover.side_effect = [LockNotAvailable("private lock details"), packages.discover.return_value]
        blocked = self.client.get(self.path, headers=_headers())
        self.assertEqual((blocked.status_code, blocked.json()["code"]), (503, "PROJECT_TEMPORARILY_BUSY"))
        self.assertNotIn("private lock details", blocked.text)
        recovered = self.client.get(self.path, headers=_headers())
        self.assertEqual((recovered.status_code, recovered.json()["status"]), (200, "pending"))
        self.catalog.research_runs.approve.assert_not_called()
        self.assertFalse(any("INSERT INTO" in call.args[0] for call in self.cursor.execute.call_args_list))

    def test_exact_metered_opt_out_records_consent_while_worker_is_temporarily_offline(self):
        from research.persistence.python_plan_review import PythonPlanReviewView

        self.catalog.research.read.return_value = SimpleNamespace(objective_review_pending=False)
        self.catalog.research_runs.objective_worker_ready.return_value = False
        runtime = SimpleNamespace(local_development=True)
        review = PythonPlanReviewView(status="approved", requested_at=self.now, decided_at=self.now, reason=None,
                                      automatic_start="authorized")
        with (patch("research.intelligence.model_runtime.automatic_python_model_pin",
                    return_value="b"*64), patch.object(self.catalog.python_plan_reviews, "request",
                    return_value=review) as record,
              TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=self.catalog,
                                    repository_fixture_enabled=True, objective_model_runtime=runtime,
                                    python_phase1_scopes=frozenset({self.scope}))) as client):
            body = self.body | {"accept_metered_usage": True, "model_budget": {
                "max_calls": 6, "max_tokens": 24000, "disable_aggregate_call_cap": True,
                "disable_aggregate_token_cap": True,
            }}
            result = client.post(self.path, json=body, headers=_headers())
            self.assertEqual(result.status_code, 202, result.text)
            submitted = record.call_args.args[-1]
            self.assertTrue(submitted.accept_metered_usage)
            self.assertTrue(submitted.model_budget.disable_aggregate_call_cap)
            self.assertTrue(submitted.model_budget.disable_aggregate_token_cap)
            record.reset_mock()
            refused = client.post(self.path, json=body | {"accept_metered_usage": False}, headers=_headers())
            self.assertEqual(refused.json()["code"], "PYTHON_LOCAL_AGGREGATE_CAP_CONSENT_REQUIRED")
            record.assert_not_called()
        self.catalog.research_runs.approve.assert_not_called()

    def test_ordinary_local_investigation_requires_exact_commissioned_scope(self):
        from research.kernel import fingerprint
        runtime = SimpleNamespace(local_development=True, config=Mock())
        config = {"route": "authoritative local QA route"}
        runtime.config.model_dump.return_value = config
        pin = fingerprint({"type": "python-plan-metered-consent-v1", "runtime_sha256": fingerprint(config)})
        self.catalog.research.read.return_value = SimpleNamespace(
            objective_review_pending=False, python_evaluation_draft=False, restricted_contract=None,
            experimental_execution_scope=SimpleNamespace(mode="investigation_only"))
        self.catalog.research_runs.objective_worker_ready.return_value = True
        self.catalog.research_runs.approve.side_effect = Problem(409, "EXACT_PIN_PASSED", "Conflict", "Seam")
        self.catalog.python_plan_reviews.automatic_consent_ready = Mock(return_value=True)
        body = self.body | {"model_execution": "local_development", "accept_local_metered_usage": True,
                            "model_budget": {"max_calls": 6, "disable_aggregate_call_cap": True}}
        for configured in (frozenset(), frozenset({self.scope})):
            with (patch("research.intelligence.model_runtime.automatic_python_model_pin", return_value=pin),
                  TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=self.catalog,
                                        repository_fixture_enabled=True, objective_model_runtime=runtime,
                                        python_phase1_scopes=configured)) as client):
                response = client.post(self.path.replace("/python-review", "/approve"), json=body, headers=_headers())
                if configured:
                    self.assertEqual(response.json()["code"], "EXACT_PIN_PASSED")
                    self.assertEqual(self.catalog.research_runs.approve.call_args.kwargs["_local_investigation_pin"], pin)
                    self.assertTrue(self.catalog.research_runs.approve.call_args.args[3].accept_local_metered_usage)
                else:
                    self.assertEqual(response.json()["code"], "LOCAL_INVESTIGATION_CONSENT_UNAVAILABLE")
                    self.catalog.research_runs.approve.assert_not_called()

    def test_explicit_frozen_version_wins_without_catalog_or_namesake_fallback(self):
        version = uuid4()
        base = f"Reuse the existing frozen development dataset version {version}."
        plan = SimpleNamespace(id=self.plan, objective=base, constraints=[], objective_understanding=None,
                               plan_sha256=self.digest, python_evaluation_draft=True,
                               development_dataset=None, superseded_by_id=None)
        self.catalog.research.read.return_value = plan
        self.catalog.content = Mock()
        self.catalog.content.numeric_import_ready.return_value = True
        ready = {"id": version, "dataset_id": uuid4(), "name": "Pinned dataset", "status": "ready"}
        self.catalog.content.exact_development_import.return_value = ready
        availability = self.path.replace("/python-review", "/public-development-source")
        submit = self.path.split("/research/")[0] + "/datasets/development-inputs"
        form = {"plan_id": str(self.plan), "name": "Pinned dataset", "review_plan_sha256": self.digest}
        headers = {**_headers(), "Idempotency-Key": str(uuid4())}
        with (patch.dict("os.environ", {"RECURSION_ENABLE_NUMERIC_IMPORT": "1"}),
              patch("research.orchestration.dataset_setup.check_setup"),
              patch("research.orchestration.dataset_setup.bind_ready_setup") as bind,
              patch("research.orchestration.dataset_setup.continue_setup")):
            self.assertIs(self.client.get(availability, headers=headers).json(), True)
            posted = self.client.post(submit, data=form, headers=headers)
            self.assertEqual(posted.status_code, 202, posted.text)
            self.assertEqual(posted.json()["id"], str(version))
            self.assertEqual(bind.call_args.args[-1], ready)
            self.assertEqual(self.catalog.content.exact_development_import.call_args.args[-1], version)
            bind.reset_mock()
            self.catalog.content.exact_development_import.return_value = None
            self.assertIs(self.client.get(availability, headers=headers).json(), False)
            denied = self.client.post(submit, data=form, headers=headers)
            self.assertEqual(denied.json()["code"], "DATASET_VERSION_UNAVAILABLE")
            plan.objective = base + f" Use the existing frozen dataset version {uuid4()}."
            denied = self.client.post(submit, data=form, headers=headers)
            self.assertEqual(denied.json()["code"], "DATASET_VERSION_AMBIGUOUS")
            bind.assert_not_called()
        self.catalog.content.named_development_import.assert_not_called()
        self.catalog.content.discover_development_inputs.assert_not_called()

    def test_required_project_resource_is_reused_before_network_for_arbitrary_domain(self):
        endpoint = self.path.replace("/python-review", "/public-development-source")
        self.catalog.content = Mock()
        data = dict(id=uuid4(), dataset_id=uuid4(), name="Workshop readings", status="ready")
        self.catalog.content.named_development_import.return_value = data
        review = SimpleNamespace(interpretation=SimpleNamespace(needs=[
            SimpleNamespace(resource=data["name"], required=True, purpose="Use the prepared readings"),
            SimpleNamespace(resource="Optional reference", required=False, purpose="Optional context"),
        ]))
        plan = SimpleNamespace(id=self.plan, objective="Estimate machine wear", python_evaluation_draft=True,
                               development_dataset=None, superseded_by_id=None, objective_understanding=review)
        self.catalog.research.read.return_value = plan
        with patch.dict("os.environ", {"RECURSION_ENABLE_NUMERIC_IMPORT": "1"}):
            self.assertIs(self.client.get(endpoint, headers=_headers()).json(), True)
            result = self.client.post(endpoint.split("/research/")[0] + "/datasets/development-inputs",
                                      data={"plan_id": str(self.plan), "name": "Ignored"},
                                      headers={**_headers(), "Idempotency-Key": str(uuid4())})
            self.assertEqual(result.json(), {k: str(v) for k, v in data.items()})
            args = self.catalog.content.named_development_import.call_args.args
            self.assertEqual((args[0], args[2]), (self.scope, (data["name"],)))
            plan.objective = 'Use project dataset "First" and use project dataset "Second"'
            self.assertIs(self.client.get(endpoint, headers=_headers()).json(), False)
        self.catalog.content.discover_development_inputs.assert_not_called()

    def test_review_reports_all_checks_and_can_prepare_without_transferring_authorization(self):
        from research.persistence.python_evaluation_packages import PythonEvaluationPackageDiscovery
        from research.persistence.python_plan_review import PythonPlanReviewView

        plan = SimpleNamespace(id=self.plan, plan_sha256=self.digest, objective='Use project dataset "Samples"',
                               python_evaluation_draft=True, development_dataset=None, superseded_by_id=None,
                               objective_review_pending=False, objective_understanding=None)
        self.catalog.research.read.return_value = plan
        self.catalog.python_plan_reviews = Mock()
        self.catalog.python_plan_reviews.read.return_value = PythonPlanReviewView(
            status="pending", reason=None, requested_at=self.now, decided_at=None, automatic_start="authorized")
        self.catalog.python_evaluation_packages.discover.return_value = PythonEvaluationPackageDiscovery(
            status="missing_assets", automatic_setup_blocker="select_development_dataset",
            requirements={"score_design": "needs_review"},
            runtime_catalog="missing", baseline_catalog="missing")
        imported = SimpleNamespace(id=uuid4(), dataset_id=uuid4(), name="Samples", status="ready")
        version = SimpleNamespace(id=imported.id, dataset_id=imported.dataset_id, corpus_version_id=None,
                                  verification_status="development_only")
        revised = SimpleNamespace(id=uuid4(), revision=2, supersedes_plan_id=self.plan, plan_sha256="b" * 64,
                                  superseded_by_id=None, development_dataset=SimpleNamespace(
                                      dataset_id=imported.dataset_id, version_id=version.id))

        def save_attachment(*args, **kwargs):
            self.assertTrue(kwargs.get('dataset_setup'))
            plan.superseded_by_id = revised.id
            return revised

        self.catalog.research.read.side_effect = lambda scope, actor, plan_id: plan if plan_id == plan.id else revised
        self.catalog.research.revise.side_effect = save_attachment
        self.catalog.python_plan_reviews.request.side_effect = [OSError("review request interrupted"), None]
        self.catalog.content = Mock()
        self.catalog.content.named_development_import.return_value = imported
        self.catalog.content.datasets.return_value = [version]
        self.catalog.content.dataset_imports.return_value = [imported]
        path = self.path.split("/research/")[0] + "/datasets/development-inputs"
        form = {"plan_id": str(self.plan), "name": "Dataset", "review_plan_sha256": self.digest}
        headers = {**_headers(), "Idempotency-Key": str(uuid4())}
        with patch.dict("os.environ", {"RECURSION_ENABLE_NUMERIC_IMPORT": "1"}):
            view = self.client.get(self.path, headers=_headers()).json()
            checks = {item["key"]: item["state"] for item in view["setup_checks"]}
            self.assertEqual(checks, {
                "dataset": "blocked", "feature": "waiting", "metric": "blocked",
                "runtime": "blocked", "baseline": "blocked", "dataset_source": "ready",
            })
            self.assertEqual(view["automatic_setup_blocker"], "select_development_dataset")
            self.catalog.research.revise.assert_not_called()
            stale = self.client.post(path, data=form | {"review_plan_sha256": "f"*64}, headers=headers)
            self.assertEqual(stale.status_code, 409)
            self.catalog.research.revise.assert_not_called()
            forged = self.client.post(path, data=form, headers=headers | {
                "Idempotency-Key": f"setup-v1:{self.plan}",
            })
            self.assertEqual(forged.status_code, 400, forged.text)
            self.setup_cursor.fetchone.return_value = (imported.id,)
            result = self.client.post(path, data=form, headers=headers)
            self.assertEqual(result.status_code, 202, result.text)
            resumed = self.client.post(path, data=form, headers=headers)
            self.assertEqual(resumed.status_code, 202, resumed.text)
            self.assertEqual(resumed.json(), result.json())
        self.assertEqual(self.catalog.research.revise.call_args.args[3].dataset_version_id, version.id)
        request = self.catalog.python_plan_reviews.request.call_args.args
        self.assertEqual((request[2], request[3].revision, request[3].plan_sha256), (revised.id, 2, "b"*64))
        self.assertIsNone(request[3].model_budget)
        self.assertFalse(request[3].accept_metered_usage)
        self.assertEqual(self.catalog.research.revise.call_count, 2)
        self.assertEqual(self.catalog.python_plan_reviews.request.call_count, 2)
        self.catalog.content.discover_development_inputs.assert_not_called()
        self.catalog.research_runs.approve.assert_not_called()

    def test_movies_require_explicit_workspace_commissioning_and_synthetic_is_separate(self):
        endpoint = self.path.replace("/python-review", "/public-development-source")
        self.catalog.content = Mock()
        self.catalog.content.numeric_import_ready.return_value = True
        plan = SimpleNamespace(objective="Create a movie recommendation algorithm", python_evaluation_draft=True,
                               development_dataset=None, superseded_by_id=None)
        self.catalog.research.read.return_value = plan
        with patch.dict("os.environ", {"RECURSION_ENABLE_NUMERIC_IMPORT": "1",
                                       "RECURSION_DATASET_PUBLIC_HOSTS": "files.grouplens.org",
                                       "RECURSION_MOVIELENS_RESEARCH_WORKSPACE": str(uuid4())}):
            self.assertIs(self.client.get(endpoint, headers=_headers()).json(), False)
            with patch.dict("os.environ", {"RECURSION_MOVIELENS_RESEARCH_WORKSPACE": str(self.scope.workspace_id)}):
                self.assertIs(self.client.get(endpoint, headers=_headers()).json(), True)
            plan.objective += " using synthetic data"
            self.assertIs(self.client.get(endpoint, headers=_headers()).json(), True)
        self.catalog.content.discover_development_inputs.assert_not_called()

    def test_source_availability_checks_exact_plan_without_fetching_or_queueing(self):
        endpoint = self.path.replace("/python-review", "/public-development-source")
        self.catalog.content = Mock()
        self.catalog.content.numeric_import_ready.return_value = True
        with patch.dict("os.environ", {"RECURSION_ENABLE_NUMERIC_IMPORT": "1", "RECURSION_DATASET_PUBLIC_HOSTS": "gml.noaa.gov"}):
            for objective, review, attached, superseded, expected in (
                ("Forecast monthly NOAA Mauna Loa carbon dioxide", True, None, None, True),
                ("Forecast monthly NOAA Mauna Loa carbon dioxide", True, uuid4(), None, False),
                ("Forecast monthly NOAA Mauna Loa carbon dioxide", True, None, uuid4(), False),
                ("Compare stable sorting algorithms using generated edge cases", False, None, None, False),
                ("Investigate web accessibility standards", False, None, None, False),
                ("Train a classifier using local incident records", True, None, None, False),
            ):
                with self.subTest(objective=objective, attached=attached, superseded=superseded):
                    self.catalog.research.read.return_value = SimpleNamespace(
                        objective=objective, python_evaluation_draft=review,
                        development_dataset=attached, superseded_by_id=superseded)
                    result = self.client.get(endpoint, headers=_headers())
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertIs(result.json(), expected)
            self.catalog.research.read.return_value = SimpleNamespace(
                objective="Forecast monthly NOAA Mauna Loa carbon dioxide", python_evaluation_draft=True,
                development_dataset=None, superseded_by_id=None)
            self.catalog.content.numeric_import_ready.return_value = False
            self.assertIs(self.client.get(endpoint, headers=_headers()).json(), False)
            self.catalog.content.numeric_import_ready.return_value = True
            with patch.dict("os.environ", {"RECURSION_DATASET_PUBLIC_HOSTS": ""}):
                self.assertIs(self.client.get(endpoint, headers=_headers()).json(), False)
            foreign = endpoint.replace(str(self.scope.project_id), str(uuid4()))
            self.assertEqual(self.client.get(foreign, headers=_headers()).status_code, 404)
        self.catalog.content.discover_development_inputs.assert_not_called()
        self.catalog.research_runs.approve.assert_not_called()

    def test_no_metered_consent_or_wrong_scope_can_attempt_automatic_start(self):
        denied = self.client.post(self.path, headers=_headers(), json={**self.body, "accept_metered_usage": True})
        self.assertEqual(denied.status_code, 422)
        self.assertEqual(denied.json()["code"], "PYTHON_AUTO_BUDGET_INVALID")
        unavailable = self.client.post(self.path, headers=_headers(), json={
            **self.body, "model_budget": {"max_calls": 4, "max_tokens": 1800, "max_iterations": 1},
        })
        self.assertEqual(unavailable.status_code, 409)
        self.assertEqual(unavailable.json()["code"], "PYTHON_AUTO_MODEL_UNAVAILABLE")
        foreign = self.path.replace(str(self.scope.project_id), str(uuid4()))
        self.assertEqual(self.client.get(foreign, headers=_headers()).status_code, 404)
        self.cursor.execute.assert_not_called()
        self.catalog.python_evaluation_packages.discover.assert_not_called()

