import itertools
import unittest
from unittest.mock import Mock
from uuid import UUID

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from research.agents.contracts import (
    BaselineEvidence, ResearchPlan, ResearchScope, SpecialistFinding, TaskSpec,
)
from research.agents.factory import create_tasks
from langchain_core.messages import HumanMessage, SystemMessage

from research.intelligence.langchain import (
    FakeResearchModels, LangChainResearchModels, ModelConfig, ModelConfigurationError,
    _plan_messages, _specialist_messages, tracing_enabled,
)
from research.intelligence.prompts import plan_messages, specialist_messages
from research.intelligence.usage import UsageCallbackHandler, UsageLedger, estimate_tokens
from research.orchestration.research import build_research_graph

BASELINE = BaselineEvidence(recall_at_10=0.667, mrr_at_10=0.667, question_count=3)
SCOPE = ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2), campaign_id=UUID(int=3))


def make_task(role="Retrieval specialist", **spec_overrides):
    spec = {
        "role": role, "objective": "Test a retrieval configuration",
        "model_profile": "research", "max_output_tokens": 120, **spec_overrides,
    }
    plan = ResearchPlan.model_validate({"specialists": [spec]})
    return create_tasks(plan, SCOPE, UUID(int=40), {"research": "test-model"}, frozenset(), 240)[0]


def structured_model(return_value):
    model = Mock()
    model.with_structured_output.return_value = RunnableLambda(lambda messages, **_: return_value)
    return model


class FakeModelTests(unittest.TestCase):
    def test_fake_plan_and_findings_are_deterministic(self):
        models = FakeResearchModels()
        self.assertEqual(models.plan("Improve retrieval", BASELINE),
                         models.plan("Improve retrieval", BASELINE))
        task = make_task()
        self.assertEqual(models.run_specialist(task, None), models.run_specialist(task, None))
        self.assertEqual(models.run_specialist(task, BASELINE), models.run_specialist(task, BASELINE))

    def test_fake_default_outputs_mirror_the_smoke_shape(self):
        models = FakeResearchModels()
        plan = models.plan("Improve retrieval", BASELINE)
        self.assertEqual([spec.role for spec in plan.specialists],
                         ["Baseline analyst", "Retrieval specialist"])
        self.assertEqual(plan.specialists[0].objective, "Improve retrieval")
        with_baseline = models.run_specialist(make_task(), BASELINE)
        self.assertIn("0.667", with_baseline.summary)
        self.assertIsNone(with_baseline.proposed_config)
        without = models.run_specialist(make_task(), None)
        self.assertEqual(without.proposed_config, "bm25_length_normalization")

    def test_fake_outputs_are_controllable(self):
        plan = {"specialists": [{"role": "Only", "objective": "One thing",
                                 "model_profile": "reasoning", "max_output_tokens": 50}]}
        models = FakeResearchModels(
            plan=plan, findings={"Retrieval specialist": {"summary": "By role"}})
        self.assertEqual(models.plan("ignored", BASELINE).specialists[0].role, "Only")
        self.assertEqual(models.run_specialist(make_task(), None).summary, "By role")
        single = FakeResearchModels(findings={"summary": "For everyone"})
        self.assertEqual(single.run_specialist(make_task(role="Other"), None).summary, "For everyone")

    def test_fake_rejects_invalid_controlled_outputs(self):
        with self.assertRaises(ValidationError):
            FakeResearchModels(plan={"specialists": [{"role": "X"}]})
        with self.assertRaises(ValidationError):
            FakeResearchModels(findings={"summary": "ok", "proposed_config": "shell"})

    def test_fake_drops_into_the_research_graph(self):
        models = FakeResearchModels()
        graph = build_research_graph(
            scope=SCOPE, run_id=UUID(int=40), objective="Improve retrieval", baseline=BASELINE,
            plan_research=models.plan, run_specialist=models.run_specialist,
            model_profiles={"research": "fake"}, allowed_tools=frozenset({"get_baseline"}),
            specialist_max_tokens=320, checkpointer=InMemorySaver())
        result = graph.invoke({"results": {}}, {"configurable": {"thread_id": "fake-test"}})["results"]
        self.assertEqual(len(result), 2)
        self.assertEqual(sum(row["proposed_config"] is not None for row in result.values()), 1)
        self.assertEqual(models.ledger.total_tokens, sum(
            entry.total_tokens for entry in models.ledger.records))
        self.assertEqual([entry.kind for entry in models.ledger.records],
                         ["plan", "specialist", "specialist"])


