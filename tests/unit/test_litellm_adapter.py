"""Phase 1 LiteLLM adapter tests: fake completion only, no network,
no real litellm package required."""

import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from uuid import UUID

from research.agents.contracts import (
    BaselineEvidence, ResearchPlan, ResearchScope, SpecialistFinding,
)
from research.agents.factory import create_tasks
from research.intelligence.litellm_adapter import (
    LiteLLMConfigurationError, LiteLLMModelConfig, LiteLLMRateLimitError,
    LiteLLMRequestError, LiteLLMResearchModels, LiteLLMUncertainError,
    ProviderModelMismatch,
)
from research.intelligence.usage import UsageLedger

BASELINE = BaselineEvidence(recall_at_10=0.667, mrr_at_10=0.667, question_count=3)
SCOPE = ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2), campaign_id=UUID(int=3))
LOGICAL_MODEL = "logical-model"
PLAN_JSON = json.dumps({"specialists": [{
    "role": "R", "objective": "Do it", "model_profile": "research", "max_output_tokens": 100}]})
FINDING_JSON = json.dumps({"summary": "Found something"})

CONFIG = LiteLLMModelConfig(
    route_id="route-1", model="openai/gpt-4o-mini", logical_model_id=LOGICAL_MODEL,
    api_key_env="LITELLM_TEST_KEY", api_base_env="LITELLM_TEST_BASE")
ENVIRON = {"LITELLM_TEST_KEY": "test-key", "LITELLM_TEST_BASE": "https://example.invalid/v1"}


def make_task(model_id=LOGICAL_MODEL):
    plan = ResearchPlan.model_validate({"specialists": [{
        "role": "Retrieval specialist", "objective": "Test a retrieval configuration",
        "model_profile": "research", "max_output_tokens": 120}]})
    return create_tasks(plan, SCOPE, UUID(int=40), {"research": model_id}, frozenset(), 240)[0]


def object_response(content, *, usage="default", cost=0.0012345, model="gpt-4o-mini",
                    request_id="req-1"):
    if usage == "default":
        usage = SimpleNamespace(
            prompt_tokens=11, completion_tokens=7,
            prompt_tokens_details=SimpleNamespace(cached_tokens=3),
            completion_tokens_details=SimpleNamespace(reasoning_tokens=2))
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=usage, model=model, id=request_id, _hidden_params={"response_cost": cost})


def dict_response(content, *, cost=None):
    return {
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 4,
                  "cached_prompt_tokens": 1, "reasoning_tokens": 1},
        "model": "gpt-4o-mini", "id": "req-dict",
        "_hidden_params": {"response_cost": cost},
    }


class FakeCompletion:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


def make_models(completion, config=CONFIG, **kwargs):
    return LiteLLMResearchModels(config, completion_fn=completion, environ=ENVIRON, **kwargs)


def named_error(name, message="boom", **attrs):
    error = type(name, (Exception,), {})(message)
    for key, value in attrs.items():
        setattr(error, key, value)
    return error


class ConfigTests(unittest.TestCase):
    def test_accepted_models_include_configured_bare_and_extras(self):
        self.assertEqual(CONFIG.accepted_models(), frozenset({"openai/gpt-4o-mini", "gpt-4o-mini"}))
        config = LiteLLMModelConfig(route_id="r", model="openai/gpt-4o-mini",
                                    logical_model_id="m",
                                    accepted_response_models=("gpt-4o-mini-2024-07-18",))
        self.assertIn("gpt-4o-mini-2024-07-18", config.accepted_models())
        no_prefix = LiteLLMModelConfig(route_id="r", model="local-model", logical_model_id="m")
        self.assertEqual(no_prefix.accepted_models(), frozenset({"local-model"}))

    def test_blank_fields_and_bad_timeout_are_configuration_errors(self):
        for kwargs in ({"route_id": " "}, {"model": ""}, {"logical_model_id": ""},
                       {"timeout_seconds": 0}):
            with self.subTest(kwargs=kwargs):
                base = {"route_id": "r", "model": "openai/x", "logical_model_id": "m"}
                with self.assertRaises(LiteLLMConfigurationError):
                    LiteLLMModelConfig(**{**base, **kwargs})


