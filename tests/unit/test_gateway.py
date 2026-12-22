"""Model gateway tests (handbook ch.05 / ch.09 §3.2–§3.3).

Free-only is the default: verified-zero routes only, no paid fallback.
Every provider call goes through the gateway; quota and money are
separate semantics; eligibility is evidence checked at runtime.
"""

import unittest
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import UUID

from research.agents.contracts import (
    AgentSpec, BaselineEvidence, ResearchPlan, ResearchScope, SpecialistFinding, TaskSpec,
)
from research.intelligence.gateway import (
    CardRegistry, GatewayRequest, ModelGateway, ModelRoute, PLAN_MAX_OUTPUT_TOKENS, PolicyDeniedError,
    PricingError, ProviderDispatchError, OperationMismatchError, OperationUncertainError, QuotaExhausted,
    QuotaStore, QuotaWindows, RouteIneligibleError, RouteRegistry, STRUCTURED_SPECIALIST_MAX_OUTPUT_TOKENS,
    UnknownQuotaLimit,
)
from research.intelligence.pricing import RateCard, RouteRate, quote as price_quote
from research.intelligence.langchain import FakeResearchModels, as_gateway
from research.intelligence.usage import UsageLedger
from research.kernel.scope import Scope

T0 = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
BASELINE = BaselineEvidence(recall_at_10=0.667, mrr_at_10=0.667, question_count=3)
SCOPE = Scope(workspace_id=UUID(int=1), project_id=UUID(int=2))
TASK = TaskSpec(
    id=UUID(int=10), agent_id=UUID(int=11),
    scope=ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2), campaign_id=UUID(int=3)),
    model_id="test-model",
    spec=AgentSpec(role="Retrieval specialist", objective="Test a retrieval configuration",
                   model_profile="research", max_output_tokens=120))
PLAN = GatewayRequest(kind="plan", objective="Improve retrieval", baseline=BASELINE)
CARD_VERSION = "test-v1"


def make_route(route_id="fake-plan", **overrides):
    fields = {
        "route_id": route_id, "provider": "fake-free", "model": "fake", "feature": "plan",
        "charge_class": "verified_zero", "rate_card_version": CARD_VERSION,
        "capability_evidence_ref": "evidence/capability/fake.md",
        "data_policy_ref": "evidence/policy/fake.md",
        "verified_at": T0 - DAY, "expires_at": T0 + 7 * DAY,
    }
    fields.update(overrides)
    return ModelRoute(**fields)


def make_card(entries, version=CARD_VERSION):
    """entries: {route_id: (model, charge_class, input micros/1k, output micros/1k)}.
    Builds a real pricing.RateCard — models must differ per route or the
    card itself rejects the ambiguity."""
    routes = tuple(
        RouteRate(route_id=route_id, provider="fake-free", model=model, feature=None,
                  charge_class=charge_class, input_micros_per_1k_tokens=input_rate,
                  output_micros_per_1k_tokens=output_rate,
                  valid_from=T0 - DAY, valid_to=None, verified_at=T0 - DAY,
                  evidence_ref="evidence/pricing/card.md")
        for route_id, (model, charge_class, input_rate, output_rate) in entries.items())
    return RateCard(version=version, routes=routes)


def zero_card(route_id, version=CARD_VERSION):
    return make_card({route_id: ("fake", "verified_zero", 0, 0)}, version=version)


def open_windows(quota, bucket, *, requests=100, tokens=1_000_000, start=None, end=None):
    start = T0 - HOUR if start is None else start
    end = T0 + DAY if end is None else end
    quota.open_window(bucket, "requests", start, end, requests)
    quota.open_window(bucket, "tokens", start, end, tokens)


class CountingAdapter:
    """Wraps FakeResearchModels and counts dispatches (no-fallback proof)."""

    def __init__(self, ledger=None):
        self._fake = FakeResearchModels(ledger=ledger)
        self.ledger = self._fake.ledger
        self.calls = 0

    def plan_with_usage(self, objective, baseline):
        self.calls += 1
        return self._fake.plan_with_usage(objective, baseline)

    def run_specialist_with_usage(self, task, baseline):
        self.calls += 1
        return self._fake.run_specialist_with_usage(task, baseline)


