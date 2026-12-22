"""Objective preview exercises the actual API and planner gateway, with a stub provider transport."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient

from research.api import Hs256Verifier, create_app
from research.api.contracts import ProjectView
from research.api.durable_reports import PostgresReportCatalog
from research.kernel import Problem, Scope
from research.intelligence.model_runtime import build_local_objective_runtime
from .test_model_runtime import build
from .test_repository_research import AUDIENCE, ISSUER, SECRET, _headers


class ObjectivePreviewAPI(TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.catalog = Mock(spec=PostgresReportCatalog)
        self.catalog.research = Mock()
        self.catalog.research_runs = Mock()
        self.catalog.project.side_effect = lambda scope, who: (
            ProjectView(id=self.scope.project_id, workspace_id=self.scope.workspace_id, name="Preview QA", durable=True)
            if scope == self.scope else None)
        self.catalog.research.objective_preview_actor.return_value = uuid4()
        self.path = (f"/api/v1/workspaces/{self.scope.workspace_id}/projects/{self.scope.project_id}"
                     "/research/objective-interpretation")
        self.headers = {**_headers(), "Idempotency-Key": "preview-only"}
        self.body = {"objective": "Build an argument that primes are infinite; do not write code.",
                     "constraints": ["Use an elementary proof."], "requested_method": "auto",
                     "draft_code": False, "require_experiment": False}
        self.transport_input = []
        self.answer = {"intent": "Explain why there are infinitely many primes.", "problem": "Prove infinitude.",
                       "expected_outcomes": ["Establish that primes do not run out."],
                       "deliverables": ["An elementary proof."], "explicit_constraint_quotes": ["do not write code"],
                       "inferred_constraints": ["The explanation should be understandable without computation."],
                       "assumptions": ["Classical arithmetic is acceptable."],
                       "success_criteria": ["The contradiction covers any finite prime list."], "unspecified_information": [], "clarifying_questions": []}

    def complete(self, **kwargs):
        self.transport_input.append(json.loads(kwargs["messages"][-1]["content"]))
        return SimpleNamespace(id="preview-stub", model=kwargs["model"],
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(self.answer)))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=90), _hidden_params={"response_cost": 0.0})

    def client_for(self, runtime):
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=self.catalog,
                                       objective_model_runtime=runtime))
        self.addCleanup(client.close)
        return client

    def test_preview_separates_truncation_from_invalid_output_without_exposing_raw_content(self):
        self.body.update(objective="So I have to create a movie recomendation algorithm which should be more powerful than netflix, you can try something like two tower algorithm", constraints=[], python_evaluation_draft=True,
                         require_experiment=True)
        for finish, content, expected in (("length", "private", "OUTPUT_TRUNCATED"),
                                          ("stop", "private", "INVALID_JSON"),
                                          ("stop", '{"private":true}', "INVALID_STRUCTURE")):
            def respond(**kwargs):
                answer = self.complete(**kwargs)
                answer.choices[0].finish_reason = finish
                answer.choices[0].message.content = content
                return answer
            client = self.client_for(build(respond))
            with self.assertLogs(level="WARNING") as logs:
                result = client.post(self.path, json=self.body, headers=self.headers)
            self.assertEqual(result.json()["code"], "OBJECTIVE_PREVIEW_" + expected)
            self.assertIn(result.json()["request_id"], " ".join(logs.output))
            self.assertNotIn("private", result.text + " ".join(logs.output))
        self.assertEqual(len(self.transport_input), 3)
        self.catalog.research_runs.approve.assert_not_called()

    def test_planner_can_name_missing_comparison_in_question_without_duplicate_list_entry(self):
        from research.kernel.research_contracts import ObjectiveInterpretationView
        self.body.update(objective="So I have to create a movie recomendation algorithm which should be more powerful than netflix, you can try something like two tower algorithm", constraints=[], python_evaluation_draft=True,
                         require_experiment=True)
        question = dict(question="Which baseline should we measure against?",
                        missing_information="Available recommendation baseline",
                        why_required="A direct comparison requires a measurable baseline.")
        self.answer.update(explicit_constraint_quotes=[], clarifying_questions=[question])
        response = self.client_for(build(self.complete)).post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["unspecified_information"], [question["missing_information"]])
        self.assertEqual(len(self.transport_input), 1)
        with self.assertRaises(ValueError):
            ObjectiveInterpretationView.model_validate(self.answer | {"declared_constraints": []})

    def test_six_missing_need_fields_recover_in_one_call_without_weakening_signed_views(self):
        from research.kernel.research_contracts import ObjectiveInterpretationView
        self.answer["needs"] = [{"resource": f"Study {i}", "purpose": "Verify results"} for i in range(5)]
        self.answer["needs"].append({"resource": "Comparison data", "required": False})
        client = self.client_for(build(self.complete))
        result = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        rows = result.json()["needs"]
        self.assertEqual([row["required"] for row in rows], [True] * 5 + [False])
        self.assertIn("omitted", rows[-1]["purpose"])
        self.assertEqual(len(self.transport_input), 1)
        with self.assertRaises(ValueError):
            ObjectiveInterpretationView.model_validate(self.answer | {"declared_constraints": []})

    def test_missing_resource_is_reported_without_fabricating_a_source(self):
        self.answer["needs"] = [{"purpose": "Private content", "required": True}]
        result = self.client_for(build(self.complete)).post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 502)
        self.assertIn("resource", result.json()["detail"])
        self.assertNotIn("Private content", result.text)

    def test_preview_returns_typed_result_without_persisting_or_approving_a_plan(self):
        client = self.client_for(build(self.complete))
        result = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertRegex(result.json()["receipt"], r"^[a-f0-9]{64}$")
        self.assertEqual({k: v for k, v in result.json().items() if k != "receipt"},
                         self.answer | {"declared_constraints": self.body["constraints"]})
        self.assertEqual(self.transport_input[0]["input"], self.body)
        self.assertNotIn("specialists", self.transport_input[0])
        self.assertIn("task-specific development dataset", self.transport_input[0]["task"])
        self.assertIn("independent evaluation data", self.transport_input[0]["task"])
        self.assertEqual(client.post(self.path, json=self.body, headers=self.headers).json(), result.json())
        self.assertEqual(len(self.transport_input), 1)
        self.catalog.research.create.assert_not_called()
        self.catalog.research_runs.approve.assert_not_called()

    def test_plan_save_binds_review_to_exact_objective_constraints_and_no_execution(self):
        from research.kernel.research_contracts import ResearchPlan

        self.body.update(objective=("Create an efficient way for persistent AI agents to use memory and share information "
                                    "with each other. Research an architecture that enables agents to communicate "
                                    "efficiently, retain important memory, minimize costs and avoid unnecessary complexity."),
                         constraints=["Keep it simple and low-cost."])
        self.answer.update(intent="Compare designs for persistent shared agent memory.",
                           needs=[{"resource": "Design documentation", "purpose": "Check durability claims.", "required": True}],
                           explicit_constraint_quotes=[], deliverables=["An architecture comparison."])
        client = self.client_for(build(self.complete))
        view = client.post(self.path, json=self.body, headers=self.headers).json()
        receipt = view.pop("receipt")
        base = {"objective": self.body["objective"], "constraints": self.body["constraints"],
                "objective_understanding": {"interpretation": view}, "interpretation_receipt": receipt}
        endpoint = self.path.replace("objective-interpretation", "intakes")
        for modified in (
            base | {"objective": "A different objective"},
            base | {"constraints": []},
            base | {"domain": "architecture_comparison"},
            base | {"experiment_required": True},
            base | {"python_evaluation_draft": True},
            base | {"restricted_contract_id": "synthetic-queue-priority-v1"},
            base | {"interpretation_receipt": "0" * 64},
            base | {"objective_understanding": {"interpretation": view | {"intent": "Changed by client"}}},
            base | {"objective_understanding": {"interpretation": view | {"needs": []}}},
        ):
            response = client.post(endpoint, json=modified, headers=self.headers)
            self.assertEqual(response.status_code, 409, response.text)
        self.catalog.research.create.assert_not_called()
        self.catalog.research.create.side_effect = lambda scope, who, body, key: ResearchPlan(
            id=uuid4(), objective=body.objective, domain="exploratory_research", state="plan_ready",
            next_action="Review", plan_sha256="a" * 64, objective_understanding=body.objective_understanding)
        response = client.post(endpoint, json=base, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["objective_understanding"]["interpretation"], view)
        body = self.catalog.research.create.call_args.args[2]
        self.assertEqual(body.objective, self.body["objective"])
        self.assertFalse(body.python_evaluation_draft or body.experiment_required or body.generate_workspace)
        self.assertIsNone(body.dataset_version_id)
        self.assertEqual(len(self.transport_input), 1)
        self.catalog.research_runs.approve.assert_not_called()

    def test_exact_grouping_is_authored_and_signed_without_exposing_model_authority(self):
        self.body["constraints"] = ['Group split by exact predictor headers: ["Wing chord", "Angle"]']
        self.answer["explicit_constraint_quotes"] = []
        client = self.client_for(build(self.complete))
        response = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        view = response.json()
        receipt = view.pop("receipt")
        self.assertEqual(view["dataset_group_features"], ["Angle", "Wing chord"])
        endpoint = self.path.replace("objective-interpretation", "intakes")
        tampered = view | {"dataset_group_features": ["Frequency"]}
        result = client.post(endpoint, json={"objective": self.body["objective"], "constraints": self.body["constraints"],
            "objective_understanding": {"interpretation": tampered}, "interpretation_receipt": receipt}, headers=self.headers)
        self.assertEqual(result.status_code, 409, result.text)
        self.catalog.research.create.assert_not_called()

    def test_pending_plan_accepts_a_matching_review_in_a_new_revision(self):
        from research.kernel.research_contracts import ResearchIntake, ResearchPlan

        client = self.client_for(build(self.complete))
        plan = ResearchPlan(id=uuid4(), objective=self.body["objective"], constraints=self.body["constraints"],
                            domain="auto", requested_domain="auto", state="needs_input", next_action="Interpret",
                            objective_review_pending=True, plan_sha256="a" * 64)
        self.catalog.research.read.return_value = plan
        path = self.path.replace("objective-interpretation", f"intakes/{plan.id}")
        blocked = client.post(path + "/approve", json={"plan_sha256": plan.plan_sha256, "revision": 1},
                              headers=self.headers)
        self.assertEqual(blocked.json()["code"], "OBJECTIVE_INTERPRETATION_PENDING")
        self.catalog.research_runs.approve.assert_not_called()

        response = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        view = response.json()
        receipt = view.pop("receipt")

        def revise(scope, who, plan_id, revision, key, *, objective_understanding, verify_objective_review):
            verify_objective_review(ResearchIntake(objective=revision.objective, constraints=plan.constraints,
                                                    objective_understanding=objective_understanding))
            return ResearchPlan(id=uuid4(), objective=revision.objective, constraints=plan.constraints,
                                objective_understanding=objective_understanding, domain="exploratory_research",
                                state="plan_ready", next_action="Review", plan_sha256="b" * 64, revision=2,
                                supersedes_plan_id=plan_id)

        self.catalog.research.revise.side_effect = revise
        body = {"objective": plan.objective, "plan_sha256": plan.plan_sha256,
                "objective_understanding": {"interpretation": view}, "interpretation_receipt": receipt}
        stale = client.patch(path, json=body | {"objective": "Write a different proof."}, headers=self.headers)
        self.assertEqual(stale.json()["code"], "OBJECTIVE_PREVIEW_CHANGED")
        saved = client.patch(path, json=body, headers=self.headers)
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["objective_understanding"]["interpretation"], view)
        self.assertEqual(saved.json()["objective"], plan.objective)
        self.assertNotIn("objective_review_pending", saved.json())

    def test_self_contained_objective_allows_empty_needs_without_authorization(self):
        self.answer["needs"] = []
        client = self.client_for(build(self.complete))
        result = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["needs"], [])
        self.assertEqual(len(self.transport_input), 1)
        self.catalog.research_runs.approve.assert_not_called()

    def test_needs_are_distinct_bounded_descriptions_without_grants(self):
        from research.kernel.research_contracts import ObjectiveInterpretation

        item = {"resource": "Reference data", "purpose": "Assess coverage.", "required": True}
        for needs in ([item, item | {"resource": " reference  DATA."}],
                      [item | {"resource": str(index)} for index in range(7)],
                      [item | {"purpose": " "}], [item | {"network_authorized": True}]):
            with self.subTest(needs=needs), self.assertRaises(ValueError):
                ObjectiveInterpretation.model_validate(self.answer | {"needs": needs})

    def test_experiment_choices_and_answer_are_required_to_match_the_saved_receipt(self):
        from research.kernel.research_contracts import ResearchPlan

        question = {"question": "Which two sorting algorithms?", "missing_information": "Algorithms",
                    "why_required": "The result must compare the implementations you intend to use."}
        self.body.update(objective="Benchmark two sorting algorithms on generated inputs.", constraints=[],
                         draft_code=True, require_experiment=True)
        self.answer.update(intent="Compare sorting performance empirically.", explicit_constraint_quotes=[],
                           unspecified_information=["Algorithms"], clarifying_questions=[question])
        client = self.client_for(build(self.complete))
        first = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["clarifying_questions"], [question])

        long_answer = "Use heapsort and mergesort.\n" + "x" * 11971 + "🌱"
        self.assertEqual(len(long_answer), 12000)
        answers = [{"question": question["question"], "answer": long_answer}]
        oversized = client.post(self.path, json=self.body | {"clarification_answers": [
            {"question": question["question"], "answer": long_answer + "!"}
        ]}, headers=self.headers | {"Idempotency-Key": "too-long"})
        self.assertEqual(oversized.status_code, 422)
        self.answer.update(clarifying_questions=[], unspecified_information=[],
                           deliverables=["Measured comparison of heapsort and mergesort."])
        response = client.post(self.path, json=self.body | {"clarification_answers": answers},
                               headers=self.headers | {"Idempotency-Key": "with-choice"})
        self.assertEqual(response.status_code, 200, response.text)
        review = response.json()
        receipt = review.pop("receipt")
        base = {"objective": self.body["objective"], "generate_workspace": True, "experiment_required": True,
                "objective_understanding": {"interpretation": review, "clarification_answers": answers},
                "interpretation_receipt": receipt}
        endpoint = self.path.replace("objective-interpretation", "intakes")
        for modified in (base | {"python_evaluation_draft": True},
                         base | {"objective_understanding": {"interpretation": review, "clarification_answers": []}}):
            response = client.post(endpoint, json=modified, headers=self.headers)
            self.assertEqual(response.status_code, 409, response.text)
        self.catalog.research.create.assert_not_called()
        self.catalog.research.create.side_effect = lambda scope, who, body, key: ResearchPlan(
            id=uuid4(), objective=body.objective, domain="exploratory_research", state="plan_ready",
            next_action="Review", plan_sha256="a" * 64, experiment_required=body.experiment_required,
            generate_workspace=body.generate_workspace, objective_understanding=body.objective_understanding)
        saved = client.post(endpoint, json=base, headers=self.headers)
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["objective_understanding"]["clarification_answers"], answers)
        self.assertTrue(saved.json()["experiment_required"])
        self.catalog.research_runs.approve.assert_not_called()

    def test_metered_preview_project_lock_timeout_precedes_dispatch(self):
        class LockTimeout(RuntimeError):
            sqlstate = "55P03"

        completion = Mock()
        consume = Mock()
        runtime = build_local_objective_runtime({"RECURSION_PLANNER_MODEL": "test/model",
            "RECURSION_RESEARCH_MODEL": "test/model", "RECURSION_REASONING_MODEL": "test/model",
            "TEST_API_KEY": "stub"}, completion_fn=completion)
        client = self.client_for(runtime)
        client.app.state.consume_local_objective_preview = consume
        self.catalog.research.objective_preview_actor.side_effect = LockTimeout("internal SQL detail")
        result = client.post(self.path, json=self.body | {"accept_metered_usage": True}, headers=self.headers)
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(result.json()["code"], "OBJECTIVE_PREVIEW_PROJECT_BUSY")
        self.assertIn("No model call was made", result.json()["detail"])
        self.assertNotIn("internal SQL detail", result.text)
        self.catalog.research.objective_preview_actor.assert_called_once()
        consume.assert_not_called()
        completion.assert_not_called()

    def test_scoped_authorization_lock_diagnostic_identifies_sql_step_without_sensitive_data(self):
        from unittest.mock import MagicMock

        class LockTimeout(RuntimeError):
            sqlstate = "55P03"

        for phase, clause in (("workspace_lifecycle", "pg_advisory_xact_lock_shared"),
                              ("membership", "FOR SHARE OF m")):
            with self.subTest(phase=phase):
                conn = MagicMock()
                cursor = conn.__enter__.return_value.cursor.return_value.__enter__.return_value
                cursor.fetchone.return_value = (uuid4(), "owner")
                def execute(sql, params=None):
                    if clause in sql:
                        error = LockTimeout("private SQL detail")
                        error.add_note("untrusted private note")
                        raise error
                cursor.execute.side_effect = execute
                cat = PostgresReportCatalog(lambda: conn)
                self.catalog.research.objective_preview_actor.side_effect = cat.research.objective_preview_actor
                complete, consume = Mock(), Mock()
                runtime = build_local_objective_runtime({"RECURSION_PLANNER_MODEL": "test/model",
                    "RECURSION_RESEARCH_MODEL": "test/model", "RECURSION_REASONING_MODEL": "test/model",
                    "TEST_API_KEY": "stub"}, completion_fn=complete)
                client = self.client_for(runtime)
                client.app.state.consume_local_objective_preview = consume
                with self.assertLogs("uvicorn.error", level="WARNING") as logs:
                    response = client.post(self.path, json=self.body | {"accept_metered_usage": True},
                                           headers=self.headers)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertIn(f"stage=initial phase={phase}", logs.output[0])
                self.assertNotIn("private", response.text + logs.output[0])
                consume.assert_not_called()
                complete.assert_not_called()

    def test_admission_lock_timeout_never_consumes_or_dispatches(self):
        completion, consume = Mock(), Mock()
        runtime = build_local_objective_runtime({"RECURSION_PLANNER_MODEL": "test/model",
            "RECURSION_RESEARCH_MODEL": "test/model", "RECURSION_REASONING_MODEL": "test/model",
            "TEST_API_KEY": "stub"}, completion_fn=completion)
        client = self.client_for(runtime)
        client.app.state.consume_local_objective_preview = consume
        actor = self.catalog.research.objective_preview_actor
        actor.side_effect = [uuid4(), Problem(503, "PROJECT_TEMPORARILY_BUSY", "Busy", "private detail")]
        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            result = client.post(self.path, json=self.body | {"accept_metered_usage": True}, headers=self.headers)
        self.assertIn("stage=admission phase=project_row", logs.output[0])
        self.assertIn(result.json()["request_id"], logs.output[0])
        self.assertNotIn("private detail", logs.output[0])
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(result.json()["code"], "OBJECTIVE_PREVIEW_PROJECT_BUSY")
        self.assertNotIn("private detail", result.text)
        self.assertEqual([c.kwargs for c in actor.call_args_list], [
            {"require_owner": True, "lock_project": False}, {"require_owner": True, "lock_project": True}])
        consume.assert_not_called()
        completion.assert_not_called()

    def test_metered_unconfigured_or_unscoped_is_blocked_before_dispatch(self):
        fake = Mock()
        local = build_local_objective_runtime({"RECURSION_PLANNER_MODEL": "test/model",
            "RECURSION_RESEARCH_MODEL": "test/model", "RECURSION_REASONING_MODEL": "test/model",
            "TEST_API_KEY": "stub"}, completion_fn=fake)
        for runtime, code in ((None, "OBJECTIVE_PREVIEW_REQUIRES_VERIFIED_FREE"),
                              (local, "OBJECTIVE_PREVIEW_GRANT_UNAVAILABLE"),
                              (build(fake, plan_charge="metered", spend_mode="performance"),
                               "OBJECTIVE_PREVIEW_REQUIRES_VERIFIED_FREE")):
            with self.subTest(code=code):
                client = self.client_for(runtime)
                self.assertEqual(client.post(self.path, json=self.body, headers=self.headers).json()["code"],
                                 code)
        self.assertFalse(fake.called)
        client = self.client_for(build(self.complete))
        foreign = self.path.replace(str(self.scope.project_id), str(uuid4()))
        self.assertEqual(client.post(foreign, json=self.body, headers=self.headers).status_code, 404)
        self.catalog.research.objective_preview_actor.side_effect = Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Project not found.")
        self.assertEqual(client.post(self.path, json=self.body, headers=self.headers).status_code, 404)
        self.assertEqual(self.transport_input, [])

    def test_normal_preview_accepts_one_owner_confirmed_request_without_a_grant_file(self):
        from functools import partial
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from research.development.objective_preview_grant import consume_ui_preview

        def new_client(directory):
            runtime = build_local_objective_runtime({"RECURSION_PLANNER_MODEL": "test/model",
                "RECURSION_RESEARCH_MODEL": "test/model", "RECURSION_REASONING_MODEL": "test/model",
                "TEST_API_KEY": "stub"}, completion_fn=self.complete)
            client = self.client_for(runtime)
            client.app.state.consume_local_objective_preview = partial(consume_ui_preview, directory)
            return client

        capabilities = self.path.replace("objective-interpretation", "capabilities")
        self.body.update(draft_code=True, require_experiment=True, requested_method="greenfield_engineering")
        approved = self.body | {"accept_metered_usage": True}
        with TemporaryDirectory() as folder:
            directory = Path(folder) / ".local" / "qa"
            directory.mkdir(parents=True)
            client = new_client(directory)
            cap = client.get(capabilities, headers=self.headers).json()
            self.assertFalse(self.catalog.research.objective_preview_actor.call_args.kwargs["lock_project"])
            self.assertTrue(cap["objective_preview_available"])
            self.assertTrue(cap["objective_preview_accepts_token_cap"])
            self.assertGreater(cap["objective_preview_max_output_tokens"], 2400)
            denied = client.post(self.path, json=self.body, headers=self.headers)
            self.assertEqual(denied.json()["code"], "OBJECTIVE_PREVIEW_CONSENT_REQUIRED")
            with self.subTest(role="developer"):
                self.catalog.research.objective_preview_actor.side_effect = Problem(
                    403, "OBJECTIVE_PREVIEW_OWNER_REQUIRED", "Forbidden", "Owner consent is required.")
                dev_cap = client.get(capabilities, headers=self.headers).json()
                self.assertFalse(dev_cap["objective_preview_available"])
                self.assertIsNone(dev_cap["objective_preview_max_output_tokens"])
                self.assertEqual(client.post(self.path, json=approved, headers=self.headers).status_code, 403)
                self.catalog.research.objective_preview_actor.side_effect = None
            replay = self.path + "/replay"
            missing = client.post(replay, json=approved, headers=self.headers)
            self.assertEqual(missing.json()["code"], "OBJECTIVE_PREVIEW_UNCERTAIN")
            self.assertEqual(list(directory.iterdir()), [])
            self.assertEqual(self.transport_input, [])
            result = client.post(self.path, json=approved, headers=self.headers)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertRegex(result.json()["receipt"], r"^[a-f0-9]{64}$")
            self.assertEqual(client.post(self.path, json=approved, headers=self.headers).json(), result.json())
            self.assertEqual(client.post(replay, json=approved, headers=self.headers).json(), result.json())
            foreign = replay.replace(str(self.scope.project_id), str(uuid4()))
            self.assertEqual(client.post(foreign, json=approved, headers=self.headers).status_code, 404)
            original_actor = self.catalog.research.objective_preview_actor.return_value
            self.catalog.research.objective_preview_actor.return_value = uuid4()
            self.assertEqual(client.post(replay, json=approved, headers=self.headers)
                             .json()["code"], "OBJECTIVE_PREVIEW_UNCERTAIN")
            self.catalog.research.objective_preview_actor.return_value = original_actor

            self.assertEqual(client.post(replay, json=approved | {"draft_code": False},
                                         headers=self.headers).json()["code"], "OBJECTIVE_PREVIEW_UNCERTAIN")
            self.assertEqual(new_client(directory).post(replay, json=approved, headers=self.headers)
                             .json()["code"], "OBJECTIVE_PREVIEW_UNCERTAIN")
            changed = client.post(self.path, json=approved | {"draft_code": False}, headers=self.headers)
            self.assertEqual(changed.json()["code"], "OBJECTIVE_PREVIEW_ALREADY_DISPATCHED")
            restarted = new_client(directory).post(self.path, json=approved, headers=self.headers)
            self.assertEqual(restarted.json()["code"], "OBJECTIVE_PREVIEW_ALREADY_DISPATCHED")
            self.assertTrue(client.get(capabilities, headers=self.headers).json()["objective_preview_available"])
            self.assertEqual(len(list(directory.glob("objective-preview-consumed-ui-*.json"))), 1)
        self.assertEqual(len(self.transport_input), 1)
        self.assertEqual(self.transport_input[0]["input"],
                         {key: self.body[key] for key in ("objective", "constraints", "requested_method",
                                                         "draft_code", "require_experiment")})
        self.assertEqual(self.transport_input[0]["project_context"], {})
        self.catalog.research.verify_free_objective_preview.assert_not_called()
        self.catalog.research.create.assert_not_called()
        self.catalog.research_runs.approve.assert_not_called()

    def test_route_needs_durable_approval_before_transport(self):
        from research.intelligence.gateway_errors import PricingError

        runtime = build(self.complete)
        self.catalog.research.verify_free_objective_preview.side_effect = PricingError("No approved rate")
        result = self.client_for(runtime).post(self.path, json=self.body, headers=self.headers)
        self.assertEqual((result.status_code, result.json()["code"]), (409, "OBJECTIVE_PREVIEW_RATE_NOT_APPROVED"))
        self.catalog.research.verify_free_objective_preview.assert_called_once_with(
            self.scope, self.catalog.project.call_args.args[1],
            next(route for route in runtime.config.routes if route.route_id == runtime.plan_route_id))
        self.assertEqual(self.transport_input, [])

    def test_explicit_quote_formatting_is_restored_from_source(self):
        self.body["objective"] = "Explain prime numbers for high-school students; don't write code."
        self.answer["explicit_constraint_quotes"] = [
            "\u201cfor high\u2011school   students.\u201d",
            "\u00abDon\u2019t write code\u3002\u00bb",
        ]
        result = self.client_for(build(self.complete)).post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["explicit_constraint_quotes"], ["for high-school students", "don't write code"])

    def test_constraint_selection_uses_only_offered_source_text(self):
        self.body.update(objective="Compare two operations. Never change the input.", constraints=[])
        self.answer["explicit_constraint_quotes"] = ["span-1"]
        result = self.client_for(build(self.complete)).post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["explicit_constraint_quotes"], ["Never change the input."])

    def test_revision_constraint_already_grounded_and_known_wrapped_span_resolves_exactly(self):
        declared = (f"Use only this project’s existing approved data version {uuid4()}, "
                    "keeping the cohort unchanged.")
        self.body.update(objective=f"Measure a candidate. {declared} Do not use reserved rows.",
                         constraints=[declared])
        self.answer["explicit_constraint_quotes"] = ["[span-1]"]
        client = self.client_for(build(self.complete))
        response = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["declared_constraints"], [declared])
        self.assertEqual(response.json()["explicit_constraint_quotes"], ["Do not use reserved rows."])
        sent = self.transport_input[0]
        self.assertEqual(sent["input"]["constraints"], [declared])
        self.assertNotIn(declared, sent["user_spans"].values())
        for index, quote in enumerate(("[span-99]", "[span-1] altered", "Exclude reserved data")):
            with self.subTest(quote=quote):
                self.answer["explicit_constraint_quotes"] = [quote]
                response = client.post(self.path, json=self.body,
                                       headers=self.headers | {"Idempotency-Key": f"preview-{index}"})
                self.assertEqual(response.json()["code"], "OBJECTIVE_PREVIEW_INVALID")
        self.catalog.research_runs.approve.assert_not_called()

    def test_keeps_more_than_six_exact_user_restrictions_without_truncation(self):
        from research.kernel.research_contracts import OBJECTIVE_QUOTE_LIMIT

        clauses = [f"Do not use input group {index}." for index in range(OBJECTIVE_QUOTE_LIMIT)]
        self.body.update(objective="Compare two operations. " + " ".join(clauses), constraints=[])
        self.answer["explicit_constraint_quotes"] = clauses
        client = self.client_for(build(self.complete))
        result = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["explicit_constraint_quotes"], clauses)
        self.assertLessEqual(len(self.transport_input[0]["user_spans"]), OBJECTIVE_QUOTE_LIMIT)
        self.answer["explicit_constraint_quotes"] = clauses + ["Do not use unrelated inputs."]
        with self.assertLogs(level="WARNING"):
            overflow = client.post(self.path, json=self.body,
                                   headers=self.headers | {"Idempotency-Key": "too-many-quotes"})
        self.assertEqual(overflow.json()["code"], "OBJECTIVE_PREVIEW_INVALID_STRUCTURE")
        self.catalog.research_runs.approve.assert_not_called()

    def test_model_cannot_present_an_inference_as_an_explicit_constraint(self):
        self.answer["explicit_constraint_quotes"] = ["Use a million labeled samples."]
        result = self.client_for(build(self.complete)).post(self.path, json=self.body, headers=self.headers)
        self.assertEqual((result.status_code, result.json()["code"]), (502, "OBJECTIVE_PREVIEW_INVALID"))
        self.assertNotIn("million", result.text)
        self.assertIn("could not be matched", result.json()["detail"])

    def test_ambiguous_objective_uses_the_same_contract_without_changing_choices(self):
        self.body.update(objective="Improve it.", requested_method="exploratory_research")
        self.answer.update(intent="Improve an unspecified subject.", problem="The subject and target are unknown.",
            expected_outcomes=["Identify the subject and intended improvement."],
            deliverables=["Clarified objective."], explicit_constraint_quotes=[], inferred_constraints=[], assumptions=[],
            success_criteria=["The target and improvement criterion are identified."],
            unspecified_information=["Target and improvement criterion."],
            clarifying_questions=[{"question": "What should Recursion improve, and what result would count as an improvement?",
                "missing_information": "Target and improvement criterion.",
                "why_required": "The target and testable result are both unknown."}])
        result = self.client_for(build(self.complete)).post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertRegex(result.json()["receipt"], r"^[a-f0-9]{64}$")
        self.assertEqual({k: v for k, v in result.json().items() if k != "receipt"},
                         self.answer | {"declared_constraints": self.body["constraints"]})
        self.assertEqual(self.transport_input[0]["input"], self.body)


    def test_local_acceptance_claim_runs_six_once_and_keeps_truncation_separate(self):
        from datetime import datetime, timedelta, timezone
        from functools import partial
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from research.development.objective_preview_grant import claim_preview_batch
        from research.kernel import fingerprint

        calls = []
        def completion(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(id=f"local-test-{len(calls)}", model=kwargs["model"],
                choices=[SimpleNamespace(finish_reason="length" if len(calls) == 2 else "stop",
                    message=SimpleNamespace(content=json.dumps(self.answer | {"explicit_constraint_quotes": []})))],
                usage=SimpleNamespace(prompt_tokens=60, completion_tokens=15), _hidden_params={"response_cost": 0.001})
        runtime = build_local_objective_runtime({"RECURSION_PLANNER_MODEL": "test/model",
            "RECURSION_RESEARCH_MODEL": "test/model", "RECURSION_REASONING_MODEL": "test/model",
            "TEST_API_KEY": "stub"}, completion_fn=completion)
        client = self.client_for(runtime)
        endpoint = self.path + "/local-test"
        self.assertEqual(client.post(endpoint, headers=self.headers).status_code, 404)
        self.assertEqual(calls, [])
        with TemporaryDirectory() as folder:
            path = Path(folder) / ".local" / "qa" / "grant.json"
            path.parent.mkdir(parents=True)
            now = datetime.now(timezone.utc)
            objectives = [f"Contract check {i}" for i in range(6)]
            path.write_text(json.dumps({"id": str(uuid4()), "workspace_id": str(self.scope.workspace_id),
                "project_id": str(self.scope.project_id), "owner_id": str(self.catalog.research.objective_preview_actor.return_value),
                "runtime_sha256": fingerprint(runtime.config.model_dump(mode="json")),
                "approved_at": now.isoformat(), "expires_at": (now + timedelta(minutes=15)).isoformat(),
                "objectives": objectives}), encoding="utf-8")
            client.app.state.claim_local_objective_preview = partial(claim_preview_batch, path)
            response = client.post(endpoint, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            cases = response.json()["cases"]
            self.assertEqual([item["objective"] for item in cases], objectives)
            self.assertEqual([item["status"] for item in cases], ["completed", "truncated"] + ["completed"] * 4)
            self.assertTrue(all(call["max_tokens"] == 2400 and call["num_retries"] == 0 for call in calls))
            self.assertTrue(all(item["dispatch_admitted"] for item in cases))
            self.assertTrue(all(item["usage"][0]["token_source"] == "provider" for item in cases))
            self.assertEqual(client.post(endpoint, headers=self.headers).status_code, 409)
            self.assertEqual(len(calls), 6)
            self.catalog.research.create.assert_not_called()
            self.catalog.research_runs.approve.assert_not_called()

    def test_context_and_answers_reach_the_planner_without_opening_files(self):
        snapshot = uuid4()
        self.body.update(snapshot_id=str(snapshot), objective="Review architecture without writing code.",
                         constraints=["Do not modify a file."], supplied_references=["Maintainer onboarding note"],
                         clarification_answers=[{"question": "Which repository?", "answer": "Use the attached repository."}])
        metadata = {"kind": "repository_snapshot", "file_count": 12, "contents_included": False}
        self.catalog.research.preview_attachment_metadata.return_value = metadata
        self.answer["explicit_constraint_quotes"] = ["without writing code."]
        result = self.client_for(build(self.complete)).post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["declared_constraints"], ["Do not modify a file."])
        self.assertEqual(self.transport_input[0]["project_context"], {"project_name": "Preview QA", "attachment": metadata})
        self.assertEqual(self.transport_input[0]["input"]["clarification_answers"], self.body["clarification_answers"])
        self.assertNotIn("snapshot_id", self.transport_input[0]["input"])
        self.catalog.research.create.assert_not_called()
        self.catalog.research_runs.approve.assert_not_called()

    def test_comparative_policy_preview_resolves_city_without_changing_constraints_or_authority(self):
        objective = ("Compare two congestion-pricing policies for my city. "
                     "Use peer-reviewed evidence only; do not collect new data, estimate a local causal effect, "
                     "or recommend a policy.")
        evidence_constraint = "Use peer-reviewed evidence only"
        prohibition = "do not collect new data, estimate a local causal effect, or recommend a policy."
        self.body.update(objective=objective, constraints=["Report limitations of transferring findings."],
                         requested_method="auto", draft_code=False, require_experiment=False)
        question = {"question": "Which city should the comparison be framed around?",
                    "missing_information": "City identity",
                    "why_required": "Local applicability depends on the city's transport context."}
        self.answer.update(intent="Compare two congestion-pricing policy designs.",
                           problem="Assess evidence and its transferability, not local causal effects.",
                           expected_outcomes=["Explain comparable findings and limitations."],
                           deliverables=["A comparative literature synthesis."],
                           explicit_constraint_quotes=[evidence_constraint, prohibition],
                           inferred_constraints=[], assumptions=["Select two distinct designs from the literature."],
                           success_criteria=["Compare designs without suggesting adoption."],
                           unspecified_information=["City identity"], clarifying_questions=[question])
        client = self.client_for(build(self.complete))
        first = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["clarifying_questions"], [question])
        self.assertEqual(first.json()["unspecified_information"], ["City identity"])

        response = [{"question": question["question"], "answer": "Chicago."}]
        self.answer.update(problem="Assess the applicability of published findings to Chicago.",
                           unspecified_information=[], clarifying_questions=[])
        second = client.post(self.path, json=self.body | {"clarification_answers": response},
                             headers=self.headers | {"Idempotency-Key": "policy-city-answered"})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["clarifying_questions"], [])
        self.assertEqual(second.json()["unspecified_information"], [])
        self.assertNotEqual(first.json()["receipt"], second.json()["receipt"])
        for result in (first, second):
            view = result.json()
            self.assertEqual(view["explicit_constraint_quotes"], [evidence_constraint, prohibition])
            self.assertEqual(view["declared_constraints"], self.body["constraints"])
            self.assertEqual(view["deliverables"], ["A comparative literature synthesis."])
            self.assertEqual(view["inferred_constraints"], [])
        self.assertEqual(len(self.transport_input), 2)
        self.assertEqual(self.transport_input[1]["input"]["clarification_answers"], response)
        for call in self.transport_input:
            self.assertEqual(call["input"]["objective"], objective)
            self.assertEqual(call["input"]["requested_method"], "auto")
            self.assertFalse(call["input"]["draft_code"] or call["input"]["require_experiment"])
        self.assertEqual([call[0] for call in self.catalog.research.method_calls],
                         ["objective_preview_actor", "verify_free_objective_preview"] * 2)
        self.assertEqual(self.catalog.research_runs.mock_calls, [])

    def test_repository_answer_grounds_a_new_constraint_but_does_not_grant_access(self):
        restriction = "Use the attached checkout only; do not run its code."
        misleading_question = "Should the preview fetch private repository files?"
        attachment = {"kind": "repository_snapshot", "file_count": 12, "contents_included": False}
        self.catalog.research.preview_attachment_metadata.return_value = attachment
        self.body.update(objective="Identify the architectural weaknesses in the software repository.",
                         constraints=[], snapshot_id=str(uuid4()),
                         clarification_answers=[{"question": misleading_question, "answer": restriction}])
        self.answer.update(intent="Assess the software architecture.",
                           problem="Identify architectural weaknesses from the attached repository.",
                           deliverables=["An evidence-backed architecture review."],
                           explicit_constraint_quotes=["span-0"],
                           needs=[{"resource": "Attached repository files",
                                   "purpose": "Ground each identified weakness in its source.", "required": True}])
        client = self.client_for(build(self.complete))
        result = client.post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        view = result.json()
        self.assertEqual(view["explicit_constraint_quotes"], [restriction])
        self.assertEqual(view["declared_constraints"], [])
        self.assertTrue(view["needs"][0]["required"])
        self.assertEqual(self.transport_input[0]["project_context"]["attachment"], attachment)
        self.assertEqual(self.transport_input[0]["user_spans"], {"span-0": restriction})
        self.assertNotIn(self.body["snapshot_id"], json.dumps(self.transport_input[0]))

        self.answer["explicit_constraint_quotes"] = [misleading_question]
        rejected = client.post(self.path, json=self.body,
                               headers=self.headers | {"Idempotency-Key": "repository-unattributed-question"})
        self.assertEqual(rejected.json()["code"], "OBJECTIVE_PREVIEW_INVALID")
        self.assertEqual([call[0] for call in self.catalog.research.method_calls],
                         ["objective_preview_actor", "verify_free_objective_preview", "preview_attachment_metadata"] * 2)
        self.assertEqual(self.catalog.research_runs.mock_calls, [])

    def test_selected_frozen_dataset_binding_is_available_without_internal_ids(self):
        version = str(uuid4())
        self.body["dataset_version_id"] = version
        metadata = {"contents_included": False, "development_dataset": "Frozen data",
                    "frozen_development_binding": True}
        self.catalog.research.preview_study_attachments.return_value = metadata
        result = self.client_for(build(self.complete)).post(self.path, json=self.body, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        payload = self.transport_input[0]
        self.assertEqual(payload["project_context"]["selected_inputs"], metadata)
        self.assertNotIn(version, json.dumps(payload))
        self.assertIn("do not ask the user for case IDs", payload["task"])
        self.assertIn("not evaluator approval", payload["task"])
        self.catalog.research_runs.approve.assert_not_called()

    def test_preview_receipt_binds_selected_reference_and_keeps_its_id_out_of_model_input(self):
        ref = str(uuid4())
        client = self.client_for(build(self.complete))
        metadata = {"selected_reference_present": True}
        self.catalog.research.preview_study_attachments.return_value = metadata
        result = client.post(self.path, json=self.body | {"reference_baseline_artifact_id": ref}, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        payload = self.transport_input[0]
        self.assertEqual(payload["project_context"]["selected_inputs"], metadata)
        self.assertNotIn(ref, json.dumps(payload))
        self.assertIn("independent approval is still required", payload["task"])
        response = result.json()
        receipt = response.pop("receipt")
        base = {"objective": self.body["objective"], "constraints": self.body["constraints"],
                "objective_understanding": {"interpretation": response}, "interpretation_receipt": receipt}
        endpoint = self.path.replace("objective-interpretation", "intakes")
        for changed in (base, base | {"reference_baseline_artifact_id": str(uuid4())}):
            denied = client.post(endpoint, json=changed, headers=self.headers)
            self.assertEqual(denied.status_code, 409, denied.text)
            self.assertEqual(denied.json()["code"], "OBJECTIVE_PREVIEW_CHANGED")
        self.catalog.research.create.assert_not_called()
        self.catalog.research_runs.approve.assert_not_called()

    def test_full_goal_as_constraint_and_repeat_questions_fail_validation(self):
        self.body.update(objective="Improve my model.", constraints=[])
        self.answer["explicit_constraint_quotes"] = ["Improve my model."]
        client = self.client_for(build(self.complete))
        self.assertEqual(client.post(self.path, json=self.body, headers=self.headers).json()["code"],
                         "OBJECTIVE_PREVIEW_INVALID")
        self.body["clarification_answers"] = [{"question": "Which model?", "answer": "The linear baseline."}]
        self.answer.update(explicit_constraint_quotes=[], unspecified_information=["Model identity"],
                           clarifying_questions=[{"question": "Which model?", "missing_information": "Model identity",
                                                   "why_required": "The target is unknown."}])
        result = client.post(self.path, json=self.body, headers=self.headers | {"Idempotency-Key": "round-two"})
        self.assertEqual(result.json()["code"], "OBJECTIVE_PREVIEW_INVALID")

    def test_gateway_errors_map_to_specific_preview_codes_without_leaking_details(self):
        from datetime import datetime, timedelta, timezone
        from research.intelligence.gateway_errors import (
            OperationMismatchError, OperationUncertainError, PolicyDeniedError, ProviderDispatchError,
            ProviderRateLimit, QuotaExhausted, RejectedModelResponse, RouteIneligibleError, UnknownQuotaLimit,
        )
        from research.intelligence.litellm_adapter import LiteLLMConfigurationError, LiteLLMRequestError

        def provider_error(exc):
            err = ProviderDispatchError("secret provider detail")
            err.__cause__ = exc
            return err

        cases = [
            (ProviderRateLimit("secret 429"), 429, "OBJECTIVE_PREVIEW_RATE_LIMITED"),
            (QuotaExhausted("secret quota", scope_key="openai", dimension="requests",
                            next_eligible_at=datetime.now(timezone.utc) + timedelta(minutes=1)),
             429, "OBJECTIVE_PREVIEW_RATE_LIMITED"),
            (OperationMismatchError("secret mismatch"), 409, "OBJECTIVE_PREVIEW_REQUEST_CHANGED"),
            (PolicyDeniedError("secret policy"), 403, "OBJECTIVE_PREVIEW_DENIED"),
            (RouteIneligibleError("secret route"), 503, "OBJECTIVE_PREVIEW_ROUTE_UNAVAILABLE"),
            (provider_error(LiteLLMConfigurationError("secret key sk-123")), 503, "OBJECTIVE_PREVIEW_ROUTE_UNAVAILABLE"),
            (RejectedModelResponse("output_truncated"), 502, "OBJECTIVE_PREVIEW_OUTPUT_TRUNCATED"),
            (provider_error(LiteLLMRequestError("secret truncated", reason="output_truncated")),
             502, "OBJECTIVE_PREVIEW_OUTPUT_TRUNCATED"),
            (provider_error(LiteLLMRequestError("secret json", reason="invalid_json")), 502, "OBJECTIVE_PREVIEW_INVALID_JSON"),
            (provider_error(LiteLLMRequestError("secret schema", reason="invalid_structure")), 502, "OBJECTIVE_PREVIEW_INVALID_STRUCTURE"),
            (provider_error(LiteLLMRequestError("secret empty", reason="empty_output")), 502, "OBJECTIVE_PREVIEW_EMPTY_OUTPUT"),
            (provider_error(LiteLLMRequestError("secret filter", reason="output_filtered")), 502, "OBJECTIVE_PREVIEW_OUTPUT_FILTERED"),
            (provider_error(LiteLLMRequestError("secret bad request")), 502, "OBJECTIVE_PREVIEW_REQUEST_REJECTED"),
            (OperationUncertainError("secret uncertain"), 503, "OBJECTIVE_PREVIEW_UNCERTAIN"),
            (provider_error(RuntimeError("secret timeout")), 503, "OBJECTIVE_PREVIEW_UNCERTAIN"),
            (UnknownQuotaLimit("secret window"), 503, "OBJECTIVE_PREVIEW_UNAVAILABLE"),
        ]
        runtime = build(self.complete)
        client = self.client_for(runtime)
        for index, (gateway_error, expected_status, expected_code) in enumerate(cases):
            with self.subTest(code=expected_code, error=type(gateway_error).__name__):
                runtime.gateway.invoke = Mock(side_effect=gateway_error)
                with self.assertLogs(level="WARNING") as logs:
                    response = client.post(self.path, json=self.body,
                                           headers=self.headers | {"Idempotency-Key": f"err-{index}"})
                self.assertEqual((response.status_code, response.json()["code"]), (expected_status, expected_code))
                self.assertEqual(response.json()["title"], "Preview unavailable")
                self.assertNotIn("secret", response.text)
                self.assertTrue(any(expected_code.removeprefix("OBJECTIVE_PREVIEW_") in line for line in logs.output))

    def test_interpretation_output_allowance_is_configurable_and_bounded(self):
        from functools import partial
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from research.development.objective_preview_grant import consume_ui_preview

        calls = []
        def completion(**kwargs):
            calls.append(kwargs)
            return self.complete(**kwargs)

        base_env = {"RECURSION_PLANNER_MODEL": "test/model", "RECURSION_RESEARCH_MODEL": "test/model",
                    "RECURSION_REASONING_MODEL": "test/model", "TEST_API_KEY": "stub"}
        for bad in ("0", "abc", "-5"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                build_local_objective_runtime(base_env | {"RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS": bad},
                                              completion_fn=completion)

        default_runtime = build_local_objective_runtime(base_env, completion_fn=completion)
        default_client = self.client_for(default_runtime)
        capabilities = self.path.replace("objective-interpretation", "capabilities")
        with TemporaryDirectory() as folder:
            directory = Path(folder) / ".local" / "qa"
            directory.mkdir(parents=True)
            default_client.app.state.consume_local_objective_preview = partial(consume_ui_preview, directory)
            cap = default_client.get(capabilities, headers=self.headers).json()
            limit = cap["objective_preview_max_output_tokens"]
            self.assertGreater(limit, 2400)
            result = default_client.post(self.path, json=self.body | {"accept_metered_usage": True}, headers=self.headers)
            self.assertEqual(result.status_code, 200, result.text)
            for requested in (limit, limit + 1, 2000):
                result = default_client.post(self.path, json=self.body | {
                    "accept_metered_usage": True, "approved_max_output_tokens": requested,
                }, headers=self.headers | {"Idempotency-Key": str(uuid4())})
                self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([call["max_tokens"] for call in calls], [2400, limit, limit, 2000])
        self.assertTrue(all(call["num_retries"] == 0 for call in calls))
        calls.clear()

        runtime = build_local_objective_runtime(base_env | {"RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS": "3072"},
                                                completion_fn=completion)
        client = self.client_for(runtime)
        with TemporaryDirectory() as folder:
            directory = Path(folder) / ".local" / "qa"
            directory.mkdir(parents=True)
            client.app.state.consume_local_objective_preview = partial(consume_ui_preview, directory)
            cap = client.get(capabilities, headers=self.headers).json()
            self.assertEqual(cap["objective_preview_max_output_tokens"], 3072)
            result = client.post(self.path, json=self.body | {"accept_metered_usage": True}, headers=self.headers)
            self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(len(calls), 1)
        self.assertEqual((calls[0]["max_tokens"], calls[0]["num_retries"]), (3072, 0))
