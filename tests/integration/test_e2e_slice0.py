"""Permanent integration gate (Agent H) — the principal's e2e_probe.py,
promoted from a throwaway script to named unittest cases.

Each test guards ONE seam from INTEGRATION-REVIEW.md / TARGET-ARCHITECTURE
§6 (gate G3). A test here is supposed to be RED while its seam is missing
and flip GREEN the slice the owning agent lands the wiring — never by
softening the assertion. Current expected state (Slice 0, after Agent A
landed the unified campaign core + thin-adapter API):

  GREEN  graph run produces usage            (probe A — seam already real)
  GREEN  candidate config converts           (probe E — WO-2 landed, C-2)
  GREEN  campaign through the real operator  (Agent A: service run wiring)
  GREEN  official evaluation records         (Agents A/C: C-6 writer wiring)
  GREEN  API campaign == service campaign    (Agent A: WO-1 / C-3 adapter)
  Slice 1 usage -> budget settlement         (WO-3 / C-5: settle_from_usage
         over intelligence/pricing.RateCard, threaded through
         run_campaign(usage_ledger=..., rate_card=...) — see the class
         below; E1 landed this during the Slice 1/2 round)

Fixtures are written against the FROZEN contracts as landed: campaigns
score only through CampaignService(evaluation_writer=...) with the
shared HoldoutRegistry (the campaigns-local Evaluator is deleted);
candidates are CandidateConfig dicts validated at freeze; the run entry
points are service.start(...) + service.run_campaign(...); API commands
require an Idempotency-Key (missing -> 400) with replay answered before
If-Match, and API start executes synchronously to a terminal state.

Run: PYTHONPATH=src python -m unittest tests.integration.test_e2e_slice0
"""

import time
import unittest
from uuid import UUID, uuid4

from research.agents.contracts import BaselineEvidence, ResearchScope
from research.agents.memory_store import InMemoryResearchTasks
from research.campaigns import CampaignService, CampaignSpec
from research.evaluation.smoke import load_synthetic_fixture
from research.experiments.config import CandidateConfig, to_lexical, validate_candidate
from research.experiments.retrieval import LexicalOperator
from research.intelligence.langchain import FakeResearchModels
from research.orchestration.checkpoints import thread_config
from research.orchestration.research import build_research_graph

WS, PR = uuid4(), uuid4()


def _fixture():
    fixture = load_synthetic_fixture()
    labels = {q: set(ids) for q, ids in fixture["relevance"].items()}
    return fixture["documents"], fixture["questions"], labels


def _ranker(documents, queries, config):
    """The campaigns<->experiments seam: a CandidateConfig (C-2) drives
    the REAL LexicalOperator through the canonical to_lexical converter
    — no hand-written config glue."""
    operator = LexicalOperator(documents, to_lexical(config))
    return {qid: operator.retrieve(q, limit=config.top_k) for qid, q in queries.items()}


def _spec(**overrides):
    fields = dict(workspace_id=WS, project_id=PR, objective="Beat baseline recall",
                  hypothesis="Length normalization helps", candidate_limit=2,
                  budget_limit_micros=1_000_000, minimum_gain=0.0,
                  baseline_config={"bm25_b": 0.0})
    fields.update(overrides)
    return CampaignSpec(**fields)


def _frozen_campaign(service):
    documents, questions, labels = _fixture()
    campaign = service.create(_spec())
    service.freeze(campaign.id, workspace_id=WS, project_id=PR, documents=documents,
                   validation_queries=questions, holdout_queries=questions,
                   validation_labels=labels, holdout_labels=labels,
                   candidates=[{"bm25_b": 0.0}, {"bm25_b": 0.75}])
    return campaign


class GraphUsageSeamTests(unittest.TestCase):
    """Probe A — intelligence <-> orchestration: the callable seam is real
    and a graph run records model usage on the adapter's ledger."""

    def test_fake_model_graph_run_produces_usage(self):
        models = FakeResearchModels()
        scope = ResearchScope(workspace_id=WS, project_id=PR, campaign_id=uuid4())
        run_id = uuid4()
        graph = build_research_graph(
            scope=scope, run_id=run_id, objective="Improve retrieval on the fixture.",
            baseline=BaselineEvidence(recall_at_10=0.667, mrr_at_10=0.667, question_count=3),
            plan_research=models.plan, run_specialist=models.run_specialist,
            model_profiles={"research": "fake", "reasoning": "fake"},
            allowed_tools=frozenset({"get_baseline"}), specialist_max_tokens=2000,
            task_store=InMemoryResearchTasks())
        out = graph.invoke({"results": {}}, thread_config(run_id))
        self.assertTrue(out["results"], "graph returned no specialist results")
        for result in out["results"].values():
            self.assertEqual(result["status"], "completed")
        self.assertGreaterEqual(len(models.ledger.records), 1,
                                "graph run recorded no usage on the adapter ledger")
        self.assertGreater(models.ledger.total_tokens, 0,
                           "graph run recorded zero total tokens")