class FailingAdapter:
    """Records usage into the shared ledger, then raises — a dispatch
    that went out and failed, whose cost must still be settled."""

    def __init__(self, ledger):
        self.ledger = ledger
        self.calls = 0

    def plan_with_usage(self, objective, baseline):
        self.calls += 1
        self.ledger.record("plan", "failing", 40, 10, "provider")
        raise RuntimeError("provider blew up")

    def run_specialist_with_usage(self, task, baseline):
        self.calls += 1
        self.ledger.record("specialist", "failing", 40, 10, "provider")
        raise RuntimeError("provider blew up")


def build_gateway(routes, adapters, *, spend_mode="free_only", cards=None, quota=None,
                  now=T0, registry_now=None, ledger=None):
    registry = RouteRegistry(now_fn=lambda: registry_now if registry_now is not None else now)
    for route in routes:
        registry.register(route)
    quota = quota if quota is not None else QuotaWindows(QuotaStore())
    return ModelGateway(registry, quota, adapters, ledger=ledger, cards=cards,
                        spend_mode=spend_mode, now_fn=lambda: now)


class SpendPolicyTests(unittest.TestCase):
    def test_free_only_default_refuses_metered_route(self):
        route = make_route(charge_class="metered")
        adapter = CountingAdapter()
        quota = QuotaWindows(QuotaStore())
        open_windows(quota, route.provider)
        gateway = build_gateway([route], {route.route_id: adapter}, quota=quota,
                                cards=CardRegistry({CARD_VERSION: make_card(
                                    {route.route_id: ("fake", "metered", 0, 0)})}),
                                ledger=adapter.ledger)
        self.assertEqual(gateway.spend_mode, "free_only")  # the default
        with self.assertRaises(PolicyDeniedError):
            gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertEqual(adapter.calls, 0)  # refused before dispatch

    def test_metered_route_runs_under_paid_mode_at_card_price(self):
        route = make_route(charge_class="metered")
        adapter = CountingAdapter()
        quota = QuotaWindows(QuotaStore())
        open_windows(quota, route.provider)
        card = make_card({route.route_id: ("fake", "metered", 2000, 8000)})
        gateway = build_gateway([route], {route.route_id: adapter}, quota=quota,
                                cards=CardRegistry({CARD_VERSION: card}),
                                spend_mode="performance", ledger=adapter.ledger)
        outcome = gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertIsInstance(outcome.result, ResearchPlan)
        self.assertEqual(outcome.cost_micros, price_quote(card, route.route_id, outcome.usage))
        self.assertGreater(outcome.cost_micros, 0)
        self.assertEqual(outcome.rate_card_version, CARD_VERSION)


class RouteEligibilityTests(unittest.TestCase):
    def test_registry_refuses_missing_evidence(self):
        registry = RouteRegistry(now_fn=lambda: T0)
        with self.assertRaises(RouteIneligibleError):
            registry.register(make_route(capability_evidence_ref=""))
        with self.assertRaises(RouteIneligibleError):
            registry.register(make_route(data_policy_ref="   "))

    def test_registry_refuses_expired_evidence(self):
        registry = RouteRegistry(now_fn=lambda: T0)
        stale = make_route(verified_at=T0 - 2 * DAY, expires_at=T0 - HOUR)
        with self.assertRaises(RouteIneligibleError):
            registry.register(stale)

    def test_route_expiring_after_registration_is_refused_at_invoke(self):
        route = make_route(expires_at=T0 + HOUR)  # valid when registered at T0
        adapter = CountingAdapter()
        quota = QuotaWindows(QuotaStore())
        open_windows(quota, route.provider)
        gateway = build_gateway([route], {route.route_id: adapter}, quota=quota,
                                cards=CardRegistry({CARD_VERSION: zero_card(route.route_id)}),
                                now=T0 + 2 * HOUR, registry_now=T0, ledger=adapter.ledger)
        with self.assertRaises(RouteIneligibleError):
            gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertEqual(adapter.calls, 0)

    def test_feature_mismatch_is_refused(self):
        route = make_route(feature="specialist")
        adapter = CountingAdapter()
        quota = QuotaWindows(QuotaStore())
        open_windows(quota, route.provider)
        gateway = build_gateway([route], {route.route_id: adapter}, quota=quota,
                                cards=CardRegistry({CARD_VERSION: zero_card(route.route_id)}),
                                ledger=adapter.ledger)
        with self.assertRaises(RouteIneligibleError):
            gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")


