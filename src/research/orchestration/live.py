"""Run the research graph with real models through the ModelGateway.

This is the live counterpart of orchestration/smoke.py: same public
fixture baseline, same fixed development scope, same graph — but the
plan and specialist callables come from a ModelRuntime, so every model
call passes route eligibility, spend policy, quota admission and the
versioned rate card before exactly one provider dispatch. Any gateway
or provider error propagates; nothing falls back to the deterministic
smoke models.

Graph budgets: AgentSpec caps one specialist at 2,000 output tokens and
a plan at three specialists, so the coherent graph budgets are a 2,000
per-task cap and a 6,000 plan total (3 x 2,000). The smoke runner's
320/320 values fit its fixed 160-token specs but would reject a valid
real plan whose specialists request their contract maximum.
"""

from uuid import UUID, uuid4

from langsmith import tracing_context

from ..agents.contracts import BaselineEvidence, ResearchScope
from ..evaluation.smoke import run_smoke
from ..intelligence.model_runtime import ModelRuntime
from .checkpoints import new_checkpointer, thread_config
from .research import build_research_graph

SPECIALIST_MAX_TOKENS = 2000  # the AgentSpec per-specialist cap
PLAN_TOKEN_BUDGET = 6000  # at most 3 specialists x 2,000


def run_research_live(runtime: ModelRuntime, *,
                      objective: str = "Improve document retrieval against the public fixture.",
                      run_id: UUID | None = None) -> dict:
    run_id = run_id if run_id is not None else uuid4()
    baseline = BaselineEvidence.model_validate(run_smoke()["baseline"]["metrics"])
    scope = ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2),
                          campaign_id=UUID(int=3))
    plan_research, run_specialist = runtime.gateway_callables(scope=scope, run_id=run_id)
    graph = build_research_graph(
        scope=scope, run_id=run_id, objective=objective, baseline=baseline,
        plan_research=plan_research, run_specialist=run_specialist,
        model_profiles=runtime.model_profiles,
        allowed_tools=frozenset({"get_baseline"}),
        specialist_max_tokens=SPECIALIST_MAX_TOKENS,
        plan_token_budget=PLAN_TOKEN_BUDGET,
        checkpointer=new_checkpointer(),
    )
    with tracing_context(enabled=False):
        result = graph.invoke({"results": {}}, {**thread_config(run_id), "max_concurrency": 3})
    return {
        "schema_version": 1,
        "mode": "litellm_research_live",
        "results": result["results"],
        "operations": runtime.operations_summary(),
        "usage": runtime.usage_summary(),
    }
