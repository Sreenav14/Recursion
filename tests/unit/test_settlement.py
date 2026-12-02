"""Slice 1 / WO-3 / C-5: settlement from usage through a rate card.

Money is derived, never supplied: quote math is Decimal-exact with
per-call round-up; settle_from_usage is the only settlement path;
verified-zero routes settle at exactly 0 with evidence behind them;
an unexpected charge on a verified-zero route is recorded into spend
and suspends the campaign. CampaignService.run_campaign no longer
accepts a caller-supplied actual amount at all.
"""

import inspect
import unittest
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from uuid import uuid4

from research.campaigns import BudgetLedger, CampaignService, CampaignSpec
from research.campaigns.budget import UnexpectedCharge, settle_from_usage
from research.evaluation.smoke import load_synthetic_fixture
from research.experiments.config import to_lexical
from research.experiments.retrieval import LexicalOperator
from research.intelligence.langchain import FakeResearchModels
from research.intelligence.pricing import (
    METERED, VERIFIED_ZERO, RateCard, RouteNotActiveError, RouteRate,
    UnknownRouteError, quote,
)
from research.intelligence.usage import UsageLedger

WS, PR = uuid4(), uuid4()
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _route(route_id="fake/default", model="fake", feature=None,
           charge_class=METERED, input_rate=Decimal("2000"),
           output_rate=Decimal("5000"), evidence="evidence://pricing/fake-v1",
           valid_from=T0, valid_to=None):
    return RouteRate(
        route_id=route_id, provider="fake-provider", model=model, feature=feature,
        charge_class=charge_class, input_micros_per_1k_tokens=input_rate,
        output_micros_per_1k_tokens=output_rate, valid_from=valid_from,
        valid_to=valid_to, verified_at=T0, evidence_ref=evidence)


def _zero_route(**overrides):
    fields = dict(charge_class=VERIFIED_ZERO, input_rate=Decimal("0"),
                  output_rate=Decimal("0"),
                  evidence="evidence://free-tier/fake-verified-2026-01")
    fields.update(overrides)
    return _route(**fields)


def _expected_micros(route, prompt_tokens, completion_tokens):
    """Independent quote: Decimal math written out in the test, not
    a call into the code under test."""
    exact = (route.input_micros_per_1k_tokens * prompt_tokens
             + route.output_micros_per_1k_tokens * completion_tokens) / 1000
    return int(exact.to_integral_value(rounding=ROUND_CEILING))


class QuoteTests(unittest.TestCase):
    def test_exact_quote_math(self):
        card = RateCard(version="2026-01-v1", routes=(_route(),))
        usage = UsageLedger()
        record = usage.record("specialist", "fake", 100, 40, "estimate")
        # 2000*100/1000 + 5000*40/1000 = 200 + 200
        self.assertEqual(quote(card, "fake/default", record), 400)

    def test_quote_rounds_up_per_call(self):
        route = _route(input_rate=Decimal("1"), output_rate=Decimal("0"))
        card = RateCard(version="v1", routes=(route,))
        usage = UsageLedger()
        one = usage.record("plan", "fake", 1, 0, "estimate")
        self.assertEqual(quote(card, route.route_id, one), 1)  # ceil(0.001)
        three = usage.record("plan", "fake", 3000, 0, "estimate")
        self.assertEqual(quote(card, route.route_id, three), 3)  # exact, no inflation
        frac = _route(route_id="fake/frac", input_rate=Decimal("333"),
                      output_rate=Decimal("0"))
        card2 = RateCard(version="v2", routes=(frac,))
        four = usage.record("plan", "fake", 4, 0, "estimate")
        self.assertEqual(quote(card2, "fake/frac", four), 2)  # ceil(1.332)

    def test_verified_zero_quotes_exactly_zero(self):
        card = RateCard(version="v1", routes=(_zero_route(),))
        usage = UsageLedger()
        record = usage.record("specialist", "fake", 10**6, 10**6, "provider")
        self.assertEqual(quote(card, "fake/default", record), 0)

    def test_unknown_route_is_an_error_never_a_silent_zero(self):
        card = RateCard(version="v1", routes=(_route(),))
        usage = UsageLedger()
        record = usage.record("specialist", "other-model", 10, 10, "estimate")
        with self.assertRaises(UnknownRouteError):
            quote(card, "no/such-route", record)
        with self.assertRaises(UnknownRouteError):
            card.route_for("other-model", "specialist")

    def test_expired_route_is_denied(self):
        route = _route(valid_to=T0 + timedelta(days=30))
        card = RateCard(version="v1", routes=(route,))
        usage = UsageLedger()
        record = usage.record("plan", "fake", 10, 10, "estimate")
        self.assertEqual(
            quote(card, route.route_id, record, at=T0 + timedelta(days=1)), 70)
        with self.assertRaises(RouteNotActiveError):
            quote(card, route.route_id, record, at=T0 + timedelta(days=31))

    def test_feature_specific_route_wins_over_any_feature(self):
        generic = _route(route_id="fake/any", input_rate=Decimal("1000"),
                         output_rate=Decimal("0"))
        planning = _route(route_id="fake/plan", feature="plan",
                          input_rate=Decimal("9000"), output_rate=Decimal("0"))
        card = RateCard(version="v1", routes=(generic, planning))
        self.assertEqual(card.route_for("fake", "plan").route_id, "fake/plan")
        self.assertEqual(card.route_for("fake", "specialist").route_id, "fake/any")