class QuotaAdmissionTests(unittest.TestCase):
    def test_exhaustion_raises_with_next_eligible_at(self):
        route = make_route()
        adapter = CountingAdapter()
        quota = QuotaWindows(QuotaStore())
        window_end = T0 + DAY
        open_windows(quota, route.provider, requests=2, end=window_end)
        gateway = build_gateway([route], {route.route_id: adapter}, quota=quota,
                                cards=CardRegistry({CARD_VERSION: zero_card(route.route_id)}),
                                ledger=adapter.ledger)
        gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-2")
        with self.assertRaises(QuotaExhausted) as caught:
            gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-3")
        self.assertEqual(caught.exception.next_eligible_at, window_end)
        self.assertEqual(caught.exception.dimension, "requests")
        self.assertEqual(adapter.calls, 2)  # the denied call never dispatched

    def test_unknown_limit_is_denied(self):
        route = make_route()
        adapter = CountingAdapter()
        gateway = build_gateway([route], {route.route_id: adapter},  # no windows at all
                                cards=CardRegistry({CARD_VERSION: zero_card(route.route_id)}),
                                ledger=adapter.ledger)
        with self.assertRaises(UnknownQuotaLimit):
            gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        quota = QuotaWindows(QuotaStore())
        quota.open_window("bucket", "requests", T0 - HOUR, T0 + DAY, None)  # limit unknown
        with self.assertRaises(UnknownQuotaLimit):
            quota.reserve("bucket", "requests", 1, T0)

    def test_cooldown_blocks_until_it_ends(self):
        quota = QuotaWindows(QuotaStore())
        quota.open_window("bucket", "requests", T0 - HOUR, T0 + DAY, 10)
        quota.cooldown("bucket", "requests", T0 + timedelta(minutes=30), T0)
        with self.assertRaises(QuotaExhausted) as caught:
            quota.reserve("bucket", "requests", 1, T0)
        self.assertEqual(caught.exception.next_eligible_at, T0 + timedelta(minutes=30))
        quota.reserve("bucket", "requests", 1, T0 + timedelta(minutes=31))  # admitted again

    def test_measured_usage_may_exceed_limit_honestly(self):
        quota = QuotaWindows(QuotaStore())
        window = quota.open_window("bucket", "tokens", T0 - HOUR, T0 + DAY, 10)
        reservation = quota.reserve("bucket", "tokens", 8, T0)
        quota.settle(reservation, 12)  # provider reported more than estimated
        self.assertEqual(window.used, 12)
        self.assertGreater(window.used, window.limit)  # recorded, not rewritten
        with self.assertRaises(QuotaExhausted):
            quota.reserve("bucket", "tokens", 1, T0)

    def test_window_rollover_preserves_counters(self):
        store = QuotaStore()
        quota = QuotaWindows(store)
        first = quota.open_window("bucket", "requests", T0, T0 + HOUR, 10)
        reservation = quota.reserve("bucket", "requests", 3, T0)
        quota.settle(reservation, 3)
        second = quota.open_window("bucket", "requests", T0 + HOUR, T0 + 2 * HOUR, 10)
        quota.settle(quota.reserve("bucket", "requests", 2, T0 + HOUR), 2)
        # The old window and its counters survive rollover untouched, and a
        # fresh view over the same store (a restarted worker) sees them.
        self.assertEqual((first.used, first.reserved), (3, 0))
        self.assertEqual(second.used, 2)
        restarted = QuotaWindows(store)
        windows = restarted.windows("bucket", "requests")
        self.assertEqual([w.used for w in windows], [3, 2])