class SuccessTests(unittest.TestCase):
    def test_explicit_output_cap_reaches_provider(self):
        completion = FakeCompletion(object_response(PLAN_JSON))
        make_models(completion).plan_with_usage("Improve retrieval", BASELINE, max_output_tokens=300)
        self.assertEqual(completion.calls[0]["max_tokens"], 300)

    def test_plan_object_response_records_full_usage_and_cost(self):
        completion = FakeCompletion(object_response(PLAN_JSON))
        models = make_models(completion)
        outcome = models.plan_with_usage("Improve retrieval", BASELINE)
        self.assertEqual(outcome.result.specialists[0].role, "R")
        usage = outcome.usage
        self.assertEqual((usage.kind, usage.model_id, usage.route_id), ("plan", LOGICAL_MODEL, "route-1"))
        self.assertEqual((usage.prompt_tokens, usage.completion_tokens, usage.total_tokens), (11, 7, 18))
        self.assertEqual(usage.source, "provider")
        self.assertEqual(usage.provider_request_id, "req-1")
        self.assertEqual(usage.reported_model, "gpt-4o-mini")  # bare model accepted by default
        self.assertEqual((usage.cached_prompt_tokens, usage.reasoning_tokens), (3, 2))
        self.assertIsNone(usage.provider_charge_micros)
        self.assertEqual(usage.litellm_cost_micros, 1235)
        self.assertEqual(models.plan("Improve retrieval", BASELINE).specialists[0].role, "R")

    def test_completion_call_shape_and_resolved_secrets(self):
        completion = FakeCompletion(object_response(PLAN_JSON))
        make_models(completion).plan("Improve retrieval", BASELINE)
        self.assertEqual(len(completion.calls), 1)
        call = completion.calls[0]
        self.assertEqual(call["model"], "openai/gpt-4o-mini")
        self.assertIs(call["response_format"], ResearchPlan)
        self.assertEqual(call["num_retries"], 0)
        self.assertEqual(call["fallbacks"], [])
        self.assertIs(call["caching"], False)
        self.assertIs(call["no-log"], True)
        self.assertIs(call["drop_params"], False)
        self.assertEqual(call["temperature"], 0.0)
        self.assertEqual(call["max_tokens"], 2400)
        self.assertEqual(call["timeout"], 60.0)
        self.assertEqual(call["api_key"], "test-key")
        self.assertEqual(call["api_base"], "https://example.invalid/v1")
        self.assertEqual([m["role"] for m in call["messages"]], ["system", "user"])

    def test_no_key_env_means_no_key_or_base_kwargs(self):
        config = LiteLLMModelConfig(route_id="r", model="openai/gpt-4o-mini",
                                    logical_model_id=LOGICAL_MODEL)
        completion = FakeCompletion(object_response(PLAN_JSON))
        LiteLLMResearchModels(config, completion_fn=completion, environ={}).plan(
            "Improve retrieval", BASELINE)
        self.assertNotIn("api_key", completion.calls[0])
        self.assertNotIn("api_base", completion.calls[0])

    def test_specialist_dict_response(self):
        completion = FakeCompletion(dict_response(FINDING_JSON, cost=0.0))
        models = make_models(completion)
        outcome = models.run_specialist_with_usage(make_task(), None)
        self.assertEqual(outcome.result, SpecialistFinding(summary="Found something"))
        self.assertEqual(outcome.usage.kind, "specialist")
        self.assertIsNone(outcome.usage.provider_charge_micros)
        self.assertEqual(outcome.usage.litellm_cost_micros, 0)
        self.assertEqual(outcome.usage.provider_request_id, "req-dict")
        self.assertEqual((outcome.usage.cached_prompt_tokens, outcome.usage.reasoning_tokens), (1, 1))
        call = completion.calls[0]
        self.assertIs(call["response_format"], SpecialistFinding)
        self.assertEqual(call["max_tokens"], 120)  # the task's own cap

    def test_missing_provider_usage_falls_back_to_estimates(self):
        response = object_response(FINDING_JSON, usage=None, cost=None)
        outcome = make_models(FakeCompletion(response)).run_specialist_with_usage(make_task(), BASELINE)
        self.assertEqual(outcome.usage.source, "estimate")
        self.assertIsNone(outcome.usage.provider_charge_micros)
        self.assertGreater(outcome.usage.prompt_tokens, 0)
        self.assertGreater(outcome.usage.completion_tokens, 0)

    def test_partial_usage_preserves_reported_counts_and_estimates_the_missing_count(self):
        response = object_response(SpecialistFinding(summary="Found something"),
                                   usage={"input_tokens": 21, "output_tokens": None,
                                          "reasoning_tokens": -1, "cost": 0.001})
        outcome = make_models(FakeCompletion(response)).run_specialist_with_usage(make_task(), None)
        self.assertEqual(outcome.usage.source, "estimate")
        self.assertEqual(outcome.usage.prompt_tokens, 21)
        self.assertGreater(outcome.usage.completion_tokens, 0)
        self.assertEqual(outcome.usage.reasoning_tokens, 0)
        self.assertEqual(outcome.usage.provider_charge_micros, 1000)

    def test_alternate_output_modes_send_schema_and_validate_locally(self):
        for mode in ("json", "prompt"):
            with self.subTest(mode=mode):
                completion = FakeCompletion(object_response(PLAN_JSON))
                config = replace(CONFIG, structured_output=mode, temperature=None)
                models = make_models(completion, config, supports_schema_fn=lambda _: False)
                self.assertEqual(models.plan("Improve retrieval", BASELINE).specialists[0].role, "R")
                call, = completion.calls
                self.assertIn('"specialists"', call["messages"][0]["content"])
                self.assertNotIn("temperature", call)
                if mode == "json":
                    self.assertEqual(call["response_format"], {"type": "json_object"})
                else:
                    self.assertNotIn("response_format", call)
                completion.response = object_response('{"specialists":"private-response-text"}')
                with self.assertRaises(LiteLLMRequestError) as caught:
                    models.plan("Improve retrieval", BASELINE)
                self.assertNotIn("private-response-text", str(caught.exception))