class RateCardConstructionTests(unittest.TestCase):
    def test_verified_zero_with_nonzero_rate_is_rejected(self):
        with self.assertRaises(ValueError):
            _zero_route(input_rate=Decimal("1"))

    def test_verified_zero_without_evidence_is_rejected(self):
        with self.assertRaises(ValueError):
            _zero_route(evidence="")

    def test_metered_route_without_evidence_is_rejected(self):
        with self.assertRaises(ValueError):
            _route(evidence="")

    def test_float_rates_are_rejected_as_inexact(self):
        with self.assertRaises(TypeError):
            _route(input_rate=0.5)

    def test_negative_rate_is_rejected(self):
        with self.assertRaises(ValueError):
            _route(input_rate=Decimal("-1"))

    def test_ambiguous_routes_are_rejected(self):
        with self.assertRaises(ValueError):
            RateCard(version="v1", routes=(
                _route(route_id="a/one"), _route(route_id="a/two")))

    def test_card_needs_a_version(self):
        with self.assertRaises(ValueError):
            RateCard(version="", routes=(_route(),))


def _fake_adapter_ledger():
    """A real UsageLedger produced by the fake adapter: one plan call
    plus two specialist calls (3 records), model_id 'fake'."""
    from research.agents.contracts import (
        BaselineEvidence, ResearchPlan, ResearchScope,
    )
    from research.agents.factory import create_tasks

    baseline = BaselineEvidence(recall_at_10=0.667, mrr_at_10=0.667, question_count=3)
    scope = ResearchScope(workspace_id=uuid4(), project_id=uuid4(),
                          campaign_id=uuid4())
    plan = ResearchPlan.model_validate({"specialists": [{
        "role": "Retrieval specialist", "objective": "Test a retrieval configuration",
        "model_profile": "research", "max_output_tokens": 120}]})
    task = create_tasks(plan, scope, uuid4(), {"research": "test-model"},
                        frozenset(), 240)[0]
    ledger = UsageLedger()
    models = FakeResearchModels(ledger=ledger)
    models.plan_with_usage("Improve retrieval", baseline)
    models.run_specialist_with_usage(task, baseline)
    models.run_specialist_with_usage(task, baseline)
    return ledger


