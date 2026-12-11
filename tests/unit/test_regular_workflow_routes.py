from uuid import uuid4

from research.development.primary_profile import regular_feature_for_write


def test_regular_workflow_blockers_are_specific_to_exact_methods_and_routes():
    item = uuid4()
    for method, route in (
        ("POST", "/sources"), ("POST", "/corpora"),
        ("POST", f"/sources/{item}/versions"),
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


def test_fresh_knowledge_uses_new_namespaces_only_when_explicitly_enabled():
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


def test_no_fixed_call_cap_does_not_open_other_approval_limits():
    from research.development.primary_profile import valid_local_objective_approval

    budget = {"max_calls": None, "max_tokens": 24000, "max_iterations": 1}
    approval = {"model_execution": "local_development", "model_budget": budget}
    assert valid_local_objective_approval(approval, regular=True)
    assert valid_local_objective_approval({**approval, "model_budget": {**budget, "max_calls": 12}})
    assert not valid_local_objective_approval({**approval, "fetch_public_references": True})
    for field, value in [("max_tokens", 24001), ("max_iterations", 2), ("max_calls", True)]:
        assert not valid_local_objective_approval({**approval, "model_budget": {**budget, field: value}})
    auto = {**approval, "automatic_restricted_execution": True}
    assert not valid_local_objective_approval(auto)
    assert valid_local_objective_approval({**auto, "model_budget": {**budget, "max_calls": 6}})
    assert not valid_local_objective_approval({**auto, "model_budget": {**budget, "max_calls": 6}}, regular=True)


def test_python_commissioning_cannot_select_a_whole_or_foreign_workspace():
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


def test_offline_route_only_allows_saved_investigation_without_model_or_experiment():
    from research.development.primary_profile import valid_local_offline_investigation

    body = {"model_execution": "offline"}
    plan = {"experimental_execution_scope": {"mode": "investigation_only"}}
    assert valid_local_offline_investigation(body, plan)
    for request in ({}, {**body, "model_execution": "local_development"},
                    {**body, "model_budget": {}}, {**body, "fetch_public_references": True},
                    {**body, "automatic_restricted_execution": True}):
        assert not valid_local_offline_investigation(request, plan)
    for saved in (None, {}, {**plan, "experimental_execution_scope": {"mode": "reviewed_python"}},
                  {**plan, "experimental_execution_scope": {"mode": "registered_development"}},
                  {**plan, "experiment_required": True}, {**plan, "generate_workspace": True},
                  {**plan, "python_evaluation_draft": True}, {**plan, "fixture": "fixture"},
                  {**plan, "snapshot_id": str(uuid4())}, {**plan, "restricted_contract": {}}):
        assert not valid_local_offline_investigation(body, saved)