class GuardTests(unittest.TestCase):
    def test_specialist_model_mismatch_never_dispatches(self):
        completion = FakeCompletion(object_response(FINDING_JSON))
        with self.assertRaises(LiteLLMConfigurationError):
            make_models(completion).run_specialist(make_task(model_id="other-model"), None)
        self.assertEqual(completion.calls, [])

    def test_missing_api_key_never_dispatches(self):
        completion = FakeCompletion(object_response(PLAN_JSON))
        models = LiteLLMResearchModels(CONFIG, completion_fn=completion, environ={})
        with self.assertRaisesRegex(LiteLLMConfigurationError, "LITELLM_TEST_KEY"):
            models.plan("Improve retrieval", BASELINE)
        self.assertEqual(completion.calls, [])

    def test_unsupported_schema_probe_never_dispatches(self):
        completion = FakeCompletion(object_response(PLAN_JSON))
        models = make_models(completion, supports_schema_fn=lambda model: False)
        with self.assertRaises(LiteLLMConfigurationError):
            models.plan("Improve retrieval", BASELINE)
        self.assertEqual(completion.calls, [])

    def test_supported_schema_probe_allows_dispatch(self):
        completion = FakeCompletion(object_response(PLAN_JSON))
        models = make_models(completion, supports_schema_fn=lambda model: model == CONFIG.model)
        models.plan("Improve retrieval", BASELINE)
        self.assertEqual(len(completion.calls), 1)


