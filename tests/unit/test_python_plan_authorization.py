"""Owner consent does not enqueue; the worker reuses normal approval after the DB gate."""
from contextlib import nullcontext
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.kernel import Problem, Scope
from research.kernel.research_contracts import ObjectiveModelBudget
from research.persistence.python_plan_review import PythonPlanReviewRequest, PythonPlanReviews, validate_automatic_budget
from research.api.durable_reports import PostgresResearchRuns


class PythonPlanAuthorizationTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan, self.actor = uuid4(), uuid4()
        self.digest, self.runtime = "a"*64, "b"*64
        self.budget = ObjectiveModelBudget(max_calls=4, max_tokens=1600, max_iterations=1)
        self.cursor = Mock()
        self.reviews = PythonPlanReviews(Mock(return_value=nullcontext((self.cursor, self.actor))))

    def test_bounds_never_expand_past_approved_development_policy(self):
        validate_automatic_budget(self.budget)
        for changes in (
            {"max_calls": 3}, {"max_calls": 7}, {"max_calls": None}, {"max_tokens": 24001},
            {"max_iterations": 2}, {"max_spend_micros": 1},
        ):
            with self.subTest(changes=changes), self.assertRaises(Problem):
                validate_automatic_budget(self.budget.model_copy(update=changes))

    def test_owner_authorizes_without_worker_or_evaluator_or_enqueue(self):
        self.cursor.fetchone.side_effect = [
            (True,), (self.digest, 1, "true", "owner"), None, (True,), None, None,
            (True,), ("pending", None, datetime.now(timezone.utc), None), (True,), (True,),
            (self.runtime, self.budget.model_dump(mode="json"), self.actor, "authorized"),
        ]
        result = self.reviews.request(self.scope, Mock(), self.plan, PythonPlanReviewRequest(
            plan_sha256=self.digest, revision=1, model_budget=self.budget,
        ), model_runtime_sha256=self.runtime)
        self.assertEqual((result.status, result.automatic_start), ("pending", "authorized"))
        inserts = [call.args[0] for call in self.cursor.execute.call_args_list if "INSERT INTO" in call.args[0]]
        self.assertEqual(len(inserts), 2)
        self.assertIn("ar.python_plan_review_requests", inserts[0])
        self.assertIn("ar.python_plan_authorizations", inserts[1])
        self.assertNotIn("ar.jobs", "\n".join(inserts))

    def test_worker_delegates_only_after_fresh_role_readiness_query_returns_exact_authorization(self):
        self.cursor.connection.transaction.return_value = nullcontext()
        control = PostgresResearchRuns(None, None)
        for gate in (None, (self.plan, self.digest, 2, self.actor, self.budget.model_dump(mode="json"))):
            self.cursor.fetchone.side_effect = [(True,), ("active",), gate]
            with patch.dict("os.environ", {"RECURSION_ENABLE_PHASE1_PYTHON": "1"}), patch.object(control, "approve") as approve:
                result = control.resume_authorized_python(self.cursor, self.scope, model_runtime_sha256=self.runtime)
                if gate is None:
                    self.assertFalse(result)
                    approve.assert_not_called()
                else:
                    self.assertTrue(result)
                    scope, who, plan, body = approve.call_args.args
                    self.assertEqual((scope, who, plan), (self.scope, None, self.plan))
                    self.assertEqual((body.plan_sha256, body.revision, body.model_budget), (self.digest, 2, self.budget))
                    self.assertTrue(body.automatic_restricted_execution)
                    self.assertFalse(body.fetch_public_references)
                    self.assertEqual(approve.call_args.kwargs["_automatic_context"], (self.cursor, self.actor))



    def test_metered_resume_keeps_authorization_and_execution_pins_separate(self):
        consent = "c" * 64
        self.cursor.connection.transaction.return_value = nullcontext()
        self.cursor.fetchone.side_effect = [(True,), ("active",),
            (self.plan, self.digest, 2, self.actor, self.budget.model_dump(mode="json"))]
        control = PostgresResearchRuns(None, None)
        with patch.dict("os.environ", {"RECURSION_ENABLE_PHASE1_PYTHON": "1"}), patch.object(control, "approve") as approve:
            self.assertTrue(control.resume_authorized_python(
                self.cursor, self.scope, model_runtime_sha256=self.runtime, authorization_sha256=consent))
        self.assertEqual(self.cursor.execute.call_args.args[1][-1], consent)
        self.assertEqual(approve.call_args.kwargs["model_runtime_sha256"], self.runtime)
        self.assertEqual(approve.call_args.kwargs["_automatic_authorization_sha256"], consent)


