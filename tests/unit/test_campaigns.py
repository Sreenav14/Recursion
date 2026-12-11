"""Campaign core (Slice 0 unification): one C-1 lifecycle, C-4 events,
C-5 budget rules, scoped jobs, C-2 freeze validation, C-6 scoring
through the evaluator's writer + shared holdout registry, and the
AUDIT M4 token-budget regression.
"""

import unittest
from uuid import uuid4

from pydantic import ValidationError

from research.campaigns import (
    BudgetDenied, BudgetLedger, CampaignService, CampaignSpec, JobQueue,
    UnknownCampaign,
)
from research.campaigns.state import EVENT_TYPES, STATES, TRANSITIONS, InvalidTransition, next_state
from research.evaluation.registry import HoldoutRegistry
from research.experiments.candidate import CandidateRanker, UnsupportedCandidate
from research.experiments.config import CandidateConfig

from .campaign_fixture import load_campaign_fixture

WS, PR = uuid4(), uuid4()


def _fixture():
    fixture = load_campaign_fixture()
    labels = {q: set(ids) for q, ids in fixture["relevance"].items()}
    return fixture["documents"], fixture["questions"], labels


def _spec(**overrides):
    fields = dict(workspace_id=WS, project_id=PR, objective="Beat baseline recall",
                  hypothesis="Length normalization helps", candidate_limit=2,
                  budget_limit_micros=1_000_000, minimum_gain=0.0,
                  baseline_config={"bm25_b": 0.0})
    fields.update(overrides)
    return CampaignSpec(**fields)


def _frozen(service, spec=None, candidates=({"bm25_b": 0.0}, {"bm25_b": 0.75}),
            rate_card=None):
    documents, questions, labels = _fixture()
    campaign = service.create(spec or _spec())
    service.freeze(campaign.id, workspace_id=WS, project_id=PR, documents=documents,
                   validation_queries=questions, holdout_queries=questions,
                   validation_labels=labels, holdout_labels=labels,
                   candidates=list(candidates), rate_card=rate_card)
    return campaign


def _lexical_ranker(documents, queries, config):
    from research.experiments.config import to_lexical
    from research.experiments.retrieval import LexicalOperator
    operator = LexicalOperator(documents, to_lexical(config))
    return {q: operator.retrieve(text, limit=10) for q, text in queries.items()}


def _run(service, campaign, **kwargs):
    service.start(campaign.id, workspace_id=WS, project_id=PR)
    kwargs.setdefault("estimate_micros", 1000)
    return service.run_campaign(campaign.id, workspace_id=WS, project_id=PR, **kwargs)


class StateMachineTests(unittest.TestCase):
    def test_pause_at_claim_boundary_prevents_first_attempt(self):
        from unittest.mock import patch

        service = CampaignService()
        campaign = _frozen(service)
        transition = service._transition

        def pause_when_claimed(record, action, *args, **kwargs):
            result = transition(record, action, *args, **kwargs)
            if action == "claim":
                service.pause(record.id, workspace_id=WS, project_id=PR)
            return result

        ranking_started = []

        def rank(*args):
            ranking_started.append(True)
            return _lexical_ranker(*args)

        with patch.object(service, "_transition", side_effect=pause_when_claimed):
            self.assertIsNone(_run(service, campaign, ranker=rank))
        self.assertEqual(campaign.status, "paused")
        self.assertFalse(campaign.executing)
        self.assertEqual(ranking_started, [])

    def test_campaign_control_model(self):
        # Freeze the public control contract independently of the production transition table.
        expected = {
            "draft": {"freeze": "draft", "start": "queued", "cancel": "cancelling"},
            "queued": {"claim": "running", "cancel": "cancelling", "fail": "failed"},
            "running": {"pause": "pausing", "request_approval": "awaiting_approval",
                        "finalize": "finalizing", "cancel": "cancelling", "fail": "failed"},
            "pausing": {"reconcile_pause": "paused", "cancel": "cancelling", "fail": "failed"},
            "paused": {"resume": "queued", "cancel": "cancelling", "fail": "failed"},
            "awaiting_approval": {"approve": "queued", "reject_approval": "paused",
                                  "cancel": "cancelling", "fail": "failed"},
            "finalizing": {"complete": "completed", "cancel": "cancelling", "fail": "failed"},
            "cancelling": {"settle_cancel": "cancelled", "fail": "failed"},
            "cancelled": {}, "completed": {}, "failed": {},
        }
        actions = {action for edges in expected.values() for action in edges}
        self.assertEqual(set(STATES), set(expected))
        self.assertEqual(set(EVENT_TYPES), actions)
        self.assertEqual(set(TRANSITIONS), actions)
        self.assertEqual({state for edges in TRANSITIONS.values() for state in edges}, set(expected) - {
            "cancelled", "completed", "failed",
        })
        for state, edges in expected.items():
            for action in sorted(actions):
                with self.subTest(state=state, action=action):
                    if action in edges:
                        self.assertEqual(next_state(state, action), edges[action])
                    else:
                        with self.assertRaises(InvalidTransition):
                            next_state(state, action)

    def test_happy_path_transitions(self):
        state = "draft"
        for action, expected in [("freeze", "draft"), ("start", "queued"),
                                 ("claim", "running"), ("finalize", "finalizing"),
                                 ("complete", "completed")]:
            state = next_state(state, action)
            self.assertEqual(state, expected)

    def test_pause_resume_and_approval_paths(self):
        self.assertEqual(next_state("running", "pause"), "pausing")
        self.assertEqual(next_state("pausing", "reconcile_pause"), "paused")
        self.assertEqual(next_state("paused", "resume"), "queued")
        self.assertEqual(next_state("running", "request_approval"), "awaiting_approval")
        self.assertEqual(next_state("awaiting_approval", "approve"), "queued")
        self.assertEqual(next_state("awaiting_approval", "reject_approval"), "paused")

    def test_cancel_from_any_nonterminal_and_terminal_lockout(self):
        for state in ("draft", "queued", "running", "pausing", "paused",
                      "awaiting_approval", "finalizing"):
            self.assertEqual(next_state(state, "cancel"), "cancelling")
        self.assertEqual(next_state("cancelling", "settle_cancel"), "cancelled")
        for terminal in ("completed", "failed", "cancelled"):
            for action in ("start", "pause", "resume", "cancel", "complete", "fail"):
                with self.assertRaises(InvalidTransition):
                    next_state(terminal, action)

    def test_no_frozen_state_and_no_direct_draft_to_running(self):
        with self.assertRaises(InvalidTransition):
            next_state("draft", "claim")
        with self.assertRaises(InvalidTransition):
            next_state("frozen", "start")  # 'frozen' is not a state (CR-02)