class InvocationTests(unittest.TestCase):
    def test_replay_rejects_changed_transport_and_output_cap(self):
        class Adapter(CountingAdapter):
            supports_output_override = True

            def plan_with_usage(self, objective, baseline, *, max_output_tokens):
                self.cap = max_output_tokens
                return super().plan_with_usage(objective, baseline)

            def transport_identity(self):
                return self.endpoint

        route = make_route()
        adapter = Adapter()
        adapter.endpoint = "a"
        gateway = self._gateway(route, adapter)
        limited = replace(PLAN, max_output_tokens=300)
        first = gateway.invoke(route.route_id, limited, scope=SCOPE, operation_key="bounded")
        self.assertIs(gateway.invoke(route.route_id, limited, scope=SCOPE, operation_key="bounded"), first)
        with self.assertRaises(OperationMismatchError):
            gateway.invoke(route.route_id, replace(limited, max_output_tokens=301), scope=SCOPE, operation_key="bounded")
        adapter.endpoint = "b"
        with self.assertRaises(OperationMismatchError):
            gateway.invoke(route.route_id, limited, scope=SCOPE, operation_key="bounded")
        self.assertEqual((adapter.calls, adapter.cap), (1, 300))


    def test_reviewed_builder_legacy_replay_is_byte_sensitive(self):
        import json
        from research.orchestration.objective_research import WorkspaceSpecialistResult

        class Adapter(CountingAdapter):
            supports_output_override = True

            def structured_with_usage(self, request):
                return self.run_specialist_with_usage(TASK, BASELINE)

        route = make_route("fake-builder", feature="specialist")
        adapter = Adapter()
        gateway = self._gateway(route, adapter)
        legacy = '{"objective": "Measure \u03bc", "units": ["m", "s"]}'
        request = GatewayRequest(kind="specialist", structured_input=legacy,
                                 structured_contract=WorkspaceSpecialistResult, max_output_tokens=120)
        first = gateway.invoke(route.route_id, request, scope=SCOPE, operation_key="old-builder")
        payload = json.loads(legacy)
        default = replace(request, structured_input=json.dumps(payload, ensure_ascii=False, separators=None))
        self.assertEqual(default.structured_input.encode(), legacy.encode())
        self.assertIs(gateway.invoke(route.route_id, default, scope=SCOPE, operation_key="old-builder"), first)
        compact = replace(default, structured_input=json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        self.assertEqual(json.loads(compact.structured_input), payload)
        with self.assertRaises(OperationMismatchError):
            gateway.invoke(route.route_id, compact, scope=SCOPE, operation_key="old-builder")
        self.assertEqual(adapter.calls, 1)

    def test_replay_rejects_changed_request(self):
        route = make_route()
        adapter = CountingAdapter()
        gateway = self._gateway(route, adapter)
        gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="changed-plan")
        with self.assertRaises(OperationMismatchError):
            gateway.invoke(route.route_id, replace(PLAN, objective="Different objective"),
                           scope=SCOPE, operation_key="changed-plan")
        self.assertEqual(adapter.calls, 1)

    def _gateway(self, route, adapter, **kwargs):
        quota = QuotaWindows(QuotaStore())
        open_windows(quota, route.provider)
        return build_gateway([route], {route.route_id: adapter}, quota=quota,
                             cards=CardRegistry({CARD_VERSION: zero_card(route.route_id)}),
                             ledger=adapter.ledger, **kwargs)

    def test_usage_recorded_on_success(self):
        route = make_route()
        adapter = CountingAdapter()
        gateway = self._gateway(route, adapter)
        outcome = gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertEqual(len(gateway.ledger.records), 1)
        self.assertIs(gateway.ledger.records[0], outcome.usage)
        self.assertEqual(outcome.cost_micros, 0)  # verified-zero route, zero card
        self.assertEqual(outcome.attempt_no, 1)

    def test_operation_admission_replaces_aggregate_reservation_and_precedes_dispatch(self):
        route = make_route()
        adapter = CountingAdapter()
        gateway = self._gateway(route, adapter)
        calls = []

        def admit(actual_route, card, now, tokens, quote):
            self.assertEqual(adapter.calls, 0)
            self.assertIs(actual_route, route)
            self.assertEqual((card.version, quote), (CARD_VERSION, 0))
            self.assertGreater(tokens, PLAN.output_allowance)
            calls.append(tokens)
            if len(calls) == 1:
                raise UnknownQuotaLimit("missing durable token window")

        for method in ("reserve", "settle"):
            def unexpected(*args, **kwargs):
                self.fail("Durable gateway called aggregate quota accounting.")
            setattr(gateway._quota, method, unexpected)

        with self.assertRaises(UnknownQuotaLimit):
            gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="operation", admit_operation=admit)
        self.assertEqual(adapter.calls, 0)
        result = gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="operation", admit_operation=admit)
        self.assertEqual(result.cost_micros, 0)
        self.assertEqual(adapter.calls, 1)

    def test_specialist_invocation_through_gateway(self):
        route = make_route("fake-specialist", feature="specialist")
        adapter = CountingAdapter()
        gateway = self._gateway(route, adapter)
        request = GatewayRequest(kind="specialist", task=TASK, baseline=BASELINE)
        outcome = gateway.invoke(route.route_id, request, scope=SCOPE, operation_key="op-1")
        self.assertIsInstance(outcome.result, SpecialistFinding)
        self.assertEqual(gateway.ledger.records[0].kind, "specialist")

    def test_replay_returns_persisted_result_without_redispatch(self):
        route = make_route()
        adapter = CountingAdapter()
        gateway = self._gateway(route, adapter)
        first = gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        replay = gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertIs(replay, first)
        self.assertEqual(adapter.calls, 1)

    def test_no_fallback_when_primary_route_is_denied(self):
        primary = make_route("primary-plan", provider="primary-bucket")
        secondary = make_route("secondary-plan", provider="secondary-bucket")
        primary_adapter, secondary_adapter = CountingAdapter(), CountingAdapter()
        quota = QuotaWindows(QuotaStore())
        quota.open_window(primary.provider, "requests", T0 - HOUR, T0 + DAY, 0)  # exhausted
        quota.open_window(primary.provider, "tokens", T0 - HOUR, T0 + DAY, 1_000_000)
        open_windows(quota, secondary.provider)
        card = make_card({primary.route_id: ("fake-primary", "verified_zero", 0, 0),
                          secondary.route_id: ("fake-secondary", "verified_zero", 0, 0)})
        gateway = build_gateway(
            [primary, secondary],
            {primary.route_id: primary_adapter, secondary.route_id: secondary_adapter},
            quota=quota, cards=CardRegistry({CARD_VERSION: card}))
        with self.assertRaises(QuotaExhausted):
            gateway.invoke(primary.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertEqual(primary_adapter.calls, 0)
        self.assertEqual(secondary_adapter.calls, 0)  # never silently used

    def test_failed_dispatch_records_usage_settles_quota_and_blocks_resend(self):
        route = make_route()
        ledger = UsageLedger()
        adapter = FailingAdapter(ledger)
        quota = QuotaWindows(QuotaStore())
        open_windows(quota, route.provider)
        gateway = build_gateway([route], {route.route_id: adapter}, quota=quota,
                                cards=CardRegistry({CARD_VERSION: zero_card(route.route_id)}),
                                ledger=ledger)
        with self.assertRaises(ProviderDispatchError):
            gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertEqual(len(ledger.records), 1)  # usage recorded despite the failure
        requests, tokens = quota.windows(route.provider, "requests")[0], \
            quota.windows(route.provider, "tokens")[0]
        self.assertEqual(requests.used, 1)
        self.assertEqual(tokens.used, 50)  # settled from the recorded 40 + 10, not the estimate
        self.assertEqual(tokens.reserved, 0)
        with self.assertRaises(OperationUncertainError):  # replay must not resend
            gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertEqual(adapter.calls, 1)

    def test_failed_dispatch_settles_only_its_own_usage_under_concurrency(self):
        route = make_route()
        ledger = UsageLedger()
        started, finished = Event(), Event()

        class InterleavedAdapter(CountingAdapter):
            def plan_with_usage(self, objective, baseline):
                if objective == "Fail":
                    started.set()
                    if not finished.wait(timeout=5):
                        raise AssertionError("concurrent operation never finished")
                    ledger.record("plan", "failing", 40, 10, "provider")
                    raise RuntimeError("provider blew up")
                return super().plan_with_usage(objective, baseline)

        quota = QuotaWindows()
        open_windows(quota, route.provider)
        gateway = build_gateway([route], {route.route_id: InterleavedAdapter(ledger)},
                                quota=quota, cards=CardRegistry({CARD_VERSION: zero_card(route.route_id)}),
                                ledger=ledger)
        with ThreadPoolExecutor(max_workers=2) as pool:
            failed_request = GatewayRequest(kind="plan", objective="Fail", baseline=BASELINE)
            future = pool.submit(gateway.invoke, route.route_id, failed_request,
                                 scope=SCOPE, operation_key="op-1")
            try:
                self.assertTrue(started.wait(timeout=5))
                with self.assertRaises(OperationUncertainError):
                    gateway.invoke(route.route_id, failed_request, scope=SCOPE, operation_key="op-1")
                success = gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-2")
            finally:
                finished.set()
            with self.assertRaises(ProviderDispatchError):
                future.result(timeout=5)
        tokens = quota.windows(route.provider, "tokens")[0]
        self.assertEqual(tokens.used, success.usage.total_tokens + 50)
        self.assertEqual(tokens.reserved, 0)

    def test_charge_class_mismatch_between_registry_and_card_fails_closed(self):
        route = make_route()  # registry says verified_zero
        adapter = CountingAdapter()
        quota = QuotaWindows(QuotaStore())
        open_windows(quota, route.provider)
        mismatched = make_card({route.route_id: ("fake", "metered", 2000, 8000)})
        gateway = build_gateway([route], {route.route_id: adapter}, quota=quota,
                                cards=CardRegistry({CARD_VERSION: mismatched}),
                                ledger=adapter.ledger)
        with self.assertRaises(PricingError):
            gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertEqual(adapter.calls, 0)  # contradiction refused before dispatch

    def test_interpretation_allowance_requires_an_explicit_positive_cap(self):
        from research.kernel.research_contracts import ObjectiveInterpretation
        from research.orchestration.objective_research import ObjectiveProposal, SpecialistResult

        with self.assertRaises(ValueError):
            GatewayRequest(kind="plan", structured_input='{"objective":"Check"}',
                           structured_contract=ObjectiveInterpretation, max_output_tokens=None)
        bounded = GatewayRequest(kind="plan", structured_input='{"objective":"Check"}',
                                 structured_contract=ObjectiveInterpretation, max_output_tokens=4096)
        self.assertEqual(bounded.output_allowance, 4096)
        with self.assertRaises(ValueError):
            GatewayRequest(kind="plan", structured_input='{"objective":"Check"}',
                           structured_contract=ObjectiveInterpretation, max_output_tokens=0)
        with self.assertRaises(ValueError):
            GatewayRequest(kind="plan", objective="Improve retrieval", baseline=BASELINE,
                           max_output_tokens=PLAN_MAX_OUTPUT_TOKENS + 1)
        with self.assertRaises(ValueError):
            GatewayRequest(kind="plan", structured_input='{"objective":"Check"}',
                           structured_contract=ObjectiveProposal, max_output_tokens=None)
        with self.assertRaises(ValueError):
            GatewayRequest(kind="plan", structured_input='{"objective":"Check"}',
                           structured_contract=ObjectiveProposal,
                           max_output_tokens=PLAN_MAX_OUTPUT_TOKENS + 1)
        with self.assertRaises(ValueError):
            GatewayRequest(kind="specialist", structured_input='{"objective":"Check"}',
                           structured_contract=SpecialistResult, max_output_tokens=None)
        with self.assertRaises(ValueError):
            GatewayRequest(kind="specialist", structured_input='{"objective":"Check"}',
                           structured_contract=SpecialistResult,
                           max_output_tokens=STRUCTURED_SPECIALIST_MAX_OUTPUT_TOKENS + 1)


class LangChainWiringTests(unittest.TestCase):
    def test_as_gateway_wraps_the_adapter_and_adapter_stays_direct(self):
        models = FakeResearchModels()
        route = make_route()
        quota = QuotaWindows(QuotaStore())
        open_windows(quota, route.provider)
        gateway = as_gateway(models, [route], quota,
                             cards=CardRegistry({CARD_VERSION: zero_card(route.route_id)}),
                             now_fn=lambda: T0)
        outcome = gateway.invoke(route.route_id, PLAN, scope=SCOPE, operation_key="op-1")
        self.assertIsInstance(outcome.result, ResearchPlan)
        # The adapter remains directly usable, exactly as its own tests do.
        self.assertEqual(models.plan("Improve retrieval", BASELINE), outcome.result)


if __name__ == "__main__":
    unittest.main()
