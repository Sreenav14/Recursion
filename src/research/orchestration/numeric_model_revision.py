"""Budgeted, checkpointed model advice for approved numerical experiment knobs."""

import json
import re
from math import isfinite
from typing import Annotated, Literal, TypedDict

from pydantic import Field, StringConstraints

from ..intelligence.gateway import GatewayRequest
from ..kernel import fingerprint
from ..kernel.contracts import Contract
from .checkpoints import invoke_or_resume

Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
Value = int | float | str


class NumericRevisionAdvice(Contract):
    action: Literal["revise", "stop"]
    rationale: Annotated[str, StringConstraints(min_length=5, max_length=800)]
    changes: dict[Name, Value] = Field(default_factory=dict, max_length=1)


class _RevisionState(TypedDict, total=False):
    input_sha256: str
    advice: dict


def advise_numeric_revision(checkpointer, *, thread_id, comparison_id, experiment_summary,
                            metrics, knobs, current, remaining_trials, route, call, alive):
    """Give the configured gateway only reviewed descriptions and independent aggregates.

    Callers own evaluator provenance, lease, model allowance and execution admission.
    The response can change one approved scalar knob, not source, evidence or resources.
    """
    from langgraph.graph import END, START, StateGraph

    if type(remaining_trials) is not int or remaining_trials < 1:
        return None
    if (not isinstance(experiment_summary, str) or not 1 <= len(experiment_summary) <= 2400
            or not 1 <= len(metrics) <= 10 or not 1 <= len(knobs) <= 12 or knobs.keys() != current.keys()):
        raise ValueError("Expected a bounded, reviewed development summary")
    for key, value in metrics.items():
        if (not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key)
                or type(value) not in (float, int) or not isfinite(value) or abs(value) > 10**12):
            raise ValueError("Metrics must be named finite aggregates")
    for key, values in knobs.items():
        if (not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key) or not 2 <= len(values) <= 12
                or any(type(v) is not type(current[key]) or not (
                    isinstance(v, str) and len(v) <= 40 or type(v) in (int, float) and isfinite(v)
                ) for v in values) or current[key] not in values):
            raise ValueError("Invalid approved knob or current setting")
    outbound = {
        "task": (
            "Analyze the independently measured development result. Distinguish evidence from hypotheses. "
            "Recommend one controlled change from the approved settings or stop if a revision is not justified. "
            "Do not promise an improvement; all dataset, evaluator and resource limits are fixed. "
            "Return action, rationale, and changes; only revise if exactly one setting changes."
        ),
        "experiment": experiment_summary,
        "development_aggregates": metrics,
        "approved_settings": knobs,
        "current_settings": current,
        "remaining_trials": remaining_trials,
    }
    input_sha = fingerprint({"scope": thread_id, "comparison": comparison_id, "route": route, "request": outbound})

    def require_active():
        if not alive():
            raise RuntimeError("The objective lease is no longer active")

    def revise(state):
        require_active()
        if state.get("input_sha256") != input_sha:
            raise ValueError("Numeric revision checkpoint inputs changed")
        raw = call(route, f"numeric-model-revision:{input_sha[:32]}", GatewayRequest(
            kind="plan", structured_input=json.dumps(outbound, allow_nan=False),
            structured_contract=NumericRevisionAdvice, max_output_tokens=1024,
        ))
        require_active()
        advice = NumericRevisionAdvice.model_validate(raw)
        if advice.action == "stop":
            if advice.changes:
                raise ValueError("A stop may not change settings")
        else:
            if len(advice.changes) != 1:
                raise ValueError("Exactly one controlled change is required")
            for key, value in advice.changes.items():
                if (key not in knobs or type(value) is not type(current[key])
                        or value not in knobs[key] or value == current[key]):
                    raise ValueError("Model proposed an unapproved or duplicate setting")
        return {"advice": advice.model_dump(mode="json")}

    builder = StateGraph(_RevisionState)
    builder.add_node("review_independent_development_results", revise)
    builder.add_edge(START, "review_independent_development_results")
    builder.add_edge("review_independent_development_results", END)
    graph = builder.compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": f"numeric-model-revision-v1:{fingerprint(thread_id)}:{comparison_id}"}}
    require_active()
    prior = graph.get_state(config)
    if prior.metadata and prior.values.get("input_sha256") != input_sha:
        raise ValueError("Numeric revision checkpoint inputs changed")
    result = invoke_or_resume(graph, config, {"input_sha256": input_sha})
    require_active()
    if result.get("input_sha256") != input_sha:
        raise ValueError("Numeric revision checkpoint inputs changed")
    return NumericRevisionAdvice.model_validate(result["advice"])

