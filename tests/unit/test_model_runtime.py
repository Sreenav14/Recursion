"""Phase 2 model runtime: config validation, composition invariants and
the gateway-backed graph callables, all through fake completion calls."""

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from uuid import UUID, uuid4

from pydantic import ValidationError

from research.agents.contracts import (
    AgentSpec, BaselineEvidence, ResearchPlan, ResearchScope, SpecialistFinding, TaskSpec,
)
from research.cli import main as cli_main
from research.intelligence.gateway import (
    GatewayRequest, OperationUncertainError, PolicyDeniedError, ProviderDispatchError, QuotaExhausted,
    RouteIneligibleError, UnexpectedChargeError,
)
from research.intelligence.litellm_adapter import LiteLLMRateLimitError
from research.intelligence.model_runtime import (
    ModelRuntimeConfig, build_model_runtime, load_model_runtime_config,
)
from research.orchestration.objective_research import ObjectiveProposal

NOW = datetime(2026, 1, 15, tzinfo=timezone.utc)
KEY_ENV = "RECURSION_TEST_API_KEY"
ENV = {KEY_ENV: "test-key-value"}
PLAN_ROUTE = "test-plan-route"
SPECIALIST_ROUTE = "test-specialist-route"
LOGICAL_MODEL = "logical-model"

PLAN_JSON = json.dumps({"specialists": [{
    "role": "Retrieval specialist", "objective": "Propose one BM25 configuration to test.",
    "model_profile": "research", "tool_names": [], "max_tool_calls": 0,
    "max_output_tokens": 160,
}]})
FINDING_JSON = json.dumps({
    "summary": "Test whether BM25 length normalization improves candidate retrieval.",
    "proposed_config": "bm25_length_normalization",
})


class FakeCompletion:
    """A LiteLLM-shaped completion stub: structured JSON content chosen
    by the response_format contract, provider usage, zero cost."""

    def __init__(self, error: Exception | None = None):
        self.calls: list[dict] = []
        self.error = error

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        content = PLAN_JSON if kwargs["response_format"].__name__ == "ResearchPlan" else FINDING_JSON
        return SimpleNamespace(
            id="req-test-1", model=kwargs["model"],
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50),
            _hidden_params={"response_cost": 0.0})


def config_dict(*, spend_mode="free_only", plan_charge="verified_zero",
                tokens_limit=1_000_000, verified_at="2026-01-01T00:00:00Z",
                expires_at="2026-02-01T00:00:00Z",
                window_start="2026-01-01T00:00:00Z", window_end="2026-02-01T00:00:00Z"):
    def route(route_id, feature, charge):
        return {
            "route_id": route_id, "provider": "test-provider", "model": "provider/model-name",
            "feature": feature, "charge_class": charge, "rate_card_version": "test-2026-01",
            "capability_evidence_ref": "test://capability", "data_policy_ref": "test://policy",
            "verified_at": verified_at, "expires_at": expires_at,
            "adapter": {"logical_model_id": LOGICAL_MODEL, "api_key_env": KEY_ENV,
                        "api_base_env": None, "temperature": 0.0, "timeout_seconds": 60.0,
                        "accepted_response_models": []},
        }

    def rate(route_id, feature, charge):
        price = "0" if charge == "verified_zero" else "1000"
        return {
            "route_id": route_id, "provider": "test-provider", "model": "provider/model-name",
            "feature": feature, "charge_class": charge,
            "input_micros_per_1k_tokens": price, "output_micros_per_1k_tokens": price,
            "valid_from": "2026-01-01T00:00:00Z", "valid_to": None,
            "verified_at": "2026-01-01T00:00:00Z", "evidence_ref": "test://pricing",
            "data_policy_ref": "test://policy",
        }

    return {
        "version": 1, "spend_mode": spend_mode, "plan_route_id": PLAN_ROUTE,
        "model_profiles": {"research": LOGICAL_MODEL, "reasoning": LOGICAL_MODEL},
        "specialist_route_by_logical_model": {LOGICAL_MODEL: SPECIALIST_ROUTE},
        "routes": [route(PLAN_ROUTE, "plan", plan_charge),
                   route(SPECIALIST_ROUTE, "specialist", "verified_zero")],
        "rate_cards": [{"version": "test-2026-01", "currency": "USD",
                        "routes": [rate(PLAN_ROUTE, "plan", plan_charge),
                                   rate(SPECIALIST_ROUTE, "specialist", "verified_zero")]}],
        "quota_windows": [
            {"scope_key": "test-provider", "dimension": "requests", "limit": 100,
             "window_start": window_start, "window_end": window_end},
            {"scope_key": "test-provider", "dimension": "tokens", "limit": tokens_limit,
             "window_start": window_start, "window_end": window_end},
        ],
    }


