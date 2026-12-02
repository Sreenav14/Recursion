"""Run one bounded round of planning, specialist dispatch and result merge."""

from collections.abc import Callable, Mapping
from typing import Annotated, NotRequired, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from ..agents.contracts import (
    BaselineEvidence, Objective, Profile, ResearchPlan, ResearchScope, RetrievalEvidence, SpecialistFinding, TaskSpec, ToolName,
)
from ..agents.factory import BudgetExceeded, approved_model, check_plan_budget, create_tasks
from ..agents.store import ResearchTaskStore
from .checkpoints import new_checkpointer


class TaskResult(TypedDict):
    agent_id: str
    status: str
    summary: str
    proposed_config: dict[str, object] | str | None
    followup: NotRequired[dict[str, object]]


def merge_results(left: dict[str, TaskResult], right: dict[str, TaskResult]) -> dict[str, TaskResult]:
    merged = left.copy()
    for task_id, result in right.items():
        if task_id in merged and merged[task_id] != result:
            raise ValueError(f"conflicting specialist result for task {task_id}")
        merged[task_id] = result
    return merged


class ResearchState(TypedDict, total=False):
    tasks: list[str]
    results: Annotated[dict[str, TaskResult], merge_results]


def build_research_graph(
    *, scope: ResearchScope, run_id: UUID, objective: Objective, baseline: BaselineEvidence,
    plan_research: Callable[[str, BaselineEvidence], object],
    run_specialist: Callable[[TaskSpec, BaselineEvidence | None], object],
    model_profiles: Mapping[Profile, str], allowed_tools: frozenset[ToolName],
    specialist_max_tokens: int, checkpointer=None, task_store: ResearchTaskStore | None = None,
    reserved_tokens: int = 0, max_tool_calls: int | None = None,
    plan_token_budget: int | None = None,
    retrieval_evidence: RetrievalEvidence | None = None,
):
    # Two different budgets (AUDIT M4): ``specialist_max_tokens`` is the
    # per-task output-token cap enforced at dispatch;
    # ``plan_token_budget`` is the campaign total the whole plan must
    # fit, enforced by check_plan_budget at admission and dispatch.
    # Legacy callers passed one number serving both roles, so an
    # omitted plan_token_budget defaults to specialist_max_tokens and
    # their behavior is unchanged.
    if plan_token_budget is None:
        plan_token_budget = specialist_max_tokens
    if checkpointer is None:
        checkpointer = new_checkpointer()

    def plan(_: ResearchState) -> ResearchState:
        saved = task_store.load_tasks(scope, run_id) if task_store is not None else []
        proposal = (ResearchPlan(specialists=[task.spec for task in saved]) if saved
                    else ResearchPlan.model_validate(plan_research(objective, baseline)))
        tasks = create_tasks(proposal, scope, run_id, model_profiles, allowed_tools, plan_token_budget,
                             reserved_tokens=reserved_tokens, max_tool_calls=max_tool_calls)
        if retrieval_evidence is not None:
            tasks = [task.model_copy(update={"retrieval_evidence": retrieval_evidence}) for task in tasks]
        if saved and saved != tasks:
            raise ValueError("persisted plan does not match the current research run")
        if task_store is not None and tasks and not saved:
            task_store.register_tasks(scope, run_id, tasks)
        return {"tasks": [task.model_dump_json() for task in tasks]}

    def dispatch(state: ResearchState) -> list[Send] | str:
        tasks = [TaskSpec.model_validate_json(task) for task in state["tasks"]]
        if not tasks:
            return END
        # Carry the accepted plan's totals so each dispatch can re-check the
        # reservation before any specialist runs.
        totals = {
            "plan_tokens": sum(task.spec.max_output_tokens for task in tasks),
            "plan_tool_calls": sum(task.spec.max_tool_calls for task in tasks),
        }
        return [Send("specialist", {"task": task.model_dump_json(), **totals}) for task in tasks]

    def specialist(state: dict) -> ResearchState:
        task = TaskSpec.model_validate_json(state["task"])
        if (task.scope != scope or task.spec.max_output_tokens > specialist_max_tokens
                or approved_model(task.spec, model_profiles, allowed_tools) != task.model_id):
            raise ValueError("specialist task does not match the current research policy")
        # The same admission check, re-run at dispatch (AUDIT M4: one
        # check function for both). The node holds only its own task,
        # so the accepted plan's total travels in the state and is
        # checked as reserved + plan total against the campaign budget.
        check_plan_budget([], plan_token_budget=plan_token_budget,
                          reserved_tokens=reserved_tokens + state["plan_tokens"])
        if max_tool_calls is not None and state["plan_tool_calls"] > max_tool_calls:
            raise BudgetExceeded("specialist plan exceeds its campaign tool call budget")
        finding = task_store.claim_task(task) if task_store is not None else None
        if finding is None:
            evidence = baseline if "get_baseline" in task.spec.tool_names else None
            finding = SpecialistFinding.model_validate(run_specialist(task, evidence))
            if task_store is not None:
                task_store.complete_task(task, finding)
        result: TaskResult = {
            "agent_id": str(task.agent_id), "status": "completed",
            "summary": finding.summary,
            "proposed_config": finding.model_dump(mode="json")["proposed_config"],
        }
        if finding.followup is not None:
            result["followup"] = finding.followup.model_dump(mode="json")
        return {"results": {str(task.id): result}}

    graph = StateGraph(ResearchState)
    graph.add_node("plan", plan)
    graph.add_node("specialist", specialist)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", dispatch, ["specialist", END])
    graph.add_edge("specialist", END)
    return graph.compile(checkpointer=checkpointer)
