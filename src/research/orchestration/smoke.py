"""Run the research graph with deterministic models and public evidence."""

from uuid import UUID

from langsmith import tracing_context

from ..agents.contracts import BaselineEvidence, ResearchScope, TaskSpec
from ..evaluation.smoke import run_smoke
from .checkpoints import new_checkpointer, thread_config
from .research import build_research_graph


def run_research_smoke() -> dict:
    def plan(objective: str, baseline: BaselineEvidence) -> dict:
        return {"specialists": [
            {
                "role": "Baseline analyst", "objective": objective, "model_profile": "research",
                "tool_names": ["get_baseline"], "max_tool_calls": 1, "max_output_tokens": 160,
            },
            {
                "role": "Retrieval specialist", "objective": "Propose one BM25 configuration to test.",
                "model_profile": "research", "max_output_tokens": 160,
            },
        ]}

    def specialist(task: TaskSpec, baseline: BaselineEvidence | None) -> dict:
        if baseline is not None:
            return {"summary": f"Public development baseline Recall@10 was {baseline.recall_at_10:.3f}."}
        return {
            "summary": "Test whether BM25 length normalization improves candidate retrieval.",
            "proposed_config": "bm25_length_normalization",
        }

    baseline = BaselineEvidence.model_validate(run_smoke()["baseline"]["metrics"])
    run_id = UUID(int=4)
    graph = build_research_graph(
        scope=ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2), campaign_id=UUID(int=3)),
        run_id=run_id, objective="Improve document retrieval against the public fixture.", baseline=baseline,
        plan_research=plan, run_specialist=specialist, model_profiles={"research": "deterministic-smoke"},
        allowed_tools=frozenset({"get_baseline"}), specialist_max_tokens=320,
        plan_token_budget=320, checkpointer=new_checkpointer(),
    )
    with tracing_context(enabled=False):
        result = graph.invoke({"results": {}}, {**thread_config(run_id), "max_concurrency": 3})
    return {"schema_version": 1, "mode": "deterministic_research_smoke", "results": result["results"]}