class LifecycleTests(unittest.TestCase):
    def test_unsupported_retrieval_mode_cannot_freeze_a_campaign(self):
        service = CampaignService()
        with self.assertRaisesRegex(UnsupportedCandidate, "semantic embedder"):
            _frozen(service, candidates=[{"retrieval_mode": "vector"}])
        campaign = next(iter(service.campaigns.values()))
        self.assertFalse(campaign.frozen)

    def test_candidate_ranking_applies_bm25_weight_and_deduplicates_chunks(self):
        documents, queries, _ = _fixture()
        rank = CandidateRanker()
        rankings = [rank(documents, queries, CandidateConfig(bm25_b=b))["q1"]
                    for b in (0.25, 0.75)]
        self.assertNotIn("restore", rankings[0])
        self.assertIn("restore", rankings[1])
        results = rank({"a": "backup " * 200, "b": "backup"}, {"q": "backup"},
                       CandidateConfig(chunk_size=128, chunk_overlap=16))
        self.assertCountEqual(results["q"], ["a", "b"])

    def test_full_run_verifies_improvement_and_writes_official_records(self):
        service = CampaignService()
        campaign = _frozen(service)
        report = _run(service, campaign)
        self.assertEqual(campaign.status, "completed")
        self.assertEqual(campaign.outcome, "verified_improvement")
        self.assertIsNotNone(report)
        self.assertAlmostEqual(report.baseline_recall_at_10, 0.667, places=3)
        self.assertAlmostEqual(report.baseline_validation_recall_at_10, 0.667, places=3)
        self.assertEqual(report.winner_holdout_recall_at_10, 1.0)
        self.assertEqual(report.winner_config["bm25_b"], 0.75)
        # C-5: with no usage ledger supplied, attempts record no model
        # usage and settle at exactly 0 (settlement-from-usage with a
        # real ledger + rate card is pinned in the integration seams).
        self.assertEqual(report.spent_micros, 0)
        self.assertTrue(report.verify_fingerprint())
        records = service.evaluation_writer.evaluations_for(WS, PR, campaign.id,
                                                            campaign.candidate_experiment_ids[1])
        self.assertEqual({r.stage for r in records}, {"validation", "confirmation"})
        events = service.events_for(campaign.id, workspace_id=WS, project_id=PR)
        self.assertEqual([e.sequence for e in events], list(range(1, len(events) + 1)))
        self.assertEqual(events[0].event_type, "campaign.created")
        self.assertEqual(events[-1].event_type, "report.published")
        self.assertIn("campaign.completed", [e.event_type for e in events])

    def test_no_improvement_skips_holdout(self):
        service = CampaignService()
        campaign = _frozen(service, candidates=[{"bm25_b": 0.0}])
        report = _run(service, campaign)
        self.assertEqual(report.outcome, "no_verified_improvement")
        self.assertIsNone(report.winner_holdout_recall_at_10)
        from research.campaigns.finalization import holdout_digest
        self.assertFalse(service.holdout_registry.consumed(WS, holdout_digest(campaign)))

    def test_budget_denial_finalizes_inconclusive(self):
        service = CampaignService()
        campaign = _frozen(service, spec=_spec(budget_limit_micros=500))
        report = _run(service, campaign)
        self.assertEqual(campaign.status, "completed")
        self.assertEqual(report.outcome, "inconclusive")
        self.assertEqual(report.spent_micros, 0)

    def test_start_requires_freeze(self):
        service = CampaignService()
        campaign = service.create(_spec())
        with self.assertRaises(ValueError):
            service.start(campaign.id, workspace_id=WS, project_id=PR)

    def test_cancel_from_draft_and_terminal_lockout(self):
        service = CampaignService()
        campaign = _frozen(service)
        service.cancel(campaign.id, workspace_id=WS, project_id=PR)
        self.assertEqual(campaign.status, "cancelled")
        types = [e.event_type for e in service.events_for(
            campaign.id, workspace_id=WS, project_id=PR)]
        self.assertEqual(types[-2:], ["campaign.cancelling", "campaign.cancelled"])
        with self.assertRaises(InvalidTransition):
            service.cancel(campaign.id, workspace_id=WS, project_id=PR)

    def test_pause_mid_run_then_resume_completes(self):
        service = CampaignService()
        campaign = _frozen(service)
        calls = {"n": 0}

        def pausing_ranker(documents, queries, config):
            calls["n"] += 1
            if calls["n"] == 1:
                service.pause(campaign.id, workspace_id=WS, project_id=PR)
            from research.experiments.config import to_lexical
            from research.experiments.retrieval import LexicalOperator
            operator = LexicalOperator(documents, to_lexical(config))
            return {q: operator.retrieve(text, limit=10) for q, text in queries.items()}

        service.start(campaign.id, workspace_id=WS, project_id=PR)
        result = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      ranker=pausing_ranker, estimate_micros=100)
        self.assertIsNone(result)
        self.assertEqual(campaign.status, "paused")
        service.resume(campaign.id, workspace_id=WS, project_id=PR)
        self.assertEqual(campaign.status, "queued")
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      estimate_micros=100)
        self.assertEqual(campaign.status, "completed")
        self.assertEqual(report.outcome, "verified_improvement")

    def test_approval_requested_mid_run_then_approved(self):
        service = CampaignService()
        campaign = _frozen(service)
        calls = {"n": 0}

        def approving_ranker(documents, queries, config):
            calls["n"] += 1
            if calls["n"] == 1:
                service.request_approval(campaign.id, workspace_id=WS, project_id=PR)
            from research.experiments.config import to_lexical
            from research.experiments.retrieval import LexicalOperator
            operator = LexicalOperator(documents, to_lexical(config))
            return {q: operator.retrieve(text, limit=10) for q, text in queries.items()}

        service.start(campaign.id, workspace_id=WS, project_id=PR)
        result = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      ranker=approving_ranker, estimate_micros=100)
        self.assertIsNone(result)
        self.assertEqual(campaign.status, "awaiting_approval")
        service.decide_approval(campaign.id, workspace_id=WS, project_id=PR, approved=True)
        self.assertEqual(campaign.status, "queued")
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      estimate_micros=100)
        self.assertEqual(report.outcome, "verified_improvement")

    def test_scope_mismatch_is_unknown_campaign(self):
        service = CampaignService()
        campaign = service.create(_spec())
        with self.assertRaises(UnknownCampaign):
            service.get(campaign.id, workspace_id=uuid4(), project_id=PR)
        with self.assertRaises(UnknownCampaign):
            service.get(uuid4(), workspace_id=WS, project_id=PR)