class CampaignOperatorSeamTests(unittest.TestCase):
    """Probe B — campaigns <-> experiments: a full campaign scored through
    the REAL LexicalOperator, baseline -> candidate -> sealed holdout,
    driven through the frozen service entry points (freeze validates the
    CandidateConfig candidates, start queues, run_campaign executes)."""

    def test_full_campaign_through_real_operator_scores_baseline_to_candidate(self):
        service = CampaignService()
        campaign = _frozen_campaign(service)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      ranker=_ranker,
                                      estimate_micros=1000)
        self.assertIsNotNone(report, "run_campaign returned no report")
        self.assertEqual(report.outcome, "verified_improvement")
        self.assertAlmostEqual(report.baseline_recall_at_10, 0.667, places=3)
        self.assertEqual(report.winner_config,
                         validate_candidate({"bm25_b": 0.75}).model_dump(mode="json"))
        self.assertTrue(report.verify_fingerprint(), "campaign report fingerprint does not verify")
        # 5 attempts (baseline+candidate0+candidate1 validation, baseline+winner
        # holdout). No usage ledger or rate card is supplied here, so per the
        # landed C-5 settlement every attempt settles at 0 — money is derived
        # from recorded usage only (card-priced settlement is pinned by
        # UsageSettlementSeamTests below).
        self.assertEqual(report.spent_micros, 0)


class OfficialEvaluationSeamTests(unittest.TestCase):
    """Probe C + WO-4 — campaigns <-> evaluation (C-6): a campaign run must
    leave OFFICIAL records in the evaluation writer, not only a private
    report. Frozen contract as landed: the service takes the writer at
    construction (CampaignService(evaluation_writer=...)), registers UUID
    attempts, and the writer records their scores; the holdout is
    consumed through the shared HoldoutRegistry."""

    def test_campaign_run_produces_official_evaluation_records(self):
        from research.evaluation.records import InMemoryEvaluationWriter

        writer = InMemoryEvaluationWriter()
        service = CampaignService(evaluation_writer=writer)
        campaign = _frozen_campaign(service)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      estimate_micros=1000)
        self.assertIsNotNone(report, "run_campaign returned no report")
        experiment_ids = [campaign.baseline_experiment_id, *campaign.candidate_experiment_ids]
        records = [record for experiment_id in experiment_ids
                   for record in writer.evaluations_for(WS, PR, campaign.id, experiment_id)]
        self.assertGreaterEqual(
            len(records), 1,
            "campaign run produced zero official evaluation records (C-6 seam missing)")
        for record in records:
            self.assertIsInstance(record.attempt_id, UUID)
            self.assertIn(record.stage, ("validation", "confirmation"))