class OutputRejectionTests(unittest.TestCase):
    def test_truncated_or_filtered_response_is_rejected_even_if_it_parses(self):
        for reason in ("length", "content_filter"):
            with self.subTest(reason=reason):
                response = object_response(FINDING_JSON)
                response.choices[0].finish_reason = reason
                models = make_models(FakeCompletion(response))
                with self.assertRaisesRegex(LiteLLMRequestError, "truncated or filtered"):
                    models.run_specialist(make_task(), None)
                self.assertEqual(models.ledger.total_tokens, 18)

    def test_invalid_json_is_rejected_after_usage_is_recorded(self):
        response = object_response("sensitive-invalid-json")
        response.choices[0].finish_reason = "stop"
        models = make_models(FakeCompletion(response))
        with self.assertRaises(LiteLLMRequestError) as caught:
            models.plan("Improve retrieval", BASELINE)
        self.assertEqual(caught.exception.reason, "invalid_json")
        self.assertEqual(str(caught.exception), "provider content is not valid JSON")
        self.assertIsNone(caught.exception.__context__)
        self.assertIsNone(caught.exception.__cause__)
        self.assertEqual(caught.exception.json_diagnostic, {
            "category": "json_syntax", "position": 0, "line": 1, "column": 1,
            "structured_output": "schema", "finish_reason": "stop",
        })
        self.assertEqual(len(models.ledger.records), 1)
        self.assertEqual(models.ledger.records[0].prompt_tokens, 11)

    def test_schema_invalid_output_is_rejected_after_usage_is_recorded(self):
        bad = json.dumps({"summary": "ok", "proposed_config": "shell"})
        models = make_models(FakeCompletion(object_response(bad)))
        with self.assertRaises(LiteLLMRequestError):
            models.run_specialist(make_task(), None)
        self.assertEqual(len(models.ledger.records), 1)

    def test_empty_and_tool_call_outputs_are_rejected_after_usage(self):
        for content, extra in (("", {}), (None, {"tool_calls": [{"id": "t1"}]})):
            with self.subTest(extra=extra):
                message = SimpleNamespace(content=content, **extra)
                response = object_response(content)
                response.choices = [SimpleNamespace(message=message)]
                models = make_models(FakeCompletion(response))
                with self.assertRaises(LiteLLMRequestError):
                    models.run_specialist(make_task(), None)
                self.assertEqual(len(models.ledger.records), 1)

    def test_reported_model_mismatch_raises_after_usage_is_recorded(self):
        response = object_response(FINDING_JSON, model="gpt-4o")
        models = make_models(FakeCompletion(response))
        with self.assertRaises(ProviderModelMismatch):
            models.run_specialist(make_task(), None)
        self.assertEqual(len(models.ledger.records), 1)
        self.assertEqual(models.ledger.records[0].reported_model, "gpt-4o")

    def test_extra_accepted_model_is_allowed(self):
        config = LiteLLMModelConfig(
            route_id="route-1", model="openai/gpt-4o-mini", logical_model_id=LOGICAL_MODEL,
            api_key_env="LITELLM_TEST_KEY",
            accepted_response_models=("gpt-4o-mini-2024-07-18",))
        response = object_response(FINDING_JSON, model="gpt-4o-mini-2024-07-18")
        outcome = make_models(FakeCompletion(response), config=config).run_specialist_with_usage(
            make_task(), None)
        self.assertEqual(outcome.usage.reported_model, "gpt-4o-mini-2024-07-18")

    def test_invalid_provider_cost_is_rejected(self):
        # The call is rejected, but the billable response's token usage is
        # NOT discarded (audit regression): the record is preserved with
        # the charge unknown, so quota settles from the real tokens.
        for cost in (-1.0, float("nan"), float("inf"), "not-a-number"):
            with self.subTest(cost=cost):
                models = make_models(FakeCompletion(object_response(FINDING_JSON, cost=cost)))
                with self.assertRaises(LiteLLMRequestError):
                    models.run_specialist(make_task(), None)
                self.assertEqual(len(models.ledger.records), 1)
                self.assertIsNone(models.ledger.records[0].provider_charge_micros)
                self.assertEqual(
                    (models.ledger.records[0].prompt_tokens,
                     models.ledger.records[0].completion_tokens), (11, 7))