class FreezeValidationTests(unittest.TestCase):
    def test_typoed_candidate_key_fails_at_freeze(self):
        service = CampaignService()
        documents, questions, labels = _fixture()
        campaign = service.create(_spec())
        with self.assertRaises(ValidationError):
            service.freeze(campaign.id, workspace_id=WS, project_id=PR,
                           documents=documents, validation_queries=questions,
                           holdout_queries=questions, validation_labels=labels,
                           holdout_labels=labels, candidates=[{"bm25_bb": 0.75}])
        self.assertFalse(campaign.frozen)

    def test_legacy_normalize_length_key_fails_at_freeze(self):
        service = CampaignService()
        documents, questions, labels = _fixture()
        campaign = service.create(_spec())
        with self.assertRaises(ValidationError):
            service.freeze(campaign.id, workspace_id=WS, project_id=PR,
                           documents=documents, validation_queries=questions,
                           holdout_queries=questions, validation_labels=labels,
                           holdout_labels=labels, candidates=[{"normalize_length": True}])

    def test_candidate_limit_and_refreeze(self):
        service = CampaignService()
        documents, questions, labels = _fixture()
        campaign = service.create(_spec(candidate_limit=1))
        with self.assertRaises(ValueError):
            service.freeze(campaign.id, workspace_id=WS, project_id=PR,
                           documents=documents, validation_queries=questions,
                           holdout_queries=questions, validation_labels=labels,
                           holdout_labels=labels,
                           candidates=[{"bm25_b": 0.0}, {"bm25_b": 0.75}])
        service.freeze(campaign.id, workspace_id=WS, project_id=PR,
                       documents=documents, validation_queries=questions,
                       holdout_queries=questions, validation_labels=labels,
                       holdout_labels=labels, candidates=[{"bm25_b": 0.75}])
        with self.assertRaises(ValueError):
            service.freeze(campaign.id, workspace_id=WS, project_id=PR,
                           documents=documents, validation_queries=questions,
                           holdout_queries=questions, validation_labels=labels,
                           holdout_labels=labels, candidates=[{"bm25_b": 0.75}])