def build(fake=None, environ=ENV, **config_kwargs):
    config = ModelRuntimeConfig.model_validate(config_dict(**config_kwargs))
    return build_model_runtime(config, environ=environ, now_fn=lambda: NOW,
                               completion_fn=fake if fake is not None else FakeCompletion())


def scope():
    return ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2),
                         campaign_id=UUID(int=3))


BASELINE = BaselineEvidence(recall_at_10=0.5, mrr_at_10=0.5, question_count=3)


class ConfigValidationTests(unittest.TestCase):
    def test_valid_config_builds_one_shared_ledger(self):
        runtime = build()
        self.assertIs(runtime.gateway.ledger, runtime.ledger)
        self.assertEqual(set(runtime.adapters), {PLAN_ROUTE, SPECIALIST_ROUTE})
        for adapter in runtime.adapters.values():
            self.assertIs(adapter.ledger, runtime.ledger)
        self.assertEqual(sorted(runtime.rate_cards), ["test-2026-01"])

    def test_unknown_field_rejected(self):
        raw = config_dict()
        raw["surprise"] = True
        with self.assertRaises(ValidationError):
            ModelRuntimeConfig.model_validate(raw)

    def test_route_card_mismatch_rejected(self):
        raw = config_dict()
        raw["rate_cards"][0]["routes"][1]["model"] = "provider/other-model"
        config = ModelRuntimeConfig.model_validate(raw)
        with self.assertRaisesRegex(ValueError, "mismatch"):
            build_model_runtime(config, environ=ENV, now_fn=lambda: NOW,
                                completion_fn=FakeCompletion())

    def test_duplicate_route_ids_rejected(self):
        raw = config_dict()
        raw["routes"].append(raw["routes"][0])
        config = ModelRuntimeConfig.model_validate(raw)
        with self.assertRaisesRegex(ValueError, "duplicate route_id"):
            build_model_runtime(config, environ=ENV, now_fn=lambda: NOW,
                                completion_fn=FakeCompletion())

    def test_naive_datetime_rejected(self):
        raw = config_dict()
        raw["quota_windows"][0]["window_start"] = "2026-01-01T00:00:00"
        with self.assertRaises(ValidationError):
            ModelRuntimeConfig.model_validate(raw)

    def test_quota_windows_must_cover_now(self):
        with self.assertRaisesRegex(ValueError, "quota window covers"):
            build(window_start="2026-03-01T00:00:00Z",
                  window_end="2026-04-01T00:00:00Z")

    def test_expired_evidence_rejected(self):
        with self.assertRaises(RouteIneligibleError):
            build(expires_at="2025-02-01T00:00:00Z", verified_at="2025-01-01T00:00:00Z")

    def test_missing_key_env_rejected_by_name(self):
        with self.assertRaisesRegex(ValueError, KEY_ENV):
            build(environ={})

    def test_selects_planner_and_specialist_from_environment(self):
        raw = config_dict()
        alt_model = "another-provider/model"
        for index, feature in enumerate(("plan", "specialist")):
            route = raw["routes"][index]
            route_id = f"alternate-{feature}"
            raw["routes"].append({
                **route, "route_id": route_id, "model": alt_model,
                "adapter": {**route["adapter"], "api_key_env": "ALTERNATE_PROVIDER_KEY",
                            "logical_model_id": "alternate-logical"},
            })
            rate = raw["rate_cards"][0]["routes"][index]
            raw["rate_cards"][0]["routes"].append({**rate, "route_id": route_id, "model": alt_model})
        config = ModelRuntimeConfig.model_validate(raw)
        fake = FakeCompletion()
        env = {
            "RECURSION_PLANNER_MODEL": alt_model,
            "RECURSION_RESEARCH_MODEL": alt_model,
            "RECURSION_REASONING_MODEL": alt_model,
            "ALTERNATE_PROVIDER_KEY": "fake",
        }
        runtime = build_model_runtime(config, environ=env, now_fn=lambda: NOW, completion_fn=fake)
        self.assertEqual(runtime.plan_route_id, "alternate-plan")
        self.assertEqual(set(runtime.adapters), {"alternate-plan", "alternate-specialist"})
        self.assertEqual(runtime.model_profiles, {"research": "alternate-logical",
                                                  "reasoning": "alternate-logical"})
        runtime.plan_callable(scope=scope(), run_id=uuid4())("Improve retrieval", BASELINE)
        self.assertEqual(fake.calls[0]["model"], alt_model)
        self.assertEqual(fake.calls[0]["api_key"], "fake")
        with self.assertRaisesRegex(ValueError, "approved plan route"):
            build_model_runtime(config, environ={**env, "RECURSION_PLANNER_MODEL": "arbitrary/model"},
                                now_fn=lambda: NOW)

    def test_missing_api_base_and_inactive_rate_fail_preflight(self):
        raw = config_dict()
        raw["routes"][0]["adapter"]["api_base_env"] = "MISSING_TEST_BASE"
        with self.assertRaisesRegex(ValueError, "MISSING_TEST_BASE"):
            build_model_runtime(ModelRuntimeConfig.model_validate(raw), environ=ENV, now_fn=lambda: NOW)
        raw["rate_cards"][0]["routes"][0]["valid_to"] = "2026-01-10T00:00:00Z"
        with self.assertRaisesRegex(ValueError, "not active"):
            build_model_runtime(ModelRuntimeConfig.model_validate(raw),
                                environ={**ENV, "MISSING_TEST_BASE": "https://test.invalid"},
                                now_fn=lambda: NOW)

    def test_profile_without_specialist_route_rejected(self):
        raw = config_dict()
        raw["model_profiles"]["reasoning"] = "unrouted-model"
        config = ModelRuntimeConfig.model_validate(raw)
        with self.assertRaisesRegex(ValueError, "no specialist route"):
            build_model_runtime(config, environ=ENV, now_fn=lambda: NOW,
                                completion_fn=FakeCompletion())

    def test_example_config_is_schema_valid_but_non_operational(self):
        path = Path(__file__).parents[2] / "config" / "model-runtime.example.json"
        config = load_model_runtime_config(path)  # schema parses
        with self.assertRaises(RouteIneligibleError):  # expired evidence fails closed
            build_model_runtime(config, environ={"EXAMPLE_PROVIDER_API_KEY": "x"},
                                now_fn=lambda: NOW, completion_fn=FakeCompletion())


