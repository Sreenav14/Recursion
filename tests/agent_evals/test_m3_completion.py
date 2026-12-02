"""M3 completion: in-memory store semantics, budget reservations, checkpointing, replay safety."""

import unittest
from unittest.mock import Mock
from uuid import UUID

from langsmith import tracing_context

from research.agents.contracts import BaselineEvidence, ResearchPlan, ResearchScope, SpecialistFinding
from research.agents.factory import BudgetExceeded, check_plan_budget, create_tasks
from research.agents.memory_store import InMemoryResearchTasks
from research.agents.store import TaskUnavailable
from research.orchestration.checkpoints import thread_config
from research.orchestration.research import build_research_graph

SCOPE = ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2), campaign_id=UUID(int=3))
RUN_ID = UUID(int=40)
BASELINE = BaselineEvidence(recall_at_10=0.5, mrr_at_10=0.5, question_count=2)
PROFILES = {"research": "test-model"}
TOOLS = frozenset({"get_baseline"})


def proposal(**overrides):
    return {
        "role": "Retrieval specialist", "objective": "Test a retrieval configuration",
        "model_profile": "research", "max_output_tokens": 120, **overrides,
    }


def make_tasks(*spec_dicts, run_id=RUN_ID):
    plan = ResearchPlan.model_validate({"specialists": list(spec_dicts)})
    return create_tasks(plan, SCOPE, run_id, PROFILES, TOOLS, 240)


def build_graph(specialists, run_specialist, **kwargs):
    return build_research_graph(
        scope=SCOPE, run_id=RUN_ID, objective="Improve retrieval", baseline=BASELINE,
        plan_research=lambda *_: {"specialists": specialists}, run_specialist=run_specialist,
        model_profiles=PROFILES, allowed_tools=TOOLS, specialist_max_tokens=240, **kwargs,
    )


def invoke(graph, config=None):
    with tracing_context(enabled=False):
        return graph.invoke({"results": {}}, config or {**thread_config(RUN_ID), "max_concurrency": 3})


class InMemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryResearchTasks()
        self.tasks = make_tasks(proposal(), proposal(role="Ranking analyst"))
        self.store.register_tasks(SCOPE, RUN_ID, self.tasks)

    def test_register_and_load_round_trip(self):
        self.assertEqual(self.store.load_tasks(SCOPE, RUN_ID), self.tasks)
        self.assertEqual(self.store.load_tasks(SCOPE, UUID(int=99)), [])

    def test_register_same_plan_is_idempotent_and_different_plan_rejected(self):
        self.store.register_tasks(SCOPE, RUN_ID, self.tasks)
        with self.assertRaisesRegex(ValueError, "different accepted plan"):
            self.store.register_tasks(SCOPE, RUN_ID, make_tasks(proposal(role="Other")))

    def test_claim_once_then_completed_result_is_reused(self):
        task = self.tasks[0]
        self.assertIsNone(self.store.claim_task(task))
        with self.assertRaises(TaskUnavailable):
            self.store.claim_task(task)
        finding = SpecialistFinding(summary="Done once")
        self.store.complete_task(task, finding)
        self.assertEqual(self.store.claim_task(task), finding)
        with self.assertRaises(TaskUnavailable):
            self.store.complete_task(task, finding)

    def test_claim_rejects_unregistered_or_altered_task(self):
        stranger = make_tasks(proposal(), run_id=UUID(int=41))[0]
        with self.assertRaises(TaskUnavailable):
            self.store.claim_task(stranger)
        altered = self.tasks[0].model_copy(update={"model_id": "other-model"})
        with self.assertRaises(TaskUnavailable):
            self.store.claim_task(altered)

    def test_interrupted_task_stays_blocked_until_reconciled(self):
        task = self.tasks[0]
        self.assertIsNone(self.store.claim_task(task))  # claimed, then "interrupted"
        with self.assertRaises(TaskUnavailable):
            self.store.claim_task(task)
        self.store.reconcile_task(task, retry=True)
        self.assertIsNone(self.store.claim_task(task))
        self.store.reconcile_task(task, retry=False)
        with self.assertRaises(TaskUnavailable):
            self.store.claim_task(task)
        with self.assertRaises(TaskUnavailable):
            self.store.reconcile_task(task, retry=True)