class HoldoutRegistryTests(unittest.TestCase):
    def test_holdout_cannot_be_consumed_twice_across_service_instances(self):
        registry = HoldoutRegistry()
        first, second = (CampaignService(holdout_registry=registry),
                         CampaignService(holdout_registry=registry))
        winner = _frozen(first)
        report = _run(first, winner)
        self.assertEqual(report.outcome, "verified_improvement")
        documents, questions, labels = _fixture()
        loser = second.create(_spec())
        second.freeze(loser.id, workspace_id=WS, project_id=PR, documents=documents,
                      validation_queries=questions, validation_labels=labels,
                      holdout_queries={f"copy-{qid}": f"  {text.upper()} " for qid, text in questions.items()},
                      holdout_labels={f"copy-{qid}": ids for qid, ids in labels.items()},
                      candidates=[{"bm25_b": 0.75}])
        result = _run(second, loser)
        self.assertIsNone(result)
        self.assertEqual(loser.status, "failed")
        self.assertIsNone(loser.report)
        failed = [e for e in second.events_for(loser.id, workspace_id=WS, project_id=PR)
                  if e.event_type == "campaign.failed"]
        self.assertEqual(failed[0].payload["reason"], "holdout_already_consumed")


class BudgetLedgerTests(unittest.TestCase):
    def test_reserve_settle_release_cycle(self):
        ledger = BudgetLedger(limit_micros=1000)
        reservation = ledger.reserve(uuid4(), "op-1", 400)
        self.assertEqual(ledger.reserved_micros, 400)
        self.assertIs(ledger.reserve(uuid4(), "op-1", 400), reservation)  # replay
        ledger.settle(reservation.id, 350)
        self.assertEqual((ledger.reserved_micros, ledger.spent_micros), (0, 350))
        ledger.settle(reservation.id, 350)  # idempotent replay
        with self.assertRaises(ValueError):
            ledger.settle(reservation.id, 351)

    def test_overshoot_is_disclosed_as_uncertain(self):
        ledger = BudgetLedger(limit_micros=1000)
        reservation = ledger.reserve(uuid4(), "op-1", 100)
        settled = ledger.settle(reservation.id, 250)
        self.assertEqual(settled.status, "uncertain")
        self.assertTrue(settled.overshoot)
        self.assertEqual(ledger.spent_micros, 250)

    def test_c5_negative_settle_and_released_key_reuse_rejected(self):
        ledger = BudgetLedger(limit_micros=1000)
        reservation = ledger.reserve(uuid4(), "op-1", 100)
        with self.assertRaises(ValueError):
            ledger.settle(reservation.id, -1)
        ledger.release(reservation.id)
        with self.assertRaises(ValueError):
            ledger.reserve(uuid4(), "op-1", 100)

    def test_over_limit_reservation_denied(self):
        ledger = BudgetLedger(limit_micros=100)
        with self.assertRaises(BudgetDenied):
            ledger.reserve(uuid4(), "op-1", 101)


