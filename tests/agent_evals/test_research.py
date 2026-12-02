import unittest
from unittest.mock import Mock
from uuid import UUID

from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver
from langsmith import tracing_context
from pydantic import ValidationError

from research.agents.contracts import BaselineEvidence, ResearchPlan, ResearchScope, SpecialistFinding
from research.agents.store import TaskUnavailable
from research.intelligence.langchain import LangChainResearchModels
from research.orchestration.research import build_research_graph, merge_results
from research.orchestration.smoke import run_research_smoke


def proposal(**overrides):
    return {
        "role": "Retrieval specialist", "objective": "Test a retrieval configuration",
        "model_profile": "research", "max_output_tokens": 120, **overrides,
    }


class ResearchGraphTests(unittest.TestCase):
    def build(self, specialists, run_specialist, *, checkpointer=None, task_store=None,
              allowed_tools=frozenset({"get_baseline"})):
        return build_research_graph(
            scope=ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2), campaign_id=UUID(int=3)),
            run_id=UUID(int=40), objective="Improve retrieval", specialist_max_tokens=240,
            baseline=BaselineEvidence(recall_at_10=0.5, mrr_at_10=0.5, question_count=2),
            plan_research=lambda *_: {"specialists": specialists}, run_specialist=run_specialist,
            model_profiles={"research": "test-model"}, allowed_tools=allowed_tools,
            checkpointer=checkpointer, task_store=task_store,
        )

    @staticmethod
    def invoke(graph):
        with tracing_context(enabled=False):
            return graph.invoke({"results": {}}, {"configurable": {"thread_id": "test"}, "max_concurrency": 3})

    def test_dynamic_dispatch_scopes_tools_and_records_distinct_results(self):
        specialists = [proposal(tool_names=["get_baseline"], max_tool_calls=1), proposal(role="Ranking analyst")]

        def run_specialist(task, baseline):
            self.assertEqual(task.scope.project_id, UUID(int=2))
            self.assertEqual(task.model_id, "test-model")
            return {"summary": "baseline received" if baseline is not None else task.spec.role}

        graph = self.build(specialists, run_specialist, checkpointer=InMemorySaver())
        result = self.invoke(graph)["results"]
        checkpoint = graph.get_state({"configurable": {"thread_id": "test"}})
        self.assertEqual(checkpoint.values["results"], result)
        self.assertEqual({row["summary"] for row in result.values()}, {"baseline received", "Ranking analyst"})
        self.assertEqual(len({row["agent_id"] for row in result.values()}), 2)
        self.assertEqual(self.invoke(self.build(specialists, run_specialist))["results"], result)

    def test_invalid_plan_never_calls_a_specialist(self):
        specialist = Mock()
        for specialists, error in (
            ([proposal(tool_names=["shell"], max_tool_calls=1)], ValidationError),
            ([proposal(workspace_id="foreign")], ValidationError),
            ([proposal(max_delegation_depth=1)], ValidationError),
            ([proposal(max_output_tokens=True)], ValidationError),
            ([proposal()] * 4, ValidationError),
            ([proposal(model_profile="reasoning")], ValueError),
            ([proposal(tool_names=["get_baseline"], max_tool_calls=0)], ValueError),
            ([proposal(max_output_tokens=241)], ValueError),
        ):
            with self.subTest(specialists=specialists), self.assertRaises(error):
                self.invoke(self.build(specialists, specialist))
        specialist.assert_not_called()

    def test_empty_plan_and_invalid_output(self):
        specialist = Mock(return_value={"summary": "Unverified output", "proposed_config": "shell"})
        self.assertEqual(self.invoke(self.build([], specialist))["results"], {})
        specialist.assert_not_called()
        with self.assertRaises(ValidationError):
            self.invoke(self.build([proposal()], specialist))

    def test_merge_replay_and_conflict(self):
        result = {"id": {"agent_id": "agent", "status": "completed", "summary": "a", "proposed_config": None}}
        self.assertEqual(merge_results(result, result), result)
        with self.assertRaisesRegex(ValueError, "conflicting specialist result"):
            merge_results(result, {"id": {**result["id"], "summary": "b"}})

    def test_resume_reuses_persisted_plan_and_completed_finding(self):
        store = Mock()
        store.load_tasks.return_value = []
        store.claim_task.return_value = None
        specialist = Mock(return_value={"summary": "Recorded once"})
        original = self.invoke(self.build([proposal()], specialist, task_store=store))
        accepted = store.register_tasks.call_args.args[2]
        specialist.assert_called_once()

        store.load_tasks.return_value = accepted
        store.claim_task.return_value = SpecialistFinding(summary="Recorded once")
        replayed = self.invoke(self.build([proposal(role="Different plan")], specialist, task_store=store))
        self.assertEqual(original["results"], replayed["results"])
        specialist.assert_called_once()
        store.register_tasks.assert_called_once()
        store.complete_task.assert_called_once()

    def test_resume_blocks_revoked_tool_and_uncertain_claim(self):
        store = Mock()
        store.load_tasks.return_value = []
        store.claim_task.side_effect = TaskUnavailable("task needs reconciliation")
        specialist = Mock()
        with self.assertRaises(TaskUnavailable):
            self.invoke(self.build([proposal(tool_names=["get_baseline"], max_tool_calls=1)], specialist,
                                   task_store=store))
        specialist.assert_not_called()
        store.complete_task.assert_not_called()

        store.load_tasks.return_value = store.register_tasks.call_args.args[2]
        store.claim_task.reset_mock()
        with self.assertRaisesRegex(ValueError, "tool that is unavailable"):
            self.invoke(self.build([], specialist, task_store=store, allowed_tools=frozenset()))
        store.claim_task.assert_not_called()

    def test_langchain_adapter_uses_structured_outputs_and_token_caps(self):
        principal = Mock()
        specialist = Mock()

        def principal_result(messages, *, max_tokens):
            self.assertEqual(max_tokens, 2400)
            self.assertIn("Improve retrieval", messages[-1].content)
            return ResearchPlan.model_validate({"specialists": [proposal()]})

        def specialist_result(messages, *, max_tokens):
            self.assertEqual(max_tokens, 120)
            self.assertIn('"baseline": null', messages[-1].content)
            return SpecialistFinding(summary="One hypothesis")

        principal.with_structured_output.return_value = RunnableLambda(principal_result)
        specialist.with_structured_output.return_value = RunnableLambda(specialist_result)
        models = LangChainResearchModels(principal, {"test-model": specialist})
        graph = build_research_graph(
            scope=ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2), campaign_id=UUID(int=3)),
            run_id=UUID(int=40), objective="Improve retrieval", specialist_max_tokens=120,
            baseline=BaselineEvidence(recall_at_10=0.5, mrr_at_10=0.5, question_count=2),
            plan_research=models.plan, run_specialist=models.run_specialist,
            model_profiles={"research": "test-model"}, allowed_tools=frozenset(),
        )
        result = self.invoke(graph)["results"]
        self.assertEqual([row["summary"] for row in result.values()], ["One hypothesis"])

    def test_smoke_returns_a_proposal_with_no_scores(self):
        smoke = run_research_smoke()
        self.assertEqual(smoke["mode"], "deterministic_research_smoke")
        self.assertEqual(len(smoke["results"]), 2)
        self.assertEqual(sum(row["proposed_config"] is not None for row in smoke["results"].values()), 1)
        self.assertTrue(all("metrics" not in row for row in smoke["results"].values()))
