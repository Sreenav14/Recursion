from contextlib import ExitStack
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from research.development.primary_profile import regular_feature_for_write


class RegularWorkflowRoutes(TestCase):
    def test_replay_admission_matches_only_the_exact_post_route(self):
        from research.api.primary_app import support_path

        replay = "/research/objective-interpretation/replay"
        self.assertTrue(support_path("POST", replay))
        self.assertFalse(support_path("PATCH", replay))
        self.assertFalse(support_path("POST", replay + "/extra"))
        self.assertFalse(support_path("POST", replay.replace("replay", "retry")))

    def test_regular_workflow_blockers_are_specific_to_exact_methods_and_routes(self):
        item = uuid4()
        for method, route in (
            ("POST", "/sources"), ("POST", "/corpora"),
            ("POST", f"/sources/{item}/versions"),
            ("POST", f"/research/intakes/{item}/run/references"),
            ("PUT", f"/knowledge/index/{item}"),
        ):
            assert regular_feature_for_write(method, route) == "knowledge"
            assert regular_feature_for_write("GET", route) is None
            assert regular_feature_for_write(method, route + "/extra") is None
        experiment = f"/research/intakes/{item}/run/execution"
        assert regular_feature_for_write("POST", experiment) == "sandbox"
        assert regular_feature_for_write("GET", experiment) is None
        assert regular_feature_for_write("POST", experiment + "/extra") is None
        assert regular_feature_for_write("POST", f"/research/intakes/{item}/approve") is None


    def test_fresh_knowledge_uses_new_namespaces_only_when_explicitly_enabled(self):
        from research.api.store import Store
        from research.development.primary_profile import regular_knowledge_workspace
        from research.kernel import Scope
        from research.knowledge.opensearch import OpenSearchKnowledgeIndex

        assert regular_knowledge_workspace({}) is None
        workspace = regular_knowledge_workspace({"RECURSION_ENABLE_PROMOTED_REGULAR_KNOWLEDGE": "1"})
        assert workspace is not None
        project, build, other = uuid4(), uuid4(), uuid4()
        source = Store(fresh_knowledge_workspace=workspace)
        assert source.write_blob("ar-sources", workspace, project, b"source").key.startswith(f"project-knowledge-v1/{workspace}/{project}/")
        assert source.write_blob("ar-sources", other, project, b"source").key.startswith(f"{other}/{project}/")
        assert source.write_blob("ar-artifacts", workspace, project, b"artifact").key.startswith(f"{workspace}/{project}/")
        search = OpenSearchKnowledgeIndex(None, fresh_knowledge_workspace=workspace)
        assert search.index_path(Scope(workspace_id=workspace, project_id=project), build).startswith(f"/ar-project-v1-knowledge-{workspace.hex}-")
        assert search.index_path(Scope(workspace_id=other, project_id=project), build).startswith(f"/ar-knowledge-{other.hex}-")


    def test_explicit_knowledge_workspaces_extend_existing_exact_scope(self):
        import json
        from research.api.store import Store
        from research.development.primary_profile import regular_knowledge_workspace, regular_knowledge_workspaces
        from research.kernel import Scope
        from research.knowledge.opensearch import OpenSearchKnowledgeIndex

        extra, other, project, build = (uuid4() for _ in range(4))
        env = {"RECURSION_ENABLE_SJ_KNOWLEDGE": "1",
               "RECURSION_COMMISSIONED_KNOWLEDGE_WORKSPACES": json.dumps([str(extra)])}
        scopes = regular_knowledge_workspaces(env)
        assert scopes == {extra, regular_knowledge_workspace(env)}
        source = Store(fresh_knowledge_workspaces=scopes)
        search = OpenSearchKnowledgeIndex(None, fresh_knowledge_workspaces=scopes)
        for workspace in scopes:
            assert source.write_blob("ar-sources", workspace, project, b"source").key.startswith(
                f"project-knowledge-v1/{workspace}/{project}/")
            assert search.index_path(Scope(workspace_id=workspace, project_id=project), build).startswith(
                f"/ar-project-v1-knowledge-{workspace.hex}-{project.hex}-")
        assert source.write_blob("ar-sources", other, project, b"source").key.startswith(f"{other}/{project}/")
        assert search.index_path(Scope(workspace_id=other, project_id=project), build).startswith(
            f"/ar-knowledge-{other.hex}-{project.hex}-")
        for invalid in ("true", '["*"]', json.dumps([str(extra)] * 2)):
            with self.assertRaises(ValueError):
                regular_knowledge_workspaces({"RECURSION_COMMISSIONED_KNOWLEDGE_WORKSPACES": invalid})

    def test_automatic_experiments_keep_their_existing_limits(self):
        from research.development.primary_profile import valid_local_experiment_approval

        budget = {"max_calls": 6, "max_tokens": 24000, "max_iterations": 1}
        approval = {"model_execution": "local_development", "model_budget": budget, "automatic_restricted_execution": True}
        assert valid_local_experiment_approval(approval)
        assert not valid_local_experiment_approval({**approval, "fetch_public_references": True})
        for field, value in [("max_tokens", 24001), ("max_iterations", 2), ("max_calls", None), ("max_calls", 7)]:
            assert not valid_local_experiment_approval({**approval, "model_budget": {**budget, field: value}})


    def test_primary_approval_applies_pilot_policy_only_to_automatic_experiments(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from research.api import primary_app
        from research.development.primary_profile import DATABASE, REGULAR_WORKSPACE
        from research.kernel.research_contracts import ResearchApproval

        app = FastAPI()

        @app.post(primary_app.WORKSPACES + "/{workspace}/projects/{project}/research/intakes/{plan}/approve")
        def approve(workspace: UUID, project: UUID, plan: UUID, body: ResearchApproval):
            assert primary_app.COMMIT.get()
            return body

        project, plan = uuid4(), uuid4()
        path = f"{primary_app.REGULAR_ROOT}/{project}/research/intakes/{plan}/approve"
        ui_body = {"plan_sha256": "a" * 64, "revision": 2}
        model_body = {**ui_body, "model_execution": "local_development", "fetch_public_references": True,
                      "model_budget": {"max_calls": 12, "max_tokens": 30_000, "max_iterations": 2}}
        saved = {"experimental_execution_scope": {"mode": "investigation_only"}}
        env = {"RECURSION_API_REPORT_CATALOG_DSN": f"host=127.0.0.1 port=60485 dbname={DATABASE}",
               "RECURSION_API_S3_ENDPOINT": "http://127.0.0.1:19000"}
        connection = MagicMock()
        result = connection.__enter__.return_value.execute.return_value
        with ExitStack() as stack:
            stack.enter_context(patch.dict(primary_app.os.environ, env, clear=True))
            stack.enter_context(patch.object(primary_app.Connection, "connect", return_value=connection))
            commissioned = stack.enter_context(patch.object(primary_app, "active_commissioned_python_scopes", return_value=set()))
            stack.enter_context(patch.object(primary_app, "private_directory", return_value=Path("unused")))
            stack.enter_context(patch.object(primary_app.bootstrap, "build_configured_application", return_value=app))
            connection.execute.return_value.fetchone.return_value = (DATABASE, False)
            client = stack.enter_context(TestClient(primary_app.create()))

            result.fetchone.side_effect = [(True,), (saved,)]
            offline = client.post(path, json=ui_body)
            assert offline.status_code == 200
            assert offline.json()["model_execution"] == "offline"
            eligibility = connection.__enter__.return_value.execute.call_args_list
            assert any("w.status='active'" in call.args[0] and call.args[1][2] is False for call in eligibility)
            assert connection.__enter__.return_value.execute.call_args.args[1] == (REGULAR_WORKSPACE, str(project), str(plan))

            from research.evaluation.repository_fixtures import DEFAULT_FIXTURE, FIXTURES
            bundled = {"fixture": DEFAULT_FIXTURE, "fixture_sha256": FIXTURES[DEFAULT_FIXTURE].fingerprint(),
                       "experimental_execution_scope": {"mode": "bundled_fixture", "blockers": []}}
            result.fetchone.side_effect = [(True,), (bundled,)]
            accepted = client.post(path, json=ui_body)
            assert accepted.status_code == 200
            assert accepted.json()["model_execution"] == "offline"
            for patch_plan, patch_request in [
                ({"fixture_sha256": "bad"}, {}), ({"fixture": "unregistered"}, {}),
                ({"generate_workspace": True}, {}), ({"snapshot_id": str(uuid4())}, {}),
                ({"experimental_execution_scope": {"mode": "bundled_fixture", "blockers": ["blocked"]}}, {}),
                ({}, {"fetch_public_references": True}), ({}, {"automatic_restricted_execution": True}),
                ({}, {"model_budget": {}}),
            ]:
                result.fetchone.side_effect = [(True,), (bundled | patch_plan,)]
                rejected = client.post(path, json=ui_body | patch_request)
                assert rejected.status_code == 422
                assert rejected.json()["code"] == "BUNDLED_FIXTURE_APPROVAL_REQUIRED"

            result.fetchone.side_effect = [(True,), ({"generate_workspace": True},)]
            assert client.post(path, json=ui_body).json()["code"] == "OFFLINE_INVESTIGATION_REQUIRED"

            result.fetchone.side_effect = [(True,)]
            live = client.post(path, json=model_body)
            assert live.status_code == 200
            assert live.json()["fetch_public_references"] is True
            assert live.json()["model_budget"]["max_tokens"] == 30_000
            commissioned.assert_not_called()

            result.fetchone.side_effect = [(True,)]
            auto = {**model_body, "automatic_restricted_execution": True}
            assert client.post(path, json=auto).json()["code"] == "WORKSPACE_EXECUTION_UNAVAILABLE"
            commissioned.return_value = {primary_app.Scope.parse(REGULAR_WORKSPACE, project)}
            result.fetchone.side_effect = [(True,)]
            assert client.post(path, json=auto).json()["code"] == "LAB_BUDGET_REQUIRED"

            result.fetchone.side_effect = [(False,)]
            assert client.post(path, json=ui_body).json()["code"] == "PROJECT_HISTORY_READ_ONLY"


    def test_python_commissioning_cannot_select_a_whole_or_foreign_workspace(self):
        from research.development.primary_profile import DATABASE, REGULAR_WORKSPACE
        from research.development.python_commissioning import commissioned_python_scope

        assert commissioned_python_scope({}) is None
        selected = str(uuid4())
        config = {"RECURSION_ENABLE_PHASE1_PYTHON": "1", "RECURSION_PHASE1_PROJECT_ID": selected,
                  "RECURSION_PHASE1_WORKSPACE_ID": REGULAR_WORKSPACE, "RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON": "1"}
        dsn = f"host=127.0.0.1 port=61863 dbname={DATABASE}"
        scope = commissioned_python_scope(config, dsn=dsn)
        assert str(scope.project_id) == selected
        assert str(scope.workspace_id) == REGULAR_WORKSPACE
        for env, route in ((config, dsn.replace("61863", "15432")),
                           (config, dsn.replace(DATABASE, "recursion")),
                           ({**config, "RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON": "0"}, dsn),
                           ({**config, "RECURSION_PHASE1_WORKSPACE_ID": str(uuid4())}, dsn)):
            try:
                commissioned_python_scope(env, dsn=route)
            except PermissionError:
                pass
            else:
                raise AssertionError("Expected unsafe Python enrollment to fail")
        assert commissioned_python_scope({**config, "RECURSION_PHASE1_PROJECT_ID": ""}, dsn=dsn) is None


    def test_offline_route_only_allows_saved_investigation_without_model_or_experiment(self):
        from research.development.primary_profile import valid_local_offline_investigation

        body = {"model_execution": "offline"}
        plan = {"experimental_execution_scope": {"mode": "investigation_only"}}
        assert valid_local_offline_investigation(body, plan)
        assert valid_local_offline_investigation({"plan_sha256": "a" * 64, "revision": 2}, plan)
        for request in ({**body, "model_execution": "local_development"},
                        {**body, "model_budget": {}}, {**body, "fetch_public_references": True},
                        {**body, "automatic_restricted_execution": True}):
            assert not valid_local_offline_investigation(request, plan)
        for saved in (None, {}, {**plan, "experimental_execution_scope": {"mode": "reviewed_python"}},
                      {**plan, "experimental_execution_scope": {"mode": "registered_development"}},
                      {**plan, "experiment_required": True}, {**plan, "generate_workspace": True},
                      {**plan, "python_evaluation_draft": True}, {**plan, "fixture": "fixture"},
                      {**plan, "snapshot_id": str(uuid4())}, {**plan, "restricted_contract": {}}):
            assert not valid_local_offline_investigation(body, saved)