class ScopedJobQueueTests(unittest.TestCase):
    def test_scoped_claim_returns_only_that_scope(self):
        queue = JobQueue()
        other_project = uuid4()
        queue.enqueue(other_project, "op-x", "campaign.run", {"campaign_id": "x"},
                      workspace_id=WS)
        mine = queue.enqueue(PR, "op-y", "campaign.run", {"campaign_id": "y"},
                             workspace_id=WS)
        claimed = queue.claim("w", ["campaign.run"], now=0.0, workspace_id=WS,
                              project_id=PR)
        self.assertEqual(claimed.id, mine.id)
        self.assertIsNone(queue.claim("w", ["campaign.run"], now=0.0,
                                      workspace_id=WS, project_id=PR))

    def test_payload_matched_claim_takes_exactly_own_campaign_job(self):
        service = CampaignService()
        first, second = _frozen(service), _frozen(service)
        service.start(first.id, workspace_id=WS, project_id=PR)
        service.start(second.id, workspace_id=WS, project_id=PR)
        report = service.run_campaign(second.id, workspace_id=WS, project_id=PR,
                                      estimate_micros=100)
        self.assertIsNotNone(report)  # second ran although first queued earlier
        self.assertEqual(first.status, "queued")  # first's job was not stolen
        first_job = service.queue.claim(
            "checker", ["campaign.run"], now=0.0, workspace_id=WS, project_id=PR,
            payload_match={"campaign_id": str(first.id)})
        self.assertIsNotNone(first_job)


class TokenBudgetSemanticsTests(unittest.TestCase):
    """AUDIT M4 regression: specialist_max_tokens (per-task cap) and
    plan_token_budget (campaign total) are different budgets. Before
    the split, one overloaded name meant a legit 3x160 plan was denied
    by a 320 per-task cap in one layer and admitted task-by-task in
    the other."""

    @staticmethod
    def _specs(count, tokens):
        from research.agents.contracts import ResearchPlan
        plan = ResearchPlan.model_validate({"specialists": [
            {"role": f"Specialist {i}", "objective": "Test a configuration",
             "model_profile": "research", "max_output_tokens": tokens}
            for i in range(count)]})
        return plan.specialists

    def test_plan_total_denies_three_by_160_under_320(self):
        from research.agents.factory import BudgetExceeded, check_plan_budget
        specs = self._specs(3, 160)
        with self.assertRaises(BudgetExceeded):
            check_plan_budget(specs, plan_token_budget=320)
        check_plan_budget(specs, plan_token_budget=480)  # exact fit admitted

    def test_create_tasks_uses_the_campaign_total(self):
        from research.agents.contracts import ResearchPlan, ResearchScope
        from research.agents.factory import BudgetExceeded, create_tasks
        plan = ResearchPlan.model_validate({"specialists": [
            {"role": f"Specialist {i}", "objective": "Test a configuration",
             "model_profile": "research", "max_output_tokens": 160}
            for i in range(3)]})
        scope = ResearchScope(workspace_id=WS, project_id=PR, campaign_id=uuid4())
        with self.assertRaises(BudgetExceeded):
            create_tasks(plan, scope, uuid4(), {"research": "m"}, frozenset(), 320)
        tasks = create_tasks(plan, scope, uuid4(), {"research": "m"}, frozenset(), 480)
        self.assertEqual(len(tasks), 3)

    def _graph(self, specialists, *, per_task, plan_total):
        from research.agents.contracts import BaselineEvidence, ResearchScope
        from research.orchestration.research import build_research_graph
        return build_research_graph(
            scope=ResearchScope(workspace_id=WS, project_id=PR, campaign_id=uuid4()),
            run_id=uuid4(), objective="Improve retrieval",
            baseline=BaselineEvidence(recall_at_10=0.5, mrr_at_10=0.5, question_count=2),
            plan_research=lambda *_: {"specialists": specialists},
            run_specialist=lambda task, baseline: {"summary": "done"},
            model_profiles={"research": "test-model"}, allowed_tools=frozenset(),
            specialist_max_tokens=per_task, plan_token_budget=plan_total)

    @staticmethod
    def _proposal(tokens):
        return {"role": "Retrieval specialist", "objective": "Test a configuration",
                "model_profile": "research", "max_output_tokens": tokens}

    def test_graph_admits_3x160_when_campaign_total_allows_it(self):
        # Per-task cap 320 (each 160 fits), campaign total 480 (plan fits):
        # the pre-fix overload denied this plan at admission.
        graph = self._graph([self._proposal(160)] * 3, per_task=320, plan_total=480)
        result = graph.invoke({"results": {}}, {"configurable": {"thread_id": "m4-a"}})
        self.assertEqual(len(result["results"]), 3)

    def test_graph_denies_3x160_when_campaign_total_is_320(self):
        from research.agents.factory import BudgetExceeded
        graph = self._graph([self._proposal(160)] * 3, per_task=320, plan_total=320)
        with self.assertRaises(BudgetExceeded):
            graph.invoke({"results": {}}, {"configurable": {"thread_id": "m4-b"}})

    def test_graph_denies_single_task_over_the_per_task_cap(self):
        # Campaign total is ample; the per-task cap still binds at dispatch.
        graph = self._graph([self._proposal(200)], per_task=160, plan_total=100_000)
        with self.assertRaises(ValueError):
            graph.invoke({"results": {}}, {"configurable": {"thread_id": "m4-c"}})