class SettleFromUsageTests(unittest.TestCase):
    def test_settles_a_real_adapter_ledger_at_the_card_number(self):
        ledger = _fake_adapter_ledger()
        self.assertEqual(len(ledger.records), 3)
        self.assertTrue(all(r.model_id == "fake" for r in ledger.records))

        route = _route(input_rate=Decimal("1500"), output_rate=Decimal("2500"))
        card = RateCard(version="2026-01-v1", routes=(route,))
        expected = sum(_expected_micros(route, r.prompt_tokens, r.completion_tokens)
                       for r in ledger.records)
        self.assertGreater(expected, 0)

        budget = BudgetLedger(limit_micros=10**9)
        reservation = budget.reserve(uuid4(), "op:1", estimate=expected + 500)
        settled = settle_from_usage(budget, reservation.id, card, ledger.records)
        self.assertEqual(settled.actual_micros, expected)
        self.assertEqual(budget.spent_micros, expected)
        self.assertEqual(settled.rate_card_version, "2026-01-v1")
        self.assertEqual(settled.charge_class, METERED)

    def test_verified_zero_settles_at_zero_with_a_zero_delta_entry(self):
        usage = UsageLedger()
        usage.record("specialist", "fake", 500, 200, "provider")
        usage.record("plan", "fake", 100, 50, "provider")
        card = RateCard(version="free-v1", routes=(_zero_route(),))
        budget = BudgetLedger(limit_micros=0)  # a $0 cap admits a $0 settle
        reservation = budget.reserve(uuid4(), "op:z", estimate=0)
        settled = settle_from_usage(budget, reservation.id, card, usage.records)
        self.assertEqual(settled.status, "settled")
        self.assertEqual(settled.actual_micros, 0)
        self.assertEqual(budget.spent_micros, 0)
        self.assertEqual(settled.charge_class, VERIFIED_ZERO)
        self.assertEqual(settled.rate_card_version, "free-v1")

    def test_unknown_model_in_usage_is_an_error(self):
        usage = UsageLedger()
        usage.record("specialist", "mystery-model", 10, 10, "provider")
        card = RateCard(version="v1", routes=(_route(),))
        budget = BudgetLedger(limit_micros=10**6)
        reservation = budget.reserve(uuid4(), "op:u", estimate=100)
        with self.assertRaises(UnknownRouteError):
            settle_from_usage(budget, reservation.id, card, usage.records)
        self.assertEqual(budget.spent_micros, 0)
        self.assertEqual(budget.reservations[reservation.id].status, "reserved")

    def test_unexpected_charge_is_recorded_then_raised(self):
        usage = UsageLedger()
        usage.record("specialist", "fake", 100, 40, "provider",
                     provider_charge_micros=250)
        card = RateCard(version="free-v1", routes=(_zero_route(),))
        budget = BudgetLedger(limit_micros=10**6)
        reservation = budget.reserve(uuid4(), "op:c", estimate=0)
        with self.assertRaises(UnexpectedCharge) as caught:
            settle_from_usage(budget, reservation.id, card, usage.records)
        self.assertEqual(caught.exception.amount_micros, 250)
        self.assertEqual(caught.exception.route_id, "fake/default")
        # The spend is real and stays recorded.
        self.assertEqual(budget.spent_micros, 250)
        self.assertEqual(budget.reservations[reservation.id].actual_micros, 250)

    def test_mixed_batch_settles_metered_part_only(self):
        usage = UsageLedger()
        usage.record("plan", "fake", 100, 0, "provider")  # verified-zero route
        usage.record("specialist", "paid", 100, 40, "provider")  # metered route
        zero = _zero_route(route_id="fake/zero", feature="plan")
        paid = _route(route_id="paid/default", model="paid")
        card = RateCard(version="mix-v1", routes=(zero, paid))
        budget = BudgetLedger(limit_micros=10**6)
        reservation = budget.reserve(uuid4(), "op:m", estimate=1000)
        settled = settle_from_usage(budget, reservation.id, card, usage.records)
        self.assertEqual(settled.actual_micros, 400)  # only the metered record
        self.assertEqual(settled.charge_class, METERED)