class CallableTests(unittest.TestCase):
    def test_objective_plan_passes_the_typed_contract_and_replays_through_litellm(self):
        reply = {"title": "Scheduling study", "interpretation": "Compare policies for fair scheduling.",
                 "questions": ["Which policy avoids starvation?"], "success_criteria": ["Measure wait time"],
                 "specialists": [{"role": "Scheduling researcher", "question": "Compare fairness", "profile": "research"}]}
        completion = mock.Mock(side_effect=lambda **kwargs: SimpleNamespace(
            model=kwargs["model"], choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reply)))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50)))
        runtime = build(completion)
        request = GatewayRequest(kind="plan", structured_input='{"objective":"Compare scheduling policies"}',
                                 structured_contract=ObjectiveProposal, max_output_tokens=512)
        result = runtime.gateway.invoke(PLAN_ROUTE, request, scope=scope(), operation_key="objective-plan")
        replay = runtime.gateway.invoke(PLAN_ROUTE, request, scope=scope(), operation_key="objective-plan")
        self.assertEqual(result.result, ObjectiveProposal.model_validate(reply))
        self.assertIs(replay, result)
        self.assertEqual(result.cost_micros, 0)
        completion.assert_called_once()
        kwargs = completion.call_args.kwargs
        self.assertIs(kwargs["response_format"], ObjectiveProposal)
        self.assertEqual((kwargs["max_tokens"], kwargs["num_retries"], kwargs["fallbacks"]), (512, 0, []))

    def test_plan_callable_records_gateway_result(self):
        fake = FakeCompletion()
        runtime = build(fake)
        run_id = UUID(int=42)
        plan = runtime.plan_callable(scope=scope(), run_id=run_id)
        result = plan("Improve retrieval.", BASELINE)
        self.assertIsInstance(result, ResearchPlan)
        key = f"research:{run_id}:plan"
        self.assertEqual(runtime.results[key].route_id, PLAN_ROUTE)
        self.assertEqual(runtime.results[key].cost_micros, 0)
        self.assertEqual(runtime.operations_summary()[0]["operation_key"], key)
        self.assertEqual(len(fake.calls), 1)
        usage = runtime.usage_summary()
        self.assertEqual(len(usage), 1)
        self.assertEqual(usage[0]["route_id"], PLAN_ROUTE)
        self.assertEqual(usage[0]["provider_request_id"], "req-test-1")

    def test_specialist_callable_routes_by_task_model(self):
        fake = FakeCompletion()
        runtime = build(fake)
        run_id = UUID(int=43)
        task = TaskSpec(
            id=uuid4(), agent_id=uuid4(), scope=scope(), model_id=LOGICAL_MODEL,
            spec=AgentSpec(role="Retrieval specialist",
                           objective="Propose one BM25 configuration to test.",
                           model_profile="research", max_output_tokens=160))
        run = runtime.specialist_callable(scope=scope(), run_id=run_id)
        finding = run(task, None)
        self.assertIsInstance(finding, SpecialistFinding)
        key = f"research:{run_id}:task:{task.id}"
        self.assertEqual(runtime.results[key].route_id, SPECIALIST_ROUTE)
        self.assertEqual(len(fake.calls), 1)

    def test_free_only_denies_metered_route_before_dispatch(self):
        fake = FakeCompletion()
        runtime = build(fake, plan_charge="metered")
        plan = runtime.plan_callable(scope=scope(), run_id=UUID(int=44))
        with self.assertRaises(PolicyDeniedError):
            plan("Improve retrieval.", BASELINE)
        self.assertEqual(fake.calls, [])

    def test_quota_denial_before_dispatch(self):
        fake = FakeCompletion()
        runtime = build(fake, tokens_limit=1)
        plan = runtime.plan_callable(scope=scope(), run_id=UUID(int=45))
        with self.assertRaises(QuotaExhausted):
            plan("Improve retrieval.", BASELINE)
        self.assertEqual(fake.calls, [])

    def test_settled_replay_never_redispatches(self):
        fake = FakeCompletion()
        runtime = build(fake)
        plan = runtime.plan_callable(scope=scope(), run_id=UUID(int=46))
        first = plan("Improve retrieval.", BASELINE)
        second = plan("Improve retrieval.", BASELINE)
        self.assertEqual(first, second)
        self.assertEqual(len(fake.calls), 1)

    def test_uncertain_replay_never_resends(self):
        fake = FakeCompletion(error=RuntimeError("provider exploded"))
        runtime = build(fake)
        plan = runtime.plan_callable(scope=scope(), run_id=UUID(int=47))
        with self.assertRaises(ProviderDispatchError):
            plan("Improve retrieval.", BASELINE)
        with self.assertRaises(OperationUncertainError):
            plan("Improve retrieval.", BASELINE)
        self.assertEqual(len(fake.calls), 1)

    def test_provider_429_applies_shared_cooldown_and_redacts_provider_text(self):
        class RateLimitError(RuntimeError):
            status_code = 429
            headers = {"Retry-After": "60"}

        fake = FakeCompletion(error=RateLimitError("private-response-text"))
        runtime = build(fake)
        with self.assertRaises(LiteLLMRateLimitError) as caught:
            runtime.plan_callable(scope=scope(), run_id=uuid4())("Improve retrieval", BASELINE)
        self.assertNotIn("private-response-text", str(caught.exception))
        with self.assertRaises(QuotaExhausted) as denied:
            runtime.plan_callable(scope=scope(), run_id=uuid4())("Improve retrieval", BASELINE)
        self.assertEqual(denied.exception.next_eligible_at, NOW + timedelta(seconds=60))
        self.assertEqual(len(fake.calls), 1)

    def test_provider_stated_charge_suspends_route_even_on_invalid_response(self):
        fake = FakeCompletion()

        def charged(**kwargs):
            result = fake(**kwargs)
            result.choices[0].message.content = "invalid output"
            result.usage.cost = "0.000005"
            return result

        runtime = build(charged)
        with self.assertRaises(UnexpectedChargeError):
            runtime.plan_callable(scope=scope(), run_id=uuid4())("Improve retrieval", BASELINE)
        with self.assertRaises(RouteIneligibleError):
            runtime.plan_callable(scope=scope(), run_id=uuid4())("Improve retrieval", BASELINE)
        self.assertEqual(runtime.ledger.records[0].provider_charge_micros, 5)
        self.assertEqual(runtime.ledger.records[0].litellm_cost_micros, 0)
        self.assertEqual(len(fake.calls), 1)

    def test_litellm_catalogue_cost_does_not_suspend_verified_zero(self):
        fake = FakeCompletion()

        def estimated(**kwargs):
            result = fake(**kwargs)
            result._hidden_params["response_cost"] = 0.000004
            return result

        runtime = build(estimated)
        for _ in range(2):
            runtime.plan_callable(scope=scope(), run_id=uuid4())("Improve retrieval", BASELINE)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(runtime.usage_summary()[0]["litellm_cost_micros"], 4)
        self.assertIsNone(runtime.usage_summary()[0]["provider_charge_micros"])
        self.assertEqual(runtime.operations_summary()[0]["cost_micros"], 0)

    def test_config_loader_redacts_invalid_field_values(self):
        import tempfile

        raw = config_dict()
        raw["routes"][0]["adapter"]["api_key"] = "private-value"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model-runtime.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "routes.0.adapter.api_key") as caught:
                load_model_runtime_config(path)
        self.assertNotIn("private-value", str(caught.exception))