class SimulatedCrash(BaseException):
    """A worker dying mid-attempt: BaseException, so no except-Exception
    path (execution error handling, handler failure handling) can catch
    it and pretend the run ended cleanly."""


def _event_types(service, campaign):
    return [e.event_type for e in service.events_for(
        campaign.id, workspace_id=WS, project_id=PR)]


class Slice2CancelTests(unittest.TestCase):
    def test_cancel_mid_run_releases_budget_and_publishes_no_report(self):
        service = CampaignService()
        campaign = _frozen(service)
        calls = {"n": 0}

        def cancelling_ranker(documents, queries, config):
            calls["n"] += 1
            if calls["n"] == 2:
                service.cancel(campaign.id, workspace_id=WS, project_id=PR)
            return _lexical_ranker(documents, queries, config)

        service.start(campaign.id, workspace_id=WS, project_id=PR)
        result = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      ranker=cancelling_ranker, estimate_micros=100)
        self.assertIsNone(result)
        self.assertEqual(campaign.status, "cancelled")
        self.assertIsNone(campaign.report)
        # The boundary settled the cancel: nothing remains reserved and
        # no attempt ran after the cancel was honored.
        self.assertEqual(campaign.budget.reserved_micros, 0)
        self.assertEqual(calls["n"], 2)
        types = _event_types(service, campaign)
        # cancelling is recorded when the cancel is requested (mid-
        # attempt); cancelled lands at the boundary, after that attempt
        # completes. No report is ever published for a cancelled run.
        self.assertEqual(types[-1], "campaign.cancelled")
        self.assertLess(types.index("campaign.cancelling"),
                        types.index("campaign.cancelled"))
        self.assertNotIn("report.published", types)
        # Exactly the two attempts scored before the boundary are on record.
        self.assertEqual(
            service.completed_attempts(campaign.id, workspace_id=WS, project_id=PR),
            {("validation", campaign.baseline_experiment_id),
             ("validation", campaign.candidate_experiment_ids[0])})


class Slice2ApprovalTests(unittest.TestCase):
    def _awaiting_approval(self, service, campaign):
        calls = {"n": 0}

        def approving_ranker(documents, queries, config):
            calls["n"] += 1
            if calls["n"] == 1:
                service.request_approval(campaign.id, workspace_id=WS, project_id=PR)
            return _lexical_ranker(documents, queries, config)

        service.start(campaign.id, workspace_id=WS, project_id=PR)
        result = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      ranker=approving_ranker, estimate_micros=100)
        self.assertIsNone(result)
        self.assertEqual(campaign.status, "awaiting_approval")

    def test_approve_enqueues_a_fresh_run_job(self):
        service = CampaignService()
        campaign = _frozen(service)
        self._awaiting_approval(service, campaign)
        decided = service.decide_approval(campaign.id, workspace_id=WS, project_id=PR,
                                          approved=True)
        self.assertEqual(decided.status, "queued")
        self.assertEqual(campaign.run_count, 2)  # a fresh run job was enqueued
        events = [e for e in service.events_for(campaign.id, workspace_id=WS,
                                               project_id=PR)
                  if e.event_type == "campaign.approval_decided"]
        self.assertEqual(events[-1].payload["decision"], "approved")

    def test_reject_approval_pauses_and_resume_completes(self):
        service = CampaignService()
        campaign = _frozen(service)
        self._awaiting_approval(service, campaign)
        decided = service.decide_approval(campaign.id, workspace_id=WS, project_id=PR,
                                          approved=False)
        self.assertEqual(decided.status, "paused")
        events = [e for e in service.events_for(campaign.id, workspace_id=WS,
                                               project_id=PR)
                  if e.event_type == "campaign.approval_decided"]
        self.assertEqual(events[-1].payload["decision"], "rejected")
        # A rejection enqueues nothing: no run job waits for this campaign.
        self.assertEqual(campaign.run_count, 1)
        self.assertIsNone(service.queue.claim(
            "checker", ["campaign.run"], now=0.0, workspace_id=WS, project_id=PR,
            payload_match={"campaign_id": str(campaign.id)}))
        service.resume(campaign.id, workspace_id=WS, project_id=PR)
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      estimate_micros=100)
        self.assertEqual(campaign.status, "completed")
        self.assertEqual(report.outcome, "verified_improvement")

    def test_approval_commands_reject_wrong_states(self):
        service = CampaignService()
        campaign = _frozen(service)
        with self.assertRaises(InvalidTransition):
            service.request_approval(campaign.id, workspace_id=WS, project_id=PR)
        with self.assertRaises(InvalidTransition):
            service.decide_approval(campaign.id, workspace_id=WS, project_id=PR,
                                    approved=True)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        with self.assertRaises(InvalidTransition):
            service.decide_approval(campaign.id, workspace_id=WS, project_id=PR,
                                    approved=False)


