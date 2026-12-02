"""Phase 2 integration: the research graph running on LiteLLM-backed
gateway callables with a fake completion function (no network, no key),
plus the pinned truth that the deterministic smoke path is unchanged."""

import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

from research.intelligence.gateway import QuotaExhausted
from research.intelligence.model_runtime import ModelRuntimeConfig, build_model_runtime
from research.orchestration.live import run_research_live
from research.orchestration.smoke import run_research_smoke

NOW = datetime(2026, 1, 15, tzinfo=timezone.utc)
KEY_ENV = "RECURSION_TEST_API_KEY"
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
    def __init__(self, finding_json=FINDING_JSON):
        self.calls: list[dict] = []
        self.finding_json = finding_json

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        content = PLAN_JSON if kwargs["response_format"].__name__ == "ResearchPlan" else self.finding_json
        return SimpleNamespace(
            id="req-test-1", model=kwargs["model"],
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50),
            _hidden_params={"response_cost": 0.0})


def build_runtime(fake, *, tokens_limit=1_000_000):
    def route(route_id, feature):
        return {
            "route_id": route_id, "provider": "test-provider", "model": "provider/model-name",
            "feature": feature, "charge_class": "verified_zero",
            "rate_card_version": "test-2026-01",
            "capability_evidence_ref": "test://capability", "data_policy_ref": "test://policy",
            "verified_at": "2026-01-01T00:00:00Z", "expires_at": "2026-02-01T00:00:00Z",
            "adapter": {"logical_model_id": LOGICAL_MODEL, "api_key_env": KEY_ENV,
                        "api_base_env": None, "temperature": 0.0, "timeout_seconds": 60.0,
                        "accepted_response_models": []},
        }

    def rate(route_id, feature):
        return {
            "route_id": route_id, "provider": "test-provider", "model": "provider/model-name",
            "feature": feature, "charge_class": "verified_zero",
            "input_micros_per_1k_tokens": "0", "output_micros_per_1k_tokens": "0",
            "valid_from": "2026-01-01T00:00:00Z", "valid_to": None,
            "verified_at": "2026-01-01T00:00:00Z", "evidence_ref": "test://pricing",
            "data_policy_ref": "test://policy",
        }

    config = ModelRuntimeConfig.model_validate({
        "version": 1, "spend_mode": "free_only", "plan_route_id": PLAN_ROUTE,
        "model_profiles": {"research": LOGICAL_MODEL, "reasoning": LOGICAL_MODEL},
        "specialist_route_by_logical_model": {LOGICAL_MODEL: SPECIALIST_ROUTE},
        "routes": [route(PLAN_ROUTE, "plan"), route(SPECIALIST_ROUTE, "specialist")],
        "rate_cards": [{"version": "test-2026-01", "currency": "USD",
                        "routes": [rate(PLAN_ROUTE, "plan"),
                                   rate(SPECIALIST_ROUTE, "specialist")]}],
        "quota_windows": [
            {"scope_key": "test-provider", "dimension": "requests", "limit": 100,
             "window_start": "2026-01-01T00:00:00Z", "window_end": "2026-02-01T00:00:00Z"},
            {"scope_key": "test-provider", "dimension": "tokens", "limit": tokens_limit,
             "window_start": "2026-01-01T00:00:00Z", "window_end": "2026-02-01T00:00:00Z"},
        ],
    })
    return build_model_runtime(config, environ={KEY_ENV: "test-key-value"},
                               now_fn=lambda: NOW, completion_fn=fake)


class LiveGraphTests(unittest.TestCase):
    def test_graph_runs_end_to_end_through_gateway(self):
        fake = FakeCompletion()
        runtime = build_runtime(fake)
        run_id = UUID(int=99)
        out = run_research_live(runtime, run_id=run_id)

        self.assertEqual(out["mode"], "litellm_research_live")
        self.assertEqual(out["schema_version"], 1)
        results = list(out["results"].values())
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "completed")
        self.assertEqual(
            results[0]["summary"],
            "Test whether BM25 length normalization improves candidate retrieval.")
        self.assertEqual(results[0]["proposed_config"], "bm25_length_normalization")

        operations = out["operations"]
        self.assertEqual([op["route_id"] for op in operations],
                         [PLAN_ROUTE, SPECIALIST_ROUTE])
        self.assertEqual(operations[0]["operation_key"], f"research:{run_id}:plan")
        self.assertTrue(operations[1]["operation_key"].startswith(f"research:{run_id}:task:"))
        self.assertTrue(all(op["cost_micros"] == 0 for op in operations))
        self.assertEqual(len(out["usage"]), 2)
        self.assertEqual(len(fake.calls), 2)

    def test_canonical_candidate_can_be_written_to_live_json_report(self):
        fake = FakeCompletion(json.dumps({
            "summary": "Try a smaller chunk size.",
            "proposed_config": {"retrieval_mode": "bm25", "chunk_size": 256},
        }))
        report = json.loads(json.dumps(run_research_live(build_runtime(fake))))
        finding, = report["results"].values()
        self.assertEqual(finding["proposed_config"]["chunk_size"], 256)
        self.assertEqual(finding["proposed_config"]["retrieval_mode"], "bm25")

    def test_quota_denial_surfaces_typed_and_dispatches_nothing(self):
        fake = FakeCompletion()
        runtime = build_runtime(fake, tokens_limit=1)
        with self.assertRaises(QuotaExhausted):
            run_research_live(runtime, run_id=UUID(int=100))
        self.assertEqual(fake.calls, [])

    def test_research_smoke_is_unchanged(self):
        out = run_research_smoke()
        self.assertEqual(out["mode"], "deterministic_research_smoke")
        summaries = {entry["summary"] for entry in out["results"].values()}
        self.assertIn("Public development baseline Recall@10 was 0.667.", summaries)
        self.assertIn(
            "Test whether BM25 length normalization improves candidate retrieval.", summaries)


if __name__ == "__main__":
    unittest.main()