class CliTests(unittest.TestCase):
    def _write_config(self, directory: str) -> Path:
        # Dates must cover the real clock for the CLI path (no now_fn).
        raw = config_dict(verified_at="2026-01-01T00:00:00Z",
                          expires_at="2027-06-01T00:00:00Z",
                          window_start="2026-01-01T00:00:00Z",
                          window_end="2027-06-01T00:00:00Z")
        path = Path(directory) / "model-runtime.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        return path

    def test_model_check_prints_summary_without_key_values(self):
        import sys
        import tempfile
        import types

        stub = types.ModuleType("litellm")
        stub.__version__ = "test-version"
        stub.supports_response_schema = mock.Mock(return_value=True)
        stub.completion = mock.Mock(side_effect=AssertionError("model-check must not dispatch"))
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_config(directory)
            stdout = io.StringIO()
            with mock.patch.dict(os.environ, {KEY_ENV: "secret-value-123"}):
                with mock.patch.dict(sys.modules, {"litellm": stub}):
                    with redirect_stdout(stdout):
                        cli_main(["model-check", "--config", str(path)])
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["mode"], "model_check")
        self.assertEqual(report["litellm_version"], "test-version")
        self.assertEqual(report["key_env_present"], {KEY_ENV: True})
        self.assertEqual(len(report["routes"]), 2)
        stub.completion.assert_not_called()
        self.assertNotIn("secret-value-123", stdout.getvalue())

    def test_model_check_without_litellm_installed_exits_nonzero(self):
        import sys
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            path = self._write_config(directory)
            with mock.patch.dict(os.environ, {KEY_ENV: "secret-value-123"}):
                with mock.patch.dict(sys.modules, {"litellm": None}):
                    with self.assertRaises(SystemExit) as caught:
                        cli_main(["model-check", "--config", str(path)])
        self.assertNotEqual(caught.exception.code, 0)

    def test_model_check_invalid_config_exits_nonzero(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(SystemExit) as caught:
                cli_main(["model-check", "--config", str(path)])
        self.assertNotEqual(caught.exception.code, 0)

    def test_research_live_missing_key_exits_nonzero(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            path = self._write_config(directory)
            with mock.patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(SystemExit) as caught:
                    cli_main(["research-live", "--config", str(path)])
        self.assertNotEqual(caught.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