class Slice2ProgressTests(unittest.TestCase):
    def test_completed_attempts_reflects_recorded_progress(self):
        service = CampaignService()
        campaign = service.create(_spec())
        self.assertEqual(
            service.completed_attempts(campaign.id, workspace_id=WS, project_id=PR),
            frozenset())
        campaign = _frozen(service)
        calls = {"n": 0}

        def pausing_ranker(documents, queries, config):
            calls["n"] += 1
            if calls["n"] == 1:
                service.pause(campaign.id, workspace_id=WS, project_id=PR)
            return _lexical_ranker(documents, queries, config)

        service.start(campaign.id, workspace_id=WS, project_id=PR)
        service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                             ranker=pausing_ranker, estimate_micros=100)
        self.assertEqual(campaign.status, "paused")
        self.assertEqual(
            service.completed_attempts(campaign.id, workspace_id=WS, project_id=PR),
            {("validation", campaign.baseline_experiment_id)})
        service.resume(campaign.id, workspace_id=WS, project_id=PR)
        service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                             estimate_micros=100)
        self.assertEqual(campaign.status, "completed")
        self.assertEqual(
            service.completed_attempts(campaign.id, workspace_id=WS, project_id=PR),
            {("validation", campaign.baseline_experiment_id),
             ("validation", campaign.candidate_experiment_ids[0]),
             ("validation", campaign.candidate_experiment_ids[1]),
             ("confirmation", campaign.baseline_experiment_id),
             ("confirmation", campaign.candidate_experiment_ids[1])})


class Slice2ExactlyOnceTests(unittest.TestCase):
    """Attempt-level resume (H2 seam defect): a pause -> resume campaign
    executes each attempt exactly once and produces the same report as
    an uninterrupted run."""

    def test_pause_resume_executes_each_attempt_exactly_once(self):
        # Uninterrupted reference run.
        reference_service = CampaignService()
        reference = _frozen(reference_service)
        reference_calls = {"n": 0}

        def reference_ranker(documents, queries, config):
            reference_calls["n"] += 1
            return _lexical_ranker(documents, queries, config)

        reference_report = _run(reference_service, reference,
                                ranker=reference_ranker, estimate_micros=100)
        self.assertEqual(reference_calls["n"], 5)

        # Same campaign shape, paused after the first attempt, resumed.
        service = CampaignService()
        campaign = _frozen(service)
        calls = {"n": 0}

        def pausing_ranker(documents, queries, config):
            calls["n"] += 1
            if calls["n"] == 1:
                service.pause(campaign.id, workspace_id=WS, project_id=PR)
            return _lexical_ranker(documents, queries, config)

        service.start(campaign.id, workspace_id=WS, project_id=PR)
        self.assertIsNone(service.run_campaign(
            campaign.id, workspace_id=WS, project_id=PR,
            ranker=pausing_ranker, estimate_micros=100))
        self.assertEqual(campaign.status, "paused")
        service.resume(campaign.id, workspace_id=WS, project_id=PR)
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      ranker=pausing_ranker, estimate_micros=100)
        self.assertEqual(campaign.status, "completed")
        # The baseline attempt was NOT re-executed on resume: the total
        # ranker invocations equal the uninterrupted run's count.
        self.assertEqual(calls["n"], reference_calls["n"])
        self.assertEqual(
            len(service.completed_attempts(campaign.id, workspace_id=WS,
                                           project_id=PR)), 5)
        # And the report is the uninterrupted report (same fixture, so
        # every headline number matches, spend included).
        self.assertEqual(report.outcome, reference_report.outcome)
        self.assertEqual(report.spent_micros, reference_report.spent_micros)
        self.assertEqual(report.winner_config, reference_report.winner_config)
        self.assertEqual(report.baseline_recall_at_10,
                         reference_report.baseline_recall_at_10)
        self.assertEqual(report.winner_validation_recall_at_10,
                         reference_report.winner_validation_recall_at_10)
        self.assertEqual(report.winner_holdout_recall_at_10,
                         reference_report.winner_holdout_recall_at_10)


