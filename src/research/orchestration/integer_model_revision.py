"""One bounded, aggregate-only model revision for a registered decision contract."""
import ast
from hashlib import sha256
import json
from typing import Annotated

from pydantic import StringConstraints

from ..experiments.restricted_decision import compile_guest_decision, restricted_workspace_source
from ..experiments.workspace import ExperimentalWorkspace
from ..intelligence.gateway import GatewayRequest
from ..intelligence.gateway_errors import GatewayError
from ..kernel import fingerprint
from .checkpoints import invoke_or_resume
from .objective_research import model_stop_reason
from .python_model_revision import RuleRevisionResponse, _RevisionState
from .restricted_revision import RestrictedRevision


REGISTERED_REVISION_OUTPUT_TOKENS = 1_400


class RegisteredRevisionResponse(RuleRevisionResponse):
    diagnosis: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=220)] | None = None


def checkpointed_integer_model_revision(
    checkpointer, *, objective_thread_id, result, baseline_manifest, baseline_version,
    prior_manifest, prior_version, feature_names, route, call, alive,
):
    """Persist an unmeasured child; never expose cases, labels, or protected artifacts."""
    from langgraph.graph import END, START, StateGraph

    base = restricted_workspace_source(baseline_manifest, expected_version=baseline_version)
    prior = restricted_workspace_source(prior_manifest, expected_version=prior_version)
    workspace = ExperimentalWorkspace.verify_manifest(prior_manifest, expected_version=prior_version)
    seen = {compile_guest_decision(source, feature_names) for source in (base, prior)}
    outbound = {
        "task": "Use the baseline, prior rule and aggregate to form a falsifiable explanation for the "
                "relative performance. Counts do not identify individual errors: keep the explanation a hypothesis. "
                "When a distinct plausible hypothesis can be tested under the same contract, propose exactly one "
                "revised Boolean expression rather than asking for private cases. Use only the named integer "
                "features, integer literals, comparisons and and/or/not. No imports, functions or statements. "
                "Return exactly one JSON object with the keys action, decision_expression, and diagnosis. "
                 "For a revision use action = 'revise' and a single Boolean expression string of at most 400 characters. "
                 "If no distinct testable revision is available use action = 'stop' and decision_expression = null. "
                 "Use one sentence of at most 180 characters for diagnosis, or null. No extra keys, Markdown, "
                 "or claims of unmeasured improvement.",
        "feature_names": list(feature_names),
        "baseline_expression": ast.unparse(ast.parse(base, mode="eval")),
        "prior_expression": ast.unparse(ast.parse(prior, mode="eval")),
        "development_aggregate": {"cases": result.cases, "baseline_correct": result.baseline_correct,
                                  "candidate_correct": result.candidate_correct},
    }
    internal = fingerprint({"request": outbound, "route": route, "prior_version": prior_version,
                            "baseline_version": baseline_version, "baseline_receipt": result.baseline_receipt_sha256,
                            "candidate_receipt": result.candidate_receipt_sha256})

    def require_active():
        if not alive():
            raise RuntimeError("The restricted model revision lease is no longer active.")

    def revise(state):
        require_active()
        if state.get("input_sha256") != internal:
            raise ValueError("Restricted model revision checkpoint inputs changed")
        try:
            response = call(route, "registered-integer-revision:1", GatewayRequest(
                kind="plan", structured_input=json.dumps(outbound, separators=(",", ":")),
                structured_contract=RegisteredRevisionResponse, max_output_tokens=REGISTERED_REVISION_OUTPUT_TOKENS,
            ))
        except GatewayError as exc:
            if model_stop_reason(exc) is None:
                raise
            return {"proposal": None}
        require_active()
        try:
            response = RegisteredRevisionResponse.model_validate(response)
            if response.action != "revise" or not response.decision_expression:
                return {"proposal": None}
            expression = response.decision_expression.strip()
            program = compile_guest_decision(expression, feature_names)
            if program in seen:
                return {"proposal": None}
            canonical = ast.unparse(ast.parse(expression, mode="eval"))
        except (SyntaxError, TypeError, ValueError):
            return {"proposal": None}
        child = workspace.model_dump()
        for file in child["files"]:
            if file["path"] == workspace.entrypoint:
                file["content"] = canonical
        manifest = ExperimentalWorkspace.model_validate(child).manifest(parent_sha256=prior_version)
        if response.diagnosis:
            manifest["research_diagnosis"] = response.diagnosis
        require_active()
        return {"proposal": {"manifest": manifest, "next_iteration": 2,
                             "program_sha256": sha256(program.encode()).hexdigest()}}

    builder = StateGraph(_RevisionState)
    builder.add_node("revise_with_development_aggregate", revise)
    builder.add_edge(START, "revise_with_development_aggregate").add_edge("revise_with_development_aggregate", END)
    graph = builder.compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": f"objective-integer-model-revision-v1:{fingerprint(objective_thread_id)}"}}
    require_active()
    state = graph.get_state(config)
    if state.metadata and state.values.get("input_sha256") != internal:
        raise ValueError("Restricted model revision checkpoint inputs changed")
    completed = invoke_or_resume(graph, config, {"input_sha256": internal})
    require_active()
    if completed.get("input_sha256") != internal:
        raise ValueError("Restricted model revision checkpoint inputs changed")
    return RestrictedRevision(**completed["proposal"]) if completed.get("proposal") else None