class BudgetReservationTests(unittest.TestCase):
    def test_check_plan_budget_accounts_for_reservations(self):
        specs = ResearchPlan.model_validate({"specialists": [proposal(), proposal()]}).specialists
        check_plan_budget(specs, plan_token_budget=240)
        with self.assertRaises(BudgetExceeded):
            check_plan_budget(specs, plan_token_budget=240, reserved_tokens=1)
        tool_specs = ResearchPlan.model_validate({"specialists": [
            proposal(tool_names=["get_baseline"], max_tool_calls=1),
            proposal(tool_names=["get_baseline"], max_tool_calls=1),
        ]}).specialists
        with self.assertRaises(BudgetExceeded):
            check_plan_budget(tool_specs, plan_token_budget=240, max_tool_calls=1)
        # BudgetExceeded stays a ValueError so existing denial handling applies.
        self.assertTrue(issubclass(BudgetExceeded, ValueError))

    def test_graph_denies_plan_that_only_fits_without_reservation(self):
        specialist = Mock(return_value={"summary": "should not run"})
        specialists = [proposal(), proposal(role="Ranking analyst")]
        self.assertEqual(len(invoke(build_graph(specialists, specialist))["results"]), 2)
        specialist.reset_mock()
        with self.assertRaises(BudgetExceeded):
            invoke(build_graph(specialists, specialist, reserved_tokens=1))
        specialist.assert_not_called()

    def test_graph_denies_plan_over_tool_call_budget(self):
        specialist = Mock(return_value={"summary": "should not run"})
        specialists = [proposal(tool_names=["get_baseline"], max_tool_calls=1),
                       proposal(role="Ranking analyst", tool_names=["get_baseline"], max_tool_calls=1)]
        with self.assertRaises(BudgetExceeded):
            invoke(build_graph(specialists, specialist, max_tool_calls=1))
        specialist.assert_not_called()


class CheckpointTests(unittest.TestCase):
    def test_default_checkpointer_persists_final_state_per_run(self):
        graph = build_graph([proposal()], Mock(return_value={"summary": "Checkpointed"}))
        result = invoke(graph)
        state = graph.get_state(thread_config(RUN_ID))
        self.assertEqual(state.values["results"], result["results"])
        self.assertEqual(state.next, ())

    def test_resume_after_specialist_failure_does_not_replan(self):
        calls = {"plan": 0, "specialist": 0}

        def plan_research(*_):
            calls["plan"] += 1
            return {"specialists": [proposal()]}

        def run_specialist(task, baseline):
            calls["specialist"] += 1
            if calls["specialist"] == 1:
                raise RuntimeError("specialist interrupted")
            return {"summary": "Recovered"}

        graph = build_research_graph(
            scope=SCOPE, run_id=RUN_ID, objective="Improve retrieval", baseline=BASELINE,
            plan_research=plan_research, run_specialist=run_specialist,
            model_profiles=PROFILES, allowed_tools=TOOLS, specialist_max_tokens=240,
        )
        config = thread_config(RUN_ID)
        with tracing_context(enabled=False):
            with self.assertRaises(RuntimeError):
                graph.invoke({"results": {}}, config)
            result = graph.invoke(None, config)
        self.assertEqual([row["summary"] for row in result["results"].values()], ["Recovered"])
        self.assertEqual(calls["plan"], 1)
        self.assertEqual(calls["specialist"], 2)


class GraphReplaySafetyTests(unittest.TestCase):
    def test_same_plan_twice_through_graph_with_store_runs_specialists_once(self):
        store = InMemoryResearchTasks()
        specialist = Mock(side_effect=lambda task, baseline: {"summary": task.spec.role})
        specialists = [proposal(), proposal(role="Ranking analyst")]

        first = invoke(build_graph(specialists, specialist, task_store=store))
        # A fresh graph (new checkpointer) over the same store simulates a restart:
        # the persisted plan wins over a different new proposal, completed
        # findings are reused, and no specialist runs again.
        second = invoke(build_graph([proposal(role="Different plan")], specialist, task_store=store))

        self.assertEqual(first["results"], second["results"])
        self.assertEqual(specialist.call_count, 2)
        self.assertEqual(len(second["results"]), 2)


if __name__ == "__main__":
    unittest.main()