class RouteIdSettlementTests(unittest.TestCase):
    """A usage record carrying a route_id settles through that exact
    route; a record without one keeps the legacy model+kind resolution."""

    def _settle(self, card, records, estimate=100_000):
        budget = BudgetLedger(limit_micros=10**9)
        reservation = budget.reserve(uuid4(), "op:r", estimate=estimate)
        return budget, reservation, settle_from_usage(
            budget, reservation.id, card, records)

    def test_route_id_disambiguates_same_model_on_two_routes(self):
        # Same model "fake": an any-feature route at 1000/0 and a
        # plan-specific route at 9000/0. Legacy resolution for a plan
        # record would pick the plan route; the record's route_id must
        # win and price the any-feature route instead.
        any_route = _route(route_id="fake/any", input_rate=Decimal("1000"),
                           output_rate=Decimal("0"))
        plan_route = _route(route_id="fake/plan", feature="plan",
                            input_rate=Decimal("9000"),
                            output_rate=Decimal("0"))
        card = RateCard(version="v1", routes=(any_route, plan_route))
        usage = UsageLedger()
        usage.record("plan", "fake", 1000, 0, "provider", route_id="fake/any")
        _, _, settled = self._settle(card, usage.records)
        self.assertEqual(settled.actual_micros, 1000)  # not 9000

    def test_legacy_record_without_route_id_still_settles_by_model_and_kind(self):
        plan_route = _route(route_id="fake/plan", feature="plan",
                            input_rate=Decimal("9000"),
                            output_rate=Decimal("0"))
        card = RateCard(version="v1", routes=(plan_route,))
        usage = UsageLedger()
        record = usage.record("plan", "fake", 100, 0, "provider")
        self.assertIsNone(record.route_id)
        _, _, settled = self._settle(card, usage.records)
        self.assertEqual(settled.actual_micros, 900)
        self.assertEqual(settled.charge_class, METERED)

    def test_unknown_route_id_fails_closed_before_money_moves(self):
        card = RateCard(version="v1", routes=(_route(),))
        usage = UsageLedger()
        usage.record("plan", "fake", 100, 0, "provider", route_id="no/such-route")
        budget = BudgetLedger(limit_micros=10**6)
        reservation = budget.reserve(uuid4(), "op:x", estimate=100)
        with self.assertRaises(UnknownRouteError):
            settle_from_usage(budget, reservation.id, card, usage.records)
        self.assertEqual(budget.spent_micros, 0)
        self.assertEqual(budget.reservations[reservation.id].status, "reserved")

    def test_verified_zero_route_id_provider_charge_is_recorded_then_raised(self):
        zero = _zero_route(route_id="fake/zero-route")
        card = RateCard(version="free-v1", routes=(zero,))
        usage = UsageLedger()
        usage.record("specialist", "fake", 100, 40, "provider",
                     provider_charge_micros=250, route_id="fake/zero-route")
        budget = BudgetLedger(limit_micros=10**6)
        reservation = budget.reserve(uuid4(), "op:z", estimate=0)
        with self.assertRaises(UnexpectedCharge) as caught:
            settle_from_usage(budget, reservation.id, card, usage.records)
        self.assertEqual(caught.exception.route_id, "fake/zero-route")
        self.assertEqual(caught.exception.amount_micros, 250)
        self.assertEqual(budget.spent_micros, 250)
        settled = budget.reservations[reservation.id]
        self.assertEqual(settled.actual_micros, 250)
        self.assertEqual(settled.charge_class, VERIFIED_ZERO)
        self.assertEqual(settled.rate_card_version, "free-v1")


# --- end-to-end campaign settlement ------------------------------------

def _fixture():
    fixture = load_synthetic_fixture()
    labels = {q: set(ids) for q, ids in fixture["relevance"].items()}
    return fixture["documents"], fixture["questions"], labels


def _frozen_campaign(service):
    documents, questions, labels = _fixture()
    campaign = service.create(CampaignSpec(
        workspace_id=WS, project_id=PR, objective="Beat baseline recall",
        hypothesis="Length normalization helps", candidate_limit=2,
        budget_limit_micros=1_000_000, minimum_gain=0.0,
        baseline_config={"bm25_b": 0.0}))
    service.freeze(campaign.id, workspace_id=WS, project_id=PR,
                   documents=documents, validation_queries=questions,
                   holdout_queries=questions, validation_labels=labels,
                   holdout_labels=labels,
                   candidates=[{"bm25_b": 0.0}, {"bm25_b": 0.75}])
    return campaign


