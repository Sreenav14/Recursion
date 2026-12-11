"""Bounded aggregate-only model proposals for the controlled Python decision lane."""
from dataclasses import asdict
import ast
import json
from typing import Annotated, Literal, TypedDict

from pydantic import StringConstraints

from ..evaluation.restricted_feedback import RestrictedDevelopmentResult
from ..experiments.restricted_decision import compile_guest_decision
from ..experiments.workspace import ExperimentalWorkspace
from ..intelligence.gateway import GatewayRequest
from ..intelligence.gateway_errors import GatewayError
from ..kernel import fingerprint
from ..kernel.contracts import Contract
from .checkpoints import invoke_or_resume
from .objective_research import checkpointed_restricted_feedback, model_stop_reason
from .python_admission import python_proposal_digest
from .restricted_revision import RestrictedRevision


class RuleRevisionResponse(Contract):
    action: Literal["revise", "stop"]
    decision_expression: Annotated[str, StringConstraints(min_length=1, max_length=400)] | None = None


class _RevisionState(TypedDict, total=False):
    input_sha256: str
    proposal: dict | None


def _checked_rule(workspace, features):
    rules = [file for file in workspace.files if file.path == "rule.py" and file.kind == "source"]
    if len(rules) != 1:
        return None
    try:
        tree = ast.parse(rules[0].content)
    except SyntaxError:
        return None
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return None
    fn = tree.body[0]
    args = fn.args
    if (fn.decorator_list or fn.returns is not None or fn.type_comment is not None
            or getattr(fn, "type_params", ()) or args.posonlyargs or args.kwonlyargs or args.vararg
            or args.kwarg or args.defaults or args.kw_defaults
            or tuple(arg.arg for arg in args.args) != features
            or any(arg.annotation is not None or arg.type_comment is not None for arg in args.args)
            or len(fn.body) != 1 or not isinstance(fn.body[0], ast.Return) or fn.body[0].value is None):
        return None
    try:
        program = compile_guest_decision(ast.unparse(fn.body[0].value), features)
    except (SyntaxError, ValueError):
        return None
    return fn.name, program


def checkpointed_python_model_revision(
    checkpointer, *, objective_thread_id, result: RestrictedDevelopmentResult, current_iteration: int,
    iteration_limit: int, remaining_proposals: int, baseline_manifest: dict, baseline_version: str,
    prior_manifest: dict, prior_version: str, feature_names: tuple[str, ...], route: str, call, alive,
) -> RestrictedRevision | None:
    """Use one already budgeted, scoped configured model call, or abstain.

    The injected caller must commit/reuse the stable model operation through its
    existing ledger. Never pass evaluator labels, raw outputs or holdout data.
    """
    from langgraph.graph import END, START, StateGraph

    if not isinstance(route, str) or not route.strip():
        raise ValueError("A configured objective model route is required")
    decision = checkpointed_restricted_feedback(
        checkpointer, objective_thread_id=objective_thread_id, result=result, current_iteration=current_iteration,
        iteration_limit=iteration_limit, remaining_proposals=remaining_proposals, alive=alive,
    )
    if decision["action"] != "propose_revision":
        return None
    baseline = ExperimentalWorkspace.verify_manifest(baseline_manifest, expected_version=baseline_version)
    prior = ExperimentalWorkspace.verify_manifest(prior_manifest, expected_version=prior_version)
    base_rule, old_rule = _checked_rule(baseline, feature_names), _checked_rule(prior, feature_names)
    if base_rule is None or old_rule is None:
        return None
    outbound = {
        "task": "Suggest one new pure Boolean expression over the named integer features, or stop. "
                "Use only integer literals, comparisons, and/or/not. No programs, imports, or assertions.",
        "feature_names": list(feature_names),
        "development_aggregate": {"cases": result.cases, "baseline_correct": result.baseline_correct,
                                  "candidate_correct": result.candidate_correct},
    }
    internal = fingerprint({"request": outbound, "route": route, "prior": prior_version,
                            "baseline": baseline_version, "evaluation": asdict(result),
                            "current_iteration": current_iteration, "iteration_limit": iteration_limit,
                            "remaining_proposals": remaining_proposals})
    thread_hash = fingerprint(objective_thread_id)
    operation_key = f"restricted-python-revision:{current_iteration}:{internal[:24]}"

    def require_active():
        if not alive():
            raise RuntimeError("The objective lease is no longer active.")

    def revise(state):
        require_active()
        if state.get("input_sha256") != internal:
            raise ValueError("Python revision checkpoint inputs changed")
        try:
            response = call(route, operation_key, GatewayRequest(
                kind="plan", structured_input=json.dumps(outbound, separators=(",", ":")),
                structured_contract=RuleRevisionResponse, max_output_tokens=512,
            ))
        except GatewayError as exc:
            if model_stop_reason(exc) is None:
                raise
            return {"proposal": None}
        require_active()
        try:
            response = RuleRevisionResponse.model_validate(response)
            if response.action != "revise" or not response.decision_expression:
                return {"proposal": None}
            expression = response.decision_expression.strip()
            program = compile_guest_decision(expression, feature_names)
            if program in (base_rule[1], old_rule[1]):
                return {"proposal": None}
            canonical = ast.unparse(ast.parse(expression, mode="eval"))
        except (SyntaxError, TypeError, ValueError):
            return {"proposal": None}
        child = prior.model_dump()
        for file in child["files"]:
            if file["path"] == "rule.py":
                file["content"] = f"def {old_rule[0]}({', '.join(feature_names)}):\n    return {canonical}\n"
        manifest = ExperimentalWorkspace.model_validate(child).manifest(parent_sha256=prior_version)
        require_active()
        return {"proposal": {"manifest": manifest, "next_iteration": decision["next_iteration"],
                             "program_sha256": python_proposal_digest(manifest, manifest["version_sha256"])}}

    builder = StateGraph(_RevisionState)
    builder.add_node("revise_with_development_aggregate", revise)
    builder.add_edge(START, "revise_with_development_aggregate").add_edge("revise_with_development_aggregate", END)
    graph = builder.compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": f"objective-python-model-revision-v1:{thread_hash}:{current_iteration}"}}
    require_active()
    state = graph.get_state(config)
    if state.metadata and state.values.get("input_sha256") != internal:
        raise ValueError("Python revision checkpoint inputs changed")
    completed = invoke_or_resume(graph, config, {"input_sha256": internal})
    require_active()
    if completed.get("input_sha256") != internal:
        raise ValueError("Python revision checkpoint inputs changed")
    return RestrictedRevision(**completed["proposal"]) if completed.get("proposal") else None