class Slice2RecoveryTests(unittest.TestCase):
    def test_recovery_claim_after_lease_expiry_and_stale_fence_rejected(self):
        service = CampaignService()
        campaign = _frozen(service)
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        job = next(iter(service.queue._jobs.values()))
        start_time = 1000.0

        def crashing_ranker(documents, queries, config):
            raise SimulatedCrash()

        with self.assertRaises(SimulatedCrash):
            service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                 ranker=crashing_ranker, estimate_micros=100,
                                 now=start_time, lease_seconds=30.0)
        # The worker died mid-attempt: the campaign is stranded in
        # running and its run job is still leased to the dead claim.
        self.assertEqual(campaign.status, "running")
        self.assertEqual(job.status, "running")
        dead_fence = job.fencing_token

        # Before expiry nothing reconciles; at expiry the job moves to
        # reconciling — not blind-retried — and the dead fence is dead.
        self.assertEqual(service.queue.reconcile_expired(now=start_time + 29.0), [])
        expired = service.queue.reconcile_expired(now=start_time + 31.0)
        self.assertEqual([j.id for j in expired], [job.id])
        self.assertEqual(job.status, "reconciling")
        self.assertFalse(service.queue.finish(
            job.id, "campaign-service", dead_fence, "succeeded", now=start_time + 31.0))

        # The reconciler resolves the job back to queued; a fresh claim
        # (new fence) recovers the campaign from its recorded state.
        self.assertTrue(service.queue.resolve(
            job.id, job.fencing_token, "queued", retry_at=start_time + 31.0))
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      estimate_micros=100, now=start_time + 31.0)
        self.assertIsNotNone(report)
        self.assertEqual(campaign.status, "completed")
        self.assertEqual(report.outcome, "verified_improvement")
        # The crash happened during the first attempt, so nothing was
        # scored twice and the report published exactly once.
        self.assertEqual(
            len(service.completed_attempts(campaign.id, workspace_id=WS,
                                           project_id=PR)), 5)
        self.assertEqual(_event_types(service, campaign).count("report.published"), 1)
        started = [e for e in service.events_for(campaign.id, workspace_id=WS,
                                                 project_id=PR)
                   if e.event_type == "campaign.started"]
        self.assertEqual(started[-1].payload.get("recovered"), True)
        # The dead worker's late finish/heartbeat can still not land.
        self.assertFalse(service.queue.finish(
            job.id, "campaign-service", dead_fence, "succeeded", now=start_time + 32.0))
        self.assertFalse(service.queue.heartbeat(
            job.id, "campaign-service", dead_fence, now=start_time + 32.0))

    def test_live_executor_refuses_a_second_driver(self):
        service = CampaignService()
        campaign = _frozen(service)
        refusals = []

        def guarding_ranker(documents, queries, config):
            try:
                service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                     estimate_micros=100)
            except InvalidTransition as error:
                refusals.append(str(error))
            return _lexical_ranker(documents, queries, config)

        service.start(campaign.id, workspace_id=WS, project_id=PR)
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      ranker=guarding_ranker, estimate_micros=100)
        self.assertIsNotNone(report)
        self.assertEqual(campaign.status, "completed")
        self.assertTrue(refusals)  # every nested drive attempt was refused


class RateCardPinTests(unittest.TestCase):
    """C-5 freeze-pin (supervisor decision): the rate card version is
    frozen into the campaign policy; a run supplied with a different
    card version fails closed before any money moves."""

    def _card(self, version):
        from research.intelligence.pricing import RateCard
        return RateCard(version=version, routes=())

    def test_mismatched_card_version_fails_closed(self):
        from research.campaigns.service import RateCardMismatch
        service = CampaignService()
        campaign = _frozen(service, rate_card=self._card("card-v1"))
        self.assertEqual(campaign.rate_card_version, "card-v1")
        service.start(campaign.id, workspace_id=WS, project_id=PR)
        with self.assertRaises(RateCardMismatch) as caught:
            service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                 estimate_micros=100, rate_card=self._card("card-v2"))
        self.assertEqual(caught.exception.pinned_version, "card-v1")
        self.assertEqual(caught.exception.supplied_version, "card-v2")
        # Fail closed means fail untouched: still queued, no reservation
        # was ever opened, nothing spent, no run job consumed.
        self.assertEqual(campaign.status, "queued")
        self.assertEqual(campaign.budget.reservations, {})
        self.assertEqual(
            (campaign.budget.spent_micros, campaign.budget.reserved_micros), (0, 0))
        # The pinned card itself runs the campaign fine.
        report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                      estimate_micros=100,
                                      rate_card=self._card("card-v1"))
        self.assertIsNotNone(report)
        self.assertEqual(campaign.status, "completed")

    def test_unpinned_campaign_accepts_any_card(self):
        service = CampaignService()
        campaign = _frozen(service)  # frozen without a card: legacy shape
        self.assertIsNone(campaign.rate_card_version)
        report = _run(service, campaign, rate_card=self._card("card-v9"))
        self.assertIsNotNone(report)
        self.assertEqual(campaign.status, "completed")


if __name__ == "__main__":
    unittest.main()
