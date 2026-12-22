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
            (True,), (self.digest, 1, "true", "owner", {"python_evaluation_draft": True, "revision": 1}), None, (True,), None, None,
            (True,), ("pending", None, datetime.now(timezone.utc), None), (True,), (True,),
            (self.runtime, self.budget.model_dump(mode="json"), self.actor, "authorized", None),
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

    def test_public_consent_cannot_mutate_existing_grant(self):
        policy = "d" * 64
        for stored in (policy, "e" * 64, None):
            self.cursor.fetchone.side_effect = [
                (True,), (self.digest, 1, "true", "owner", {"python_evaluation_draft": True, "revision": 1}), None, (True,), None, None,
                (True,), ("pending", None, datetime.now(timezone.utc), None), (True,),
                (True,), (True,), (self.runtime, self.budget.model_dump(mode="json"), self.actor, "authorized", stored),
            ]
            req = PythonPlanReviewRequest(plan_sha256=self.digest, revision=1, model_budget=self.budget,
                                          fetch_public_references=True)
            if stored == policy:
                result = self.reviews.request(self.scope, Mock(), self.plan, req, model_runtime_sha256=self.runtime,
                                              public_hosts_sha256=policy)
                self.assertEqual(result.automatic_start, "authorized")
            else:
                with self.assertRaises(Problem) as denied:
                    self.reviews.request(self.scope, Mock(), self.plan, req, model_runtime_sha256=self.runtime,
                                         public_hosts_sha256=policy)
                self.assertEqual(denied.exception.code, "PYTHON_AUTO_AUTHORIZATION_CHANGED")

    def test_public_consent_readiness_requires_owner_review_and_column(self):
        for answers, expected in (
            ([(False,)], False),
            ([(True,), (False,)], False),
            ([(True,), (True,), (False,)], False),
            ([(True,), (True,), (True,), (False,)], False),
            ([(True,), (True,), (True,), (True,)], True),
        ):
            self.cursor.fetchone.side_effect = answers
            self.assertIs(self.reviews.public_consent_ready(self.scope, Mock()), expected)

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



    def test_web_requires_exact_current_public_policy_on_durable_resume(self):
        from research.knowledge.web_search import public_reference_policy
        policy = public_reference_policy([" docs.example.org ", "DOCS.EXAMPLE.ORG"], " Brave ")
        self.assertEqual(policy, public_reference_policy(["docs.example.org"], "brave"))
        changed = public_reference_policy(["docs.example.org", "other.example.org"], "brave")
        control = PostgresResearchRuns(None, None)
        self.cursor.connection.transaction.return_value = nullcontext()
        budget = self.budget.model_dump(mode="json")
        for stored, expected in ((policy, True), (changed, False), (None, False)):
            self.cursor.fetchone.side_effect = [(True,), ("active",), (self.plan, self.digest, 2, self.actor, budget),
                                                (True,), (self.runtime, budget, self.actor, "authorized", stored)]
            with patch.dict("os.environ", {"RECURSION_ENABLE_PHASE1_PYTHON": "1"}), patch.object(control, "approve") as approve:
                self.assertTrue(control.resume_authorized_python(self.cursor, self.scope, model_runtime_sha256=self.runtime,
                                                                 public_policy=policy))
                self.assertEqual(approve.call_args.args[3].fetch_public_references, expected)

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


    def test_local_aggregate_opt_out_needs_new_exact_metered_pin_and_preserves_bounded_call_count(self):
        from research.kernel import fingerprint
        legacy = self.budget.model_dump(mode="json")
        self.assertNotIn("disable_aggregate_token_cap", legacy)
        uncapped = self.budget.model_copy(update={"disable_aggregate_token_cap": True})
        with self.assertRaises(Problem):
            validate_automatic_budget(uncapped)
        with self.assertRaises(ValueError):
            ObjectiveModelBudget.model_validate(legacy | {"disable_aggregate_token_cap": 1})
        validate_automatic_budget(uncapped, metered_consent=True)
        with self.assertRaises(Problem):
            validate_automatic_budget(uncapped.model_copy(update={"max_calls": None}), metered_consent=True)
        self.cursor.connection.transaction.return_value = nullcontext()
        control = PostgresResearchRuns(None, None)
        result = (self.plan, self.digest, 1, self.actor, uncapped.model_dump(mode="json"))
        self.cursor.fetchone.side_effect = [(True,), ("active",), result]
        with patch.dict("os.environ", {"RECURSION_ENABLE_PHASE1_PYTHON": "1"}), patch.object(control, "approve") as approve:
            with self.assertRaises(Problem):
                control.resume_authorized_python(self.cursor, self.scope, model_runtime_sha256=self.runtime)
            approve.assert_not_called()

            self.cursor.fetchone.side_effect = [(True,), ("active",), result]
            metered_pin = fingerprint({"type": "python-plan-metered-consent-v1", "runtime_sha256": self.runtime})
            self.assertTrue(control.resume_authorized_python(self.cursor, self.scope, model_runtime_sha256=self.runtime,
                                                             authorization_sha256=metered_pin))
            self.assertTrue(approve.call_args.args[3].model_budget.disable_aggregate_token_cap)

    def test_aggregate_opt_out_cannot_overwrite_existing_grant(self):
        self.cursor.fetchone.side_effect = [
            (True,), (self.digest, 1, "true", "owner", {"python_evaluation_draft": True, "revision": 1}), None, (True,), None, None,
            (True,), ("pending", None, datetime.now(timezone.utc), None), (True,), (True,),
            (self.runtime, self.budget.model_dump(mode="json"), self.actor, "authorized", None),
        ]
        with self.assertRaises(Problem) as denied:
            self.reviews.request(self.scope, Mock(), self.plan, PythonPlanReviewRequest(
                plan_sha256=self.digest, revision=1, accept_metered_usage=True,
                model_budget=self.budget.model_copy(update={"disable_aggregate_token_cap": True}),
            ), model_runtime_sha256=self.runtime)
        self.assertEqual(denied.exception.code, "PYTHON_AUTO_AUTHORIZATION_CHANGED")


    def test_builder_reservation_boundary_after_two_accounted_calls(self):
        from research.orchestration.objective_research import _budget_failure_details
        from research.persistence.objective_model_calls import (
            _validate_aggregate_request_budget, ObjectiveModelBudgetExceeded,
        )
        used = 7369 + 6143
        estimated = 6800  # Synthetic next-call estimate, not a historical receipt.
        cap = used + estimated
        args = dict(local=True, metered=True, registered_revision=False, count=2,
                    tokens=used, estimated_tokens=estimated)
        _validate_aggregate_request_budget(ObjectiveModelBudget(max_calls=6, max_tokens=cap), {}, **args)
        with self.assertRaises(ObjectiveModelBudgetExceeded) as denied:
            _validate_aggregate_request_budget(ObjectiveModelBudget(max_calls=6, max_tokens=cap-1), {}, **args)
        self.assertEqual(_budget_failure_details(denied.exception), {
            "budget_gate": "aggregate_tokens", "token_budget": {
                "accounted_tokens": used, "estimated_next_tokens": estimated, "authorized_max_tokens": cap-1}})

    def test_locked_admission_threshold_still_enforces_calls_and_nonlocal_caps(self):
        from research.persistence.objective_model_calls import (
            _validate_aggregate_request_budget, ObjectiveModelBudgetExceeded, PolicyDeniedError,
        )
        capped = ObjectiveModelBudget(max_calls=6)
        uncapped = capped.model_copy(update={"disable_aggregate_token_cap": True})
        payload = {"automatic_restricted_execution": True, "python_evaluation_draft": True}
        args = dict(local=True, metered=True, registered_revision=False, count=5, tokens=23000,
                    estimated_tokens=2000)
        _validate_aggregate_request_budget(uncapped, payload, **args)
        with self.assertRaises(ObjectiveModelBudgetExceeded):
            _validate_aggregate_request_budget(capped, payload, **args)
        with self.assertRaises(ObjectiveModelBudgetExceeded):
            _validate_aggregate_request_budget(uncapped, payload, **(args | {"count": 6}))
        for forbidden in ({"local": False}, {"metered": False}, {"registered_revision": True}):
            with self.assertRaises(PolicyDeniedError):
                _validate_aggregate_request_budget(uncapped, payload, **(args | forbidden))
        with self.assertRaises(PolicyDeniedError):
            _validate_aggregate_request_budget(uncapped, {}, **args)


    def test_explicit_call_opt_out_never_disables_other_lane_or_token_policy(self):
        from research.persistence.objective_model_calls import (
            _validate_aggregate_request_budget, ObjectiveModelBudgetExceeded, PolicyDeniedError,
        )
        capped = ObjectiveModelBudget(max_calls=6)
        self.assertNotIn("disable_aggregate_call_cap", capped.model_dump())
        no_calls = capped.model_copy(update={"disable_aggregate_call_cap": True})
        with self.assertRaises(Problem):
            validate_automatic_budget(no_calls)
        validate_automatic_budget(no_calls, metered_consent=True)
        payload = {"automatic_restricted_execution": True, "python_evaluation_draft": True}
        args = dict(local=True, metered=True, registered_revision=False, count=6, tokens=100,
                    estimated_tokens=2000)
        _validate_aggregate_request_budget(no_calls, payload, **args)
        with self.assertRaises(ObjectiveModelBudgetExceeded):
            _validate_aggregate_request_budget(capped, payload, **args)
        with self.assertRaises(ObjectiveModelBudgetExceeded):
            _validate_aggregate_request_budget(no_calls, payload, **(args | {"tokens": 23000}))
        both = no_calls.model_copy(update={"disable_aggregate_token_cap": True})
        _validate_aggregate_request_budget(both, payload, **(args | {"tokens": 23000}))
        for forbidden in ({"local": False}, {"metered": False}, {"registered_revision": True}):
            with self.assertRaises(PolicyDeniedError):
                _validate_aggregate_request_budget(no_calls, payload, **(args | forbidden))

    def test_ordinary_investigation_opt_out_needs_exact_runtime_payload_pin(self):
        from research.kernel import fingerprint
        from research.persistence.objective_model_calls import _validate_aggregate_request_budget, PolicyDeniedError
        both = ObjectiveModelBudget(max_calls=6, disable_aggregate_call_cap=True, disable_aggregate_token_cap=True)
        args = dict(local=True, metered=True, registered_revision=False, count=7, tokens=25000,
                    estimated_tokens=2000)
        pin = fingerprint({"type": "python-plan-metered-consent-v1", "runtime_sha256": self.runtime})
        request = {"model_runtime_sha256": self.runtime, "local_investigation_metered_pin": pin}
        _validate_aggregate_request_budget(both, request, **args)
        for invalid in ({}, request | {"model_runtime_sha256": "c"*64},
                        request | {"automatic_restricted_execution": True},
                        request | {"python_evaluation_draft": True}):
            with self.assertRaises(PolicyDeniedError):
                _validate_aggregate_request_budget(both, invalid, **args)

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
        runtime.config.spend_mode = "performance"
        runtime.config.routes = [Mock(charge_class="metered")]
        runtime.config.model_dump.return_value = {"routes": [{"model": "openai/luna"}]}
        app = create_app(verifier, report_catalog=catalog, objective_model_runtime=runtime,
                         repository_fixture_enabled=True, objective_public_references_enabled=True,
                         objective_public_hosts="docs.example.org,api.crossref.org")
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
        self.assertNotIn("public_hosts_sha256", catalog.python_plan_reviews.request.call_args.kwargs)
        with patch.dict("os.environ", {"RECURSION_WEB_SEARCH_PROVIDER": "brave"}):
            self.assertEqual(client.post(url, json=request | {
                "model_budget": budget, "accept_metered_usage": True, "fetch_public_references": True}).status_code, 202)
            from research.knowledge.web_search import public_reference_policy
            self.assertEqual(catalog.python_plan_reviews.request.call_args.kwargs["public_hosts_sha256"],
                             public_reference_policy(["api.crossref.org", "docs.example.org"]))
        catalog.research_runs.objective_worker_ready.return_value = False
        caps_url = f"/api/v1/workspaces/{w}/projects/{p}/research/capabilities"
        with patch.dict("os.environ", {"RECURSION_WEB_SEARCH_PROVIDER": "brave"}):
            for ready in (False, True):
                catalog.python_plan_reviews.public_consent_ready.return_value = ready
                caps = client.get(caps_url).json()
                self.assertFalse(caps["python_experiment_available"])
                self.assertIs(caps["python_public_reference_consent_available"], ready)
        with patch.dict("os.environ", {"RECURSION_WEB_SEARCH_PROVIDER": "unconfigured"}):
            self.assertFalse(client.get(caps_url).json()["python_public_reference_consent_available"])