class ErrorMappingTests(unittest.TestCase):
    def dispatch_error(self, error):
        models = make_models(FakeCompletion(error=error))
        with self.assertRaises(Exception) as caught:
            models.plan("Improve retrieval", BASELINE)
        return caught.exception

    def test_rate_limit_with_retry_after_seconds(self):
        error = named_error("RateLimitError", "slow down",
                            response=SimpleNamespace(headers={"Retry-After": "12"}))
        mapped = self.dispatch_error(error)
        self.assertIsInstance(mapped, LiteLLMRateLimitError)
        self.assertEqual(mapped.retry_after_seconds, 12.0)
        self.assertIsNone(mapped.cooldown_until)

    def test_rate_limit_with_retry_after_http_date(self):
        until = datetime.now(timezone.utc) + timedelta(seconds=90)
        error = named_error("RateLimitError", "slow down", status_code=429,
                            response=SimpleNamespace(headers={"Retry-After": format_datetime(until)}))
        mapped = self.dispatch_error(error)
        self.assertIsInstance(mapped, LiteLLMRateLimitError)
        self.assertIsNotNone(mapped.cooldown_until)
        self.assertGreater(mapped.retry_after_seconds, 0)

    def test_status_429_without_headers_still_maps_to_rate_limit(self):
        mapped = self.dispatch_error(named_error("APIError", "limited", status_code=429))
        self.assertIsInstance(mapped, LiteLLMRateLimitError)
        self.assertIsNone(mapped.retry_after_seconds)

    def test_auth_and_not_found_are_configuration_errors(self):
        for error in (named_error("AuthenticationError"),
                      named_error("PermissionDeniedError", status_code=403),
                      named_error("NotFoundError", status_code=404)):
            with self.subTest(error=type(error).__name__):
                self.assertIsInstance(self.dispatch_error(error), LiteLLMConfigurationError)

    def test_bad_request_family_is_request_error(self):
        for error in (named_error("BadRequestError", status_code=400),
                      named_error("UnsupportedParamsError"),
                      named_error("ContextWindowExceededError"),
                      named_error("ContentPolicyViolationError")):
            with self.subTest(error=type(error).__name__):
                mapped = self.dispatch_error(error)
                self.assertIsInstance(mapped, LiteLLMRequestError)
                self.assertNotIsInstance(mapped, LiteLLMRateLimitError)

    def test_timeout_connection_and_unknown_are_uncertain(self):
        for error in (named_error("APITimeoutError"),
                      named_error("APIConnectionError"),
                      named_error("SomethingWeirdError")):
            with self.subTest(error=type(error).__name__):
                self.assertIsInstance(self.dispatch_error(error), LiteLLMUncertainError)

    def test_error_dispatch_happens_exactly_once(self):
        completion = FakeCompletion(error=named_error("APITimeoutError"))
        with self.assertRaises(LiteLLMUncertainError):
            make_models(completion).plan("Improve retrieval", BASELINE)
        self.assertEqual(len(completion.calls), 1)


class LazyExportTests(unittest.TestCase):
    def test_package_level_lazy_exports(self):
        import research.intelligence as intelligence

        self.assertIs(intelligence.LiteLLMResearchModels, LiteLLMResearchModels)
        self.assertIs(intelligence.LiteLLMModelConfig, LiteLLMModelConfig)
        self.assertIs(intelligence.ProviderModelMismatch, ProviderModelMismatch)
        ledger = UsageLedger()
        record = ledger.record("plan", "m", 1, 1, "estimate", route_id="r")
        self.assertEqual(record.route_id, "r")


class UsageRecordingRegressionTests(unittest.TestCase):
    """Audit regression: an unreadable provider cost must not discard
    the token usage of a billable response."""

    def test_unreadable_cost_records_usage_then_raises(self):
        completion = FakeCompletion(object_response(PLAN_JSON, cost=-1))
        models = make_models(completion)
        with self.assertRaises(LiteLLMRequestError):
            models.plan_with_usage("Improve retrieval", BASELINE)
        self.assertEqual(len(models.ledger.records), 1)
        record = models.ledger.records[0]
        self.assertIsNone(record.provider_charge_micros)
        self.assertEqual((record.prompt_tokens, record.completion_tokens), (11, 7))
        self.assertEqual(record.route_id, "route-1")


if __name__ == "__main__":
    unittest.main()