class LangChainAdapterTests(unittest.TestCase):
    def test_valid_structured_output_is_returned_and_recorded(self):
        plan = {"specialists": [{"role": "R", "objective": "Do it",
                                 "model_profile": "research", "max_output_tokens": 100}]}
        models = LangChainResearchModels(structured_model(plan),
                                         {"test-model": structured_model({"summary": "Found"})})
        outcome = models.plan_with_usage("Improve retrieval", BASELINE)
        self.assertEqual(outcome.result.specialists[0].role, "R")
        self.assertEqual(outcome.usage.kind, "plan")
        self.assertEqual(outcome.usage.source, "estimate")
        finding = models.run_specialist(make_task(), None)
        self.assertEqual(finding, SpecialistFinding(summary="Found"))
        self.assertEqual([entry.kind for entry in models.ledger.records], ["plan", "specialist"])

    def test_invalid_model_output_is_rejected_not_repaired(self):
        bad_plan = {"specialists": [{"role": "R", "objective": "Do it",
                                     "model_profile": "research", "max_output_tokens": 99999}]}
        models = LangChainResearchModels(structured_model(bad_plan), {})
        with self.assertRaises(ValidationError):
            models.plan("Improve retrieval", BASELINE)
        self.assertEqual(models.ledger.records, [])
        bad_finding = {"summary": "ok", "proposed_config": "shell"}
        models = LangChainResearchModels(structured_model({"specialists": []}),
                                         {"test-model": structured_model(bad_finding)})
        with self.assertRaises(ValidationError):
            models.run_specialist(make_task(), None)


class UsageTests(unittest.TestCase):
    def test_estimate_tokens_is_deterministic(self):
        self.assertEqual(estimate_tokens(""), 1)
        self.assertEqual(estimate_tokens("abcd"), 1)
        self.assertEqual(estimate_tokens("abcde"), 2)
        self.assertEqual(estimate_tokens("x" * 400), 100)

    def test_ledger_totals_and_by_model(self):
        ledger = UsageLedger()
        ledger.record("plan", "principal", 10, 5, "provider")
        ledger.record("specialist", "test-model", 3, 2, "estimate")
        ledger.record("specialist", "test-model", 1, 1, "estimate")
        self.assertEqual(ledger.total_prompt_tokens, 14)
        self.assertEqual(ledger.total_completion_tokens, 8)
        self.assertEqual(ledger.total_tokens, 22)
        self.assertEqual(ledger.totals_by_model(), {"principal": 15, "test-model": 7})

    def test_ledger_records_provider_call_evidence_without_double_counting(self):
        ledger = UsageLedger()
        record = ledger.record(
            "specialist", "test-model", 10, 5, "provider", provider_charge_micros=42,
            route_id="route-1", provider_request_id="req-1", reported_model="gpt-4o-mini",
            cached_prompt_tokens=3, reasoning_tokens=2)
        self.assertEqual(record.route_id, "route-1")
        self.assertEqual(record.provider_request_id, "req-1")
        self.assertEqual(record.reported_model, "gpt-4o-mini")
        self.assertEqual(record.cached_prompt_tokens, 3)
        self.assertEqual(record.reasoning_tokens, 2)
        # Detail counts are breakdowns of the totals, never additions.
        self.assertEqual(record.total_tokens, 15)
        self.assertEqual(ledger.total_tokens, 15)

    def test_ledger_rejects_negative_detail_counts(self):
        ledger = UsageLedger()
        with self.assertRaises(ValueError):
            ledger.record("plan", "m", 1, 1, "estimate", cached_prompt_tokens=-1)
        with self.assertRaises(ValueError):
            ledger.record("plan", "m", 1, 1, "estimate", reasoning_tokens=-1)
        self.assertEqual(ledger.records, [])

    def test_callback_handler_captures_provider_usage_metadata(self):
        handler = UsageCallbackHandler()
        model = GenericFakeChatModel(messages=itertools.cycle([AIMessage(
            content="hello", usage_metadata={"input_tokens": 3, "output_tokens": 1, "total_tokens": 4})]))
        model.invoke("hi", config={"callbacks": [handler]})
        self.assertEqual(handler.usage_metadata,
                         {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4})


