"""Accept an entire principal plan before dispatching any specialist."""

from collections.abc import Mapping
from uuid import UUID, uuid5

from .contracts import AgentSpec, Profile, ResearchPlan, ResearchScope, TaskSpec, ToolName


class BudgetExceeded(ValueError):
    """The plan's reserved plus requested resources exceed its budget."""


def check_plan_budget(
    specs: list[AgentSpec], *, plan_token_budget: int,
    reserved_tokens: int = 0, max_tool_calls: int | None = None,
) -> None:
    """Reservation check run at admission and again at dispatch.

    ``plan_token_budget`` is the CAMPAIGN total for specialist output
    tokens (AUDIT M4: this was overloaded as ``specialist_max_tokens``,
    which is the separate per-task cap enforced at dispatch in the
    orchestration graph). reserved_tokens is what earlier work in the
    campaign has already reserved; the plan may only proceed if
    reserved + requested output tokens fit the campaign budget, and
    (when given) the plan's total tool-call grants fit the campaign
    tool-call limit.
    """
    if reserved_tokens < 0:
        raise ValueError("reserved token count cannot be negative")
    if reserved_tokens + sum(spec.max_output_tokens for spec in specs) > plan_token_budget:
        raise BudgetExceeded("specialist plan exceeds its campaign output token budget")
    if max_tool_calls is not None and sum(spec.max_tool_calls for spec in specs) > max_tool_calls:
        raise BudgetExceeded("specialist plan exceeds its campaign tool call budget")


def approved_model(
    spec: AgentSpec, model_profiles: Mapping[Profile, str], allowed_tools: frozenset[ToolName],
) -> str:
    model_id = model_profiles.get(spec.model_profile)
    if model_id is None:
        raise ValueError(f"model profile is not approved: {spec.model_profile}")
    if not set(spec.tool_names) <= allowed_tools:
        raise ValueError("specialist requested a tool that is unavailable to this campaign")
    if len(spec.tool_names) > spec.max_tool_calls:
        raise ValueError("specialist tool grants exceed its call limit")
    return model_id


def create_tasks(
    plan: ResearchPlan,
    scope: ResearchScope,
    run_id: UUID,
    model_profiles: Mapping[Profile, str],
    allowed_tools: frozenset[ToolName],
    plan_token_budget: int,
    reserved_tokens: int = 0,
    max_tool_calls: int | None = None,
) -> list[TaskSpec]:
    check_plan_budget(plan.specialists, plan_token_budget=plan_token_budget,
                      reserved_tokens=reserved_tokens, max_tool_calls=max_tool_calls)

    tasks = []
    for index, spec in enumerate(plan.specialists):
        model_id = approved_model(spec, model_profiles, allowed_tools)
        identity = f"research-v1:{scope.workspace_id}:{scope.project_id}:{run_id}:{index}"
        tasks.append(TaskSpec(
            id=uuid5(scope.campaign_id, f"task:{identity}"),
            agent_id=uuid5(scope.campaign_id, f"agent:{identity}"),
            scope=scope, model_id=model_id, spec=spec,
        ))
    return tasks