def _recording_ranker(ledger, *, prompt=100, completion=40, charge=None):
    """The lexical ranker, plus one usage record per scoring call —
    standing in for a model-backed ranker whose adapter ledger the
    campaign settles from."""
    def rank(documents, queries, config):
        ledger.record("specialist", "fake", prompt, completion, "provider",
                      provider_charge_micros=charge)
        operator = LexicalOperator(documents, to_lexical(config))
        return {qid: operator.retrieve(query, limit=config.top_k)
                for qid, query in queries.items()}
    return rank


class CampaignSettlementTests(unittest.TestCase):
    def test_run_campaign_no_longer_accepts_a_caller_actual(self):
        params = inspect.signature(CampaignService.run_campaign).parameters
        self.assertNotIn("actual_micros", params)

    def test_metered_campaign_settles_at_the_card_number(self):
        service = CampaignService()
        campaign = _frozen_campaign(service)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        ledger = UsageLedger()
        card = RateCard(version="2026-01-v1", routes=(_route(),))
        report = service.run_campaign(
            campaign.id, workspace_id=WS, project_id=PR,
            ranker=_recording_ranker(ledger), estimate_micros=1000,
            usage_ledger=ledger, rate_card=card)
        self.assertIsNotNone(report)
        self.assertEqual(report.outcome, "verified_improvement")
        # 5 attempts (3 validation + 2 confirmation), each recording
        # 100 prompt / 40 completion on the metered route:
        # 5 * (2000*100/1000 + 5000*40/1000) = 5 * 400.
        self.assertEqual(report.spent_micros, 2000)
        settled = [r for r in campaign.budget.reservations.values()
                   if r.status == "settled"]
        self.assertEqual(len(settled), 5)
        self.assertTrue(all(r.rate_card_version == "2026-01-v1" for r in settled))
        self.assertTrue(all(r.charge_class == METERED for r in settled))

    def test_verified_zero_campaign_settles_at_zero_total(self):
        service = CampaignService()
        campaign = _frozen_campaign(service)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        ledger = UsageLedger()
        card = RateCard(version="free-v1", routes=(_zero_route(),))
        report = service.run_campaign(
            campaign.id, workspace_id=WS, project_id=PR,
            ranker=_recording_ranker(ledger), estimate_micros=1000,
            usage_ledger=ledger, rate_card=card)
        self.assertIsNotNone(report)
        self.assertEqual(report.outcome, "verified_improvement")
        self.assertEqual(report.spent_micros, 0)
        self.assertEqual(campaign.budget.spent_micros, 0)
        settled = [r for r in campaign.budget.reservations.values()
                   if r.status == "settled"]
        self.assertEqual(len(settled), 5)
        self.assertTrue(all(r.actual_micros == 0 for r in settled))
        self.assertTrue(all(r.charge_class == VERIFIED_ZERO for r in settled))

    def test_unexpected_charge_suspends_the_campaign(self):
        service = CampaignService()
        campaign = _frozen_campaign(service)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        ledger = UsageLedger()
        card = RateCard(version="free-v1", routes=(_zero_route(),))
        report = service.run_campaign(
            campaign.id, workspace_id=WS, project_id=PR,
            ranker=_recording_ranker(ledger, charge=250), estimate_micros=1000,
            usage_ledger=ledger, rate_card=card)
        self.assertIsNone(report)
        self.assertEqual(campaign.status, "failed")
        # The first attempt's charge is recorded into spend, not hidden.
        self.assertEqual(campaign.budget.spent_micros, 250)
        failures = [e for e in service.events_for(
            campaign.id, workspace_id=WS, project_id=PR)
            if e.event_type == "campaign.failed"]
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].payload["reason"],
                         "unexpected_charge_on_verified_zero_route")
        self.assertEqual(failures[0].payload["amount_micros"], 250)

    def test_usage_without_a_rate_card_fails_closed(self):
        service = CampaignService()
        campaign = _frozen_campaign(service)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        ledger = UsageLedger()
        report = service.run_campaign(
            campaign.id, workspace_id=WS, project_id=PR,
            ranker=_recording_ranker(ledger), estimate_micros=1000,
            usage_ledger=ledger, rate_card=None)
        self.assertIsNone(report)
        self.assertEqual(campaign.status, "failed")


if __name__ == "__main__":
    unittest.main()