class PromptParityTests(unittest.TestCase):
    """prompts.py is the single source of prompt text: the LangChain
    adapter's messages must carry exactly the provider-neutral dicts."""

    def test_plan_messages_match(self):
        dicts = plan_messages("Improve retrieval", BASELINE)
        messages = _plan_messages("Improve retrieval", BASELINE)
        self.assertEqual([d["role"] for d in dicts], ["system", "user"])
        self.assertIsInstance(messages[0], SystemMessage)
        self.assertIsInstance(messages[1], HumanMessage)
        self.assertEqual([m.content for m in messages], [d["content"] for d in dicts])

    def test_specialist_messages_match_with_and_without_baseline(self):
        task = make_task()
        for baseline in (BASELINE, None):
            with self.subTest(baseline=baseline is not None):
                dicts = specialist_messages(task, baseline)
                messages = _specialist_messages(task, baseline)
                self.assertEqual([d["role"] for d in dicts], ["system", "user"])
                self.assertEqual([m.content for m in messages],
                                 [d["content"] for d in dicts])


class ConfigTests(unittest.TestCase):
    def test_blank_provider_or_model_is_a_configuration_error(self):
        with self.assertRaises(ModelConfigurationError):
            ModelConfig(provider="", model="x")
        with self.assertRaises(ModelConfigurationError):
            ModelConfig(provider="openai", model=" ")

    def test_missing_api_key_env_is_a_clear_error(self):
        config = ModelConfig(provider="openai", model="gpt-test", api_key_env="RESEARCH_MISSING_KEY")
        with self.assertRaisesRegex(ModelConfigurationError, "RESEARCH_MISSING_KEY"):
            LangChainResearchModels.from_config(config, {}, environ={})

    def test_from_config_never_falls_back_when_provider_cannot_build(self):
        config = ModelConfig(provider="no-such-provider", model="no-such-model",
                             api_key_env="RESEARCH_TEST_KEY")
        with self.assertRaises(ModelConfigurationError):
            LangChainResearchModels.from_config(config, {}, environ={"RESEARCH_TEST_KEY": "secret"})


class TracingTests(unittest.TestCase):
    def test_tracing_is_off_by_default(self):
        self.assertFalse(tracing_enabled({}))
        self.assertFalse(tracing_enabled({"LANGSMITH_API_KEY": "key"}))
        self.assertFalse(tracing_enabled({"LANGCHAIN_TRACING_V2": "true"}))
        self.assertFalse(tracing_enabled(
            {"LANGCHAIN_TRACING_V2": "false", "LANGSMITH_API_KEY": "key"}))

    def test_tracing_requires_flag_and_key(self):
        self.assertTrue(tracing_enabled(
            {"LANGCHAIN_TRACING_V2": "true", "LANGSMITH_API_KEY": "key"}))
        self.assertTrue(tracing_enabled(
            {"LANGCHAIN_TRACING_V2": "true", "LANGCHAIN_API_KEY": "key"}))


if __name__ == "__main__":
    unittest.main()