class ApiCampaignIdentitySeamTests(unittest.TestCase):
    """Probe D + WO-1 — api <-> campaigns (C-3): the API is a thin adapter
    over CampaignService. A campaign created through the API is the SAME
    campaign the service holds, and an API command moves the service's
    state machine — there is no second campaign universe. Commands
    REQUIRE an Idempotency-Key (missing -> 400), a replay is answered
    before the If-Match check, and API start executes synchronously
    through run_campaign, so the queued -> running -> finalizing ->
    completed events land in the service's C-4 log."""

    def test_api_created_campaign_is_the_same_campaign_the_service_ran(self):
        from fastapi.testclient import TestClient

        from research.api import Hs256Verifier, create_app, sign_hs256_token

        service = CampaignService()
        verifier = Hs256Verifier("gate-secret", "https://idp.local/realms/recursion", "recursion-api")
        client = TestClient(create_app(verifier, service=service))
        token = sign_hs256_token("gate-secret", {
            "iss": "https://idp.local/realms/recursion", "aud": "recursion-api",
            "sub": "alice", "name": "alice", "exp": int(time.time()) + 3600,
            "workspaces": []})
        headers = {"Authorization": f"Bearer {token}"}
        ws = client.post("/api/v1/workspaces", headers=headers, json={"name": "gate-ws"})
        self.assertEqual(ws.status_code, 201, ws.text)
        ws_id = ws.json()["id"]
        pr = client.post(f"/api/v1/workspaces/{ws_id}/projects", headers=headers,
                         json={"name": "gate-proj"})
        self.assertEqual(pr.status_code, 201, pr.text)
        pr_id = pr.json()["id"]
        base = f"/api/v1/workspaces/{ws_id}/projects/{pr_id}/campaigns"
        scope = {"workspace_id": UUID(ws_id), "project_id": UUID(pr_id)}
        created = client.post(base, headers=headers,
                              json={"objective": "Beat baseline recall",
                                    "hypothesis": "Length normalization helps",
                                    "candidate_limit": 2, "budget_limit_micros": 1000000,
                                    "minimum_gain": 0.0})
        self.assertEqual(created.status_code, 201, created.text)
        campaign_id = UUID(created.json()["id"])
        self.assertIn(campaign_id, service.campaigns,
                      "API-created campaign does not exist in CampaignService (parallel store)")
        view = client.get(f"{base}/{campaign_id}", headers=headers)
        self.assertEqual(view.status_code, 200, view.text)
        self.assertEqual(view.json()["status"],
                         service.campaigns[campaign_id].status,
                         "API status disagrees with the service's state machine")

        fixture = load_synthetic_fixture()
        freeze_payload = {
            "documents": fixture["documents"],
            "validation_queries": fixture["questions"],
            "holdout_queries": fixture["questions"],
            "validation_labels": fixture["relevance"],
            "holdout_labels": fixture["relevance"],
            "candidates": [{"bm25_b": 0.0}, {"bm25_b": 0.75}],
        }
        # Commands REQUIRE an Idempotency-Key: without one -> 400, even
        # with a valid If-Match.
        no_key = client.post(f"{base}/{campaign_id}/freeze",
                             headers={**headers, "If-Match": '"1"'},
                             json=freeze_payload)
        self.assertEqual(no_key.status_code, 400, no_key.text)
        self.assertEqual(service.campaigns[campaign_id].status, "draft",
                         "a keyless command moved the service campaign")

        frozen = client.post(f"{base}/{campaign_id}/freeze",
                             headers={**headers, "Idempotency-Key": "gate-freeze",
                                      "If-Match": '"1"'},
                             json=freeze_payload)
        self.assertEqual(frozen.status_code, 202, frozen.text)

        started = client.post(f"{base}/{campaign_id}/start",
                              headers={**headers, "Idempotency-Key": "gate-start",
                                       "If-Match": '"2"'})
        self.assertEqual(started.status_code, 202, started.text)
        # API start executes synchronously: the service campaign is in a
        # terminal state, not merely out of draft. (The API create
        # contract has no baseline_config, so the baseline is the
        # canonical default bm25_b=0.75 — the fixture's best config —
        # and the honest outcome is no_verified_improvement; the
        # verified_improvement path is proven at service level above.)
        campaign = service.campaigns[campaign_id]
        self.assertEqual(campaign.status, "completed")
        self.assertEqual(started.json()["status"], "completed")
        self.assertEqual(started.json()["outcome"], "no_verified_improvement")
        event_types = [event.event_type for event in
                       service.events_for(campaign_id, **scope)]
        for expected in ("campaign.queued", "campaign.started",
                         "campaign.finalizing", "campaign.completed"):
            self.assertIn(expected, event_types,
                          f"{expected} missing from the service event log")
        positions = [event_types.index(expected) for expected in
                     ("campaign.queued", "campaign.started",
                      "campaign.finalizing", "campaign.completed")]
        self.assertEqual(positions, sorted(positions),
                         "lifecycle events are out of order in the service log")

        # Replay is answered BEFORE If-Match: the same key with the now
        # stale ETag returns the stored response instead of a 412, and
        # nothing re-executes.
        revision_after_start = campaign.revision
        replay = client.post(f"{base}/{campaign_id}/start",
                             headers={**headers, "Idempotency-Key": "gate-start",
                                      "If-Match": '"2"'})
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertEqual(replay.json(), started.json())
        self.assertEqual(campaign.revision, revision_after_start,
                         "an idempotent replay re-executed the command")