class TestAutomaticModelEligibility(TestCase):
    def test_luna_metered_mode_cannot_mint_zero_cost_automatic_authorization(self):
        from types import SimpleNamespace as NS
        from research.intelligence.model_runtime import automatic_python_model_pin
        config = NS(routes=[NS(charge_class="metered")])
        self.assertIsNone(automatic_python_model_pin(NS(local_development=True, config=config)))
        self.assertIsNone(automatic_python_model_pin(NS(local_development=False, config=config)))


    def test_metered_consent_never_reuses_a_free_pin_or_survives_a_changed_route(self):
        from types import SimpleNamespace as NS
        from research.intelligence.model_runtime import automatic_python_model_pin
        from research.kernel import fingerprint

        config = Mock()
        config.routes = [NS(charge_class="metered")]
        config.model_dump.return_value = {"routes": [{"model": "openai/luna"}]}
        runtime = NS(local_development=True, config=config)
        raw = fingerprint(config.model_dump.return_value)
        consent = automatic_python_model_pin(runtime, accept_metered_usage=True)
        self.assertRegex(consent, r"^[0-9a-f]{64}$")
        self.assertNotEqual(consent, raw)
        config.model_dump.return_value = {"routes": [{"model": "openai/other"}]}
        self.assertNotEqual(consent, automatic_python_model_pin(runtime, accept_metered_usage=True))
        config.routes = [NS(charge_class="verified_zero")]
        self.assertIsNone(automatic_python_model_pin(runtime, accept_metered_usage=True))
        self.assertEqual(automatic_python_model_pin(runtime), fingerprint(config.model_dump.return_value))

    def test_api_requires_separate_metered_consent_and_bounds_before_saving(self):
        from fastapi.testclient import TestClient
        from research.api import create_app
        from research.api.contracts import ProjectView
        from research.persistence.python_plan_review import PythonPlanReviewView

        w, p, plan = uuid4(), uuid4(), uuid4()
        verifier = Mock()
        verifier.verify.return_value.subject = "local-owner"
        catalog = Mock()
        catalog.project.return_value = ProjectView(id=p, workspace_id=w, name="Fixture", durable=True)
        catalog.python_plan_reviews.request.return_value = PythonPlanReviewView(
            status="approved", reason=None, requested_at=datetime.now(timezone.utc), decided_at=None)
        runtime = Mock(local_development=True)
        runtime.config.routes = [Mock(charge_class="metered")]
        runtime.config.model_dump.return_value = {"routes": [{"model": "openai/luna"}]}
        app = create_app(verifier, report_catalog=catalog, objective_model_runtime=runtime,
                         repository_fixture_enabled=True)
        client = TestClient(app, headers={"Authorization": "Bearer fixture"})
        url = f"/api/v1/workspaces/{w}/projects/{p}/research/intakes/{plan}/python-review"
        request = {"plan_sha256": "a" * 64, "revision": 1}
        budget = ObjectiveModelBudget(max_calls=4, max_tokens=1600, max_iterations=1).model_dump(mode="json")
        self.assertEqual(client.post(url, json=request | {"model_budget": budget}).status_code, 409)
        self.assertEqual(client.post(url, json=request | {"accept_metered_usage": True}).status_code, 422)
        self.assertEqual(client.post(url, json=request | {
            "model_budget": budget, "accept_metered_usage": "true"}).status_code, 422)
        catalog.python_plan_reviews.request.assert_not_called()
        self.assertEqual(client.post(url, json=request).status_code, 202)
        self.assertIsNone(catalog.python_plan_reviews.request.call_args.kwargs["model_runtime_sha256"])
        self.assertEqual(client.post(url, json=request | {
            "model_budget": budget, "accept_metered_usage": True}).status_code, 202)
        self.assertRegex(catalog.python_plan_reviews.request.call_args.kwargs["model_runtime_sha256"], r"^[0-9a-f]{64}$")