class CandidateConfigSeamTests(unittest.TestCase):
    """Probe E — the config seam after WO-2 (C-2, ratified): a candidate
    dict validates into the canonical CandidateConfig and converts to the
    operator's config with no hand-written glue; a typo'd key fails loudly
    instead of silently running the baseline."""

    def test_candidate_config_converts_without_handwritten_glue(self):
        config = validate_candidate({"retrieval_mode": "bm25", "bm25_b": 0.75})
        self.assertIsInstance(config, CandidateConfig)
        lexical = to_lexical(config)
        self.assertTrue(lexical.normalize_length)
        baseline = to_lexical(validate_candidate({"retrieval_mode": "bm25", "bm25_b": 0.0}))
        self.assertFalse(baseline.normalize_length)
        with self.assertRaises(Exception, msg="typo'd candidate key was silently accepted"):
            validate_candidate({"retrieval_mode": "bm25", "bm25_bb": 0.75})

class UsageSettlementSeamTests(unittest.TestCase):
    """Probe A+B money seam — WO-3 / C-5 (Slice 1): token usage settles
    through the versioned rate card — campaigns/budget.settle_from_usage
    over intelligence/pricing.RateCard — never through a caller-supplied
    actual. As landed by E1 (this round): settle_from_usage(budget,
    reservation_id, card, records) prices each record through the card
    (Decimal rates, ceiling PER RECORD, verified_zero at exactly 0,
    unpriced routes fail closed with UnknownRouteError) and stamps the
    reservation with the card version + charge class; run_campaign
    threads (usage_ledger, rate_card) and each attempt settles from the
    records appended while it ran. With no ledger an attempt settles
    at 0; usage without a card is an error, never a silent 0.
    """

    def test_failed_ranker_still_settles_captured_usage(self):
        from research.intelligence.usage import UsageLedger

        usage = UsageLedger()
        service = CampaignService()
        campaign = _frozen_campaign(service)

        def rank(*args):
            with usage.capture():
                usage.record("specialist", "gate-model-a", 200, 100, "provider", route_id="a-metered")
            raise RuntimeError("ranking failed after a metered call")

        service.start(campaign.id, workspace_id=campaign.workspace_id, project_id=campaign.project_id)
        service.run_campaign(
            campaign.id, workspace_id=campaign.workspace_id, project_id=campaign.project_id,
            ranker=rank, estimate_micros=1000, usage_ledger=usage, rate_card=self._metered_card())
        self.assertEqual(campaign.status, "failed")
        self.assertEqual(campaign.budget.spent_micros, 400)
        self.assertEqual(campaign.budget.reserved_micros, 0)

    def test_unknown_dispatch_charge_stays_reserved_after_failure(self):
        from research.intelligence.gateway_errors import ProviderDispatchError
        from research.intelligence.usage import UsageLedger

        service = CampaignService()
        campaign = _frozen_campaign(service)

        def rank(*args):
            raise ProviderDispatchError("dispatch finished without a usage receipt")

        service.start(campaign.id, workspace_id=campaign.workspace_id, project_id=campaign.project_id)
        service.run_campaign(
            campaign.id, workspace_id=campaign.workspace_id, project_id=campaign.project_id,
            ranker=rank, estimate_micros=1000, usage_ledger=UsageLedger(), rate_card=self._metered_card())
        self.assertEqual(campaign.status, "failed")
        self.assertEqual(campaign.budget.reserved_micros, 1000)
        self.assertEqual([row.status for row in campaign.budget.reservations.values()], ["uncertain"])

    def _route(self, route_id, model, charge_class, in_rate, out_rate):
        from datetime import datetime, timezone
        from decimal import Decimal

        from research.intelligence.pricing import RouteRate

        t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
        return RouteRate(
            route_id=route_id, provider="gate-provider", model=model,
            feature=None, charge_class=charge_class,
            input_micros_per_1k_tokens=Decimal(in_rate),
            output_micros_per_1k_tokens=Decimal(out_rate),
            valid_from=t0, valid_to=None, verified_at=t0,
            evidence_ref=f"gate-evidence:{route_id}")

    def _card(self, *routes):
        from research.intelligence.pricing import RateCard

        return RateCard(version="gate-card-v1", routes=tuple(routes))

    def _metered_card(self):
        return self._card(
            self._route("a-metered", "gate-model-a", "metered", "1000", "2000"),
            self._route("b-metered", "gate-model-b", "metered", "1500", "500"),
            self._route("free-route", "gate-model-free", "verified_zero", "0", "0"))

    def _usage_ranker(self, usage_ledger, model_id, prompt_tokens, completion_tokens):
        """A ranker that records model usage while it works, the way a
        model-backed ranker would — the records are what settlement
        prices, attempt by attempt."""
        def rank(documents, queries, config):
            usage_ledger.record("specialist", model_id, prompt_tokens,
                                completion_tokens, "provider")
            return _ranker(documents, queries, config)
        return rank

    def test_settle_from_usage_matches_rate_card_math(self):
        from research.campaigns.budget import BudgetLedger, settle_from_usage
        from research.intelligence.usage import UsageLedger

        usage = UsageLedger()
        usage.record("plan", "gate-model-a", 1500, 500, "provider")
        usage.record("specialist", "gate-model-a", 1, 1, "provider")
        usage.record("specialist", "gate-model-b", 1, 1, "provider")
        budget = BudgetLedger(limit_micros=1_000_000)
        reservation = budget.reserve(uuid4(), "gate:settle-math", 10_000)
        settled = settle_from_usage(budget, reservation.id,
                                    self._metered_card(), usage.records)
        # Independent recomputation, ceiling per record:
        #   a/plan:       (1000*1500 + 2000*500) / 1000 = 2500
        #   a/specialist: (1000*1    + 2000*1)   / 1000 = 3
        #   b/specialist: (1500*1    + 500*1)    / 1000 = 2
        # A per-component ceiling would price the last record at 3, not
        # 2; pricing.quote() rounds per call and C-5 says "ceiling per
        # record" — the gate pins the per-record reading.
        self.assertEqual(budget.spent_micros, 2505)
        self.assertEqual(settled.actual_micros, 2505)
        self.assertEqual(settled.rate_card_version, "gate-card-v1",
                         "settled reservation carries no rate-card provenance")
        self.assertEqual(settled.charge_class, "metered")

    def test_settle_from_usage_verified_zero_is_exactly_zero(self):
        from research.campaigns.budget import BudgetLedger, settle_from_usage
        from research.intelligence.usage import UsageLedger

        usage = UsageLedger()
        usage.record("plan", "gate-model-free", 120_000, 30_000, "provider")
        usage.record("specialist", "gate-model-free", 999, 1, "estimate")
        budget = BudgetLedger(limit_micros=1_000_000)
        reservation = budget.reserve(uuid4(), "gate:settle-zero", 10_000)
        settled = settle_from_usage(budget, reservation.id,
                                    self._metered_card(), usage.records)
        self.assertEqual(budget.spent_micros, 0,
                         "a verified_zero route settled at a non-zero amount")
        self.assertEqual(settled.actual_micros, 0)
        self.assertEqual(settled.charge_class, "verified_zero")

    def test_settle_from_usage_unpriced_model_fails_closed(self):
        from research.campaigns.budget import BudgetLedger, settle_from_usage
        from research.intelligence.pricing import UnknownRouteError
        from research.intelligence.usage import UsageLedger

        usage = UsageLedger()
        usage.record("plan", "gate-model-unpriced", 10, 10, "provider")
        budget = BudgetLedger(limit_micros=1_000_000)
        reservation = budget.reserve(uuid4(), "gate:settle-unpriced", 10_000)
        with self.assertRaises(UnknownRouteError,
                               msg="unpriced usage was silently priced (0?) "
                                   "instead of failing closed"):
            settle_from_usage(budget, reservation.id,
                              self._metered_card(), usage.records)
        self.assertEqual(budget.spent_micros, 0,
                         "a failed-closed settlement still moved money")
        self.assertEqual(budget.reservations[reservation.id].status, "reserved",
                         "a failed-closed settlement consumed the reservation")

    def test_fake_adapter_usage_settles_at_rate_card_number(self):
        """Drive the research graph through FakeResearchModels (the
        probe A seam); the adapter's REAL recorded usage then settles —
        through the one settlement path — at the rate-card conversion
        of its actual records, recomputed independently here. Not a
        caller-supplied constant: the old world settled 5 x 900."""
        import math

        from research.campaigns.budget import BudgetLedger, settle_from_usage

        models = FakeResearchModels()
        scope = ResearchScope(workspace_id=WS, project_id=PR, campaign_id=uuid4())
        run_id = uuid4()
        graph = build_research_graph(
            scope=scope, run_id=run_id, objective="Improve retrieval on the fixture.",
            baseline=BaselineEvidence(recall_at_10=0.667, mrr_at_10=0.667, question_count=3),
            plan_research=models.plan, run_specialist=models.run_specialist,
            model_profiles={"research": "fake", "reasoning": "fake"},
            allowed_tools=frozenset({"get_baseline"}), specialist_max_tokens=2000,
            task_store=InMemoryResearchTasks())
        out = graph.invoke({"results": {}}, thread_config(run_id))
        self.assertTrue(out["results"], "graph returned no specialist results")
        records = models.ledger.records
        self.assertGreaterEqual(len(records), 1, "fake adapter recorded no usage")
        routes = [self._route(f"fake-{i}", model_id, "metered", "1000", "2000")
                  for i, model_id in enumerate(sorted({r.model_id for r in records}))]
        expected = sum(
            math.ceil((1000 * r.prompt_tokens + 2000 * r.completion_tokens) / 1000)
            for r in records)
        self.assertGreater(expected, 0, "fake adapter usage priced to zero on a metered card")
        budget = BudgetLedger(limit_micros=1_000_000)
        reservation = budget.reserve(uuid4(), "gate:settle-fake", 1_000_000)
        settle_from_usage(budget, reservation.id, self._card(*routes), records)
        self.assertEqual(budget.spent_micros, expected,
                         "settlement disagrees with the rate-card conversion "
                         "of the fake adapter's recorded usage")

    def test_run_campaign_no_longer_accepts_actual_micros(self):
        import inspect

        params = inspect.signature(CampaignService.run_campaign).parameters
        self.assertNotIn(
            "actual_micros", params,
            "C-5 / WO-3: run_campaign still accepts a caller-supplied "
            "actual; settlement must come from usage via the rate card")

    def test_campaign_report_spent_equals_rate_card_conversion(self):
        """Report level: a campaign whose ranker records usage settles
        its report at the card conversion of that usage — 5 attempts x
        ((1000*100 + 2000*50) / 1000) = 5 x 200 = 1000 micros — not at
        the old caller constant (5 x 900 = 4500) and not at the
        reservation estimates."""
        from research.intelligence.usage import UsageLedger

        service = CampaignService()
        campaign = _frozen_campaign(service)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        usage = UsageLedger()
        report = service.run_campaign(
            campaign.id, workspace_id=WS, project_id=PR,
            ranker=self._usage_ranker(usage, "gate-model-a", 100, 50),
            estimate_micros=1000, usage_ledger=usage,
            rate_card=self._metered_card())
        self.assertIsNotNone(report, "run_campaign returned no report")
        self.assertEqual(report.outcome, "verified_improvement")
        self.assertEqual(report.spent_micros, 1000,
                         "report spent is not the rate-card conversion "
                         "of the usage the run recorded")
        stamped = [r for r in campaign.budget.reservations.values()
                   if r.rate_card_version is not None]
        self.assertEqual(len(stamped), 5,
                         "not every settled reservation carries the "
                         "rate-card version (C-5 provenance)")

    def test_verified_zero_campaign_settles_at_exactly_zero(self):
        """A campaign run entirely on a verified_zero route completes
        normally and its report settles at exactly 0 micros, with the
        zero charge class stamped on its reservations."""
        from research.intelligence.usage import UsageLedger

        service = CampaignService()
        campaign = _frozen_campaign(service)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        usage = UsageLedger()
        report = service.run_campaign(
            campaign.id, workspace_id=WS, project_id=PR,
            ranker=self._usage_ranker(usage, "gate-model-free", 5000, 2500),
            estimate_micros=1000, usage_ledger=usage,
            rate_card=self._metered_card())
        self.assertIsNotNone(report, "run_campaign returned no report")
        self.assertEqual(report.outcome, "verified_improvement")
        self.assertEqual(report.spent_micros, 0,
                         "a verified-zero campaign settled at a non-zero amount")
        classes = {r.charge_class for r in campaign.budget.reservations.values()}
        self.assertEqual(classes, {"verified_zero"})


if __name__ == "__main__":
    unittest.main()
