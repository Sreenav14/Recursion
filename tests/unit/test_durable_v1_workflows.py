import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

from research.agents.contracts import (
    AgentSpec, DevelopmentFindingEvidence, DevelopmentSourceExcerpt, ResearchScope, SpecialistFinding, TaskSpec,
)
from research.evaluation.development_review import review_candidates
from research.evaluation.protocol_policy import RetrievalConstraints
from research.evaluation.retrieval_study import run_retrieval_study
from research.experiments.config import CandidateConfig
from research.api.durable_reports import PostgresReportCatalog
from research.kernel import Problem, Scope
from research.knowledge.embedding_usage import EmbeddingAdmissionError, EmbeddingLimits, PostgresEmbeddingMeter
from research.orchestration.durable_draft import _active_development_sources, _attach_development_tool, _development_selection, _followup, _pin_round
from research.persistence.campaigns import PostgresCampaignCommands
from research.persistence.research_calls import DraftResearchStopped


class TestDurableV1Workflows(unittest.TestCase):
    def test_development_sources_require_frozen_active_pair_and_granted_tool(self):
        from hashlib import sha256

        scope = ResearchScope(workspace_id=uuid4(), project_id=uuid4(), campaign_id=uuid4())
        identity = (scope.workspace_id, scope.project_id, scope.campaign_id)
        active = DevelopmentSourceExcerpt(document_id=uuid4(), source_version_id=uuid4(), name="Orchid",
                                          excerpt="Orchid protocol",
                                          excerpt_sha256=sha256(b"Orchid protocol").hexdigest())
        inactive = active.model_copy(update={"source_version_id": uuid4()})
        cursor = Mock()
        cursor.fetchall.return_value = [(active.document_id, active.source_version_id)]

        @contextmanager
        def transaction():
            yield cursor

        jobs = SimpleNamespace(_transaction=transaction)
        sources = _active_development_sources(jobs, identity, [active.model_dump(), inactive.model_dump()])
        self.assertEqual(sources, [active])
        self.assertEqual(cursor.execute.call_args.args[1][:3], identity)
        self.assertIn("source.status = 'active'", cursor.execute.call_args.args[0])
        grant = AgentSpec(role="Researcher", objective="Orchid", model_profile="research", max_output_tokens=100,
                          max_tool_calls=1, tool_names=["search_knowledge"])
        task = TaskSpec(id=uuid4(), agent_id=uuid4(), model_id="registered", scope=scope, spec=grant)
        result = _attach_development_tool(task, scope, [], None, sources,
                                          [DevelopmentFindingEvidence(round=1, task_id=uuid4(), summary="Orchid")])
        self.assertEqual(result.development_sources, [active])
        self.assertIsNone(result.development_findings)
        with self.assertRaisesRegex(ValueError, "campaign scope"):
            _attach_development_tool(task, scope.model_copy(update={"project_id": uuid4()}), [], None, sources)
    def test_research_pause_records_response_and_replay_precedes_revision_check(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        campaign, actor, run = uuid4(), uuid4(), uuid4()
        cursor = Mock(rowcount=1)
        catalog = PostgresReportCatalog(Mock())

        @contextmanager
        def authorized(workspace, who, *, write):
            self.assertEqual((workspace, write), (scope.workspace_id, True))
            yield cursor, actor

        catalog._authorized = authorized
        cursor.fetchone.side_effect = [(1,), ("draft",), None, (1,), (run, 2, 0, "paused", None, [], None, 2)]
        result = catalog.draft_research(scope, object(), campaign, action="pause", key="pause-a", expected_revision=1)
        self.assertEqual((result["status"], result["control_version"]), ("paused", "2"))
        receipt = cursor.execute.call_args
        self.assertIn("INSERT INTO ar.campaign_control_requests", receipt.args[0])
        self.assertEqual(receipt.args[1][:6], (scope.workspace_id, scope.project_id, campaign, actor, "research_pause", "pause-a"))
        cursor.reset_mock()
        cursor.fetchone.side_effect = [(1,), ("draft",), (result,)]
        self.assertEqual(catalog.draft_research(scope, object(), campaign, action="pause", key="pause-a",
                                                expected_revision=1), result)
        self.assertFalse(any("UPDATE ar.draft_research" in call.args[0] for call in cursor.execute.call_args_list))
        cursor.fetchone.side_effect = [(1,), ("draft",), None, (2,)]
        with self.assertRaises(Problem) as stale:
            catalog.draft_research(scope, object(), campaign, action="pause", key="another", expected_revision=1)
        self.assertEqual(stale.exception.status, 412)
        cursor.reset_mock()
        cursor.fetchone.side_effect = [(1,), ("draft",), None, (2,), (run, 2, 0, "cancelled", "cancelled", [], None, 3)]
        cancelled = catalog.draft_research(scope, object(), campaign, action="cancel", key="cancel-a", expected_revision=2)
        self.assertEqual((cancelled["status"], cancelled["control_version"]), ("cancelled", "3"))
        fence = next(call for call in cursor.execute.call_args_list if "ar.cancel_draft_tasks" in call.args[0])
        self.assertEqual(fence.args[1], (scope.workspace_id, scope.project_id, campaign, 3))

    def test_running_round_reuses_pinned_input_and_denies_changed_input(self):
        cursor = Mock()
        identity = (uuid4(), uuid4(), uuid4())

        @contextmanager
        def transaction():
            yield cursor

        jobs = SimpleNamespace(_transaction=transaction)
        digest = "a" * 64
        cursor.fetchone.side_effect = [(None,), (digest,), (digest,), None]
        self.assertTrue(_pin_round(jobs, identity, 4, 1, 1, digest))
        self.assertTrue(_pin_round(jobs, identity, 4, 1, 1, digest))
        with self.assertRaisesRegex(DraftResearchStopped, "round_inputs_changed"):
            _pin_round(jobs, identity, 4, 1, 1, "b" * 64)
        self.assertFalse(_pin_round(jobs, identity, 5, 1, 2, digest))
        writes = [call.args[1] for call in cursor.execute.call_args_list
                  if "UPDATE ar.draft_research SET" in call.args[0]]
        self.assertEqual(writes, [(digest, *identity)])

    def test_higher_recall_cannot_stop_draft_when_candidate_misses_latency_target(self):
        benchmark = SimpleNamespace(queries={"q": "orchid"}, labels={"q": {"orchid"}})
        documents = {"orchid": "orchid", "fern": "fern"}
        references = {key: {"document_id": key} for key in documents}
        baseline, candidate = uuid4(), uuid4()

        def ranker(_documents, _queries, config, *, query_times):
            if config.bm25_b == 0.0:
                query_times["q"] = 21
                return {"q": ["orchid"]}
            query_times["q"] = 8
            return {"q": ["fern"]}

        result = review_candidates(
            benchmark, documents, references,
            [(baseline, "baseline", {"bm25_b": 0.75}), (candidate, "candidate", {"bm25_b": 0.0})],
            ranker, policy=RetrievalConstraints(maximum_p95_query_ms=20),
        )
        base, best, met = _development_selection(result, 0.1)
        self.assertEqual((base["experiment_id"], best["experiment_id"], met), (str(baseline), str(baseline), False))
        rejected = result["experiments"][1]
        self.assertEqual((rejected["recall_at_10"], rejected["eligible"], rejected["examples"]), (1.0, False, []))
        self.assertEqual(rejected["constraint_results"]["maximum_p95_query_ms"]["observed_ms"], 21)

    def test_pause_fences_pending_jobs_before_the_settled_transition(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        campaign, cursor = uuid4(), Mock()
        commands = PostgresCampaignCommands(Mock(), scope)
        order = []
        commands._transition = Mock(side_effect=lambda _, cid, action, status: order.append((action, status)))
        cursor.execute.side_effect = lambda statement, args: order.append((statement, args))
        commands.change_state(cursor, campaign, "pause", "running")
        self.assertEqual(order, [
            ("pause", "pausing"),
            ("SELECT ar.fence_campaign_jobs(%s, %s, %s)", (scope.workspace_id, scope.project_id, campaign)),
            ("reconcile_pause", "paused"),
        ])

    def test_embedding_denial_precedes_dispatch_and_unknown_batch_never_resends(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        connection = MagicMock()
        connection.__enter__.return_value = connection
        cursor = connection.cursor.return_value.__enter__.return_value
        embedder = Mock(dimension=1536, route_fingerprint="a" * 64)
        meter = PostgresEmbeddingMeter(lambda: connection, embedder, EmbeddingLimits(10, 100, 10, 1000))
        cursor.fetchone.side_effect = [None, (False,)]
        with self.assertRaises(EmbeddingAdmissionError) as denied:
            meter.embed(scope, ["test"], build="b" * 64)
        self.assertEqual(denied.exception.code, "embedding_quota_exhausted")
        cursor.fetchone.side_effect = [(None, None)]
        with self.assertRaises(EmbeddingAdmissionError) as uncertain:
            meter.embed(scope, ["test"], build="b" * 64)
        self.assertEqual(uncertain.exception.code, "embedding_outcome_uncertain")
        embedder.embed_with_usage.assert_not_called()

    def test_development_evidence_and_study_use_declared_judgments(self):
        benchmark = SimpleNamespace(
            queries={"question": "orchid"},
            labels={"question": {"orchid"}},
        )
        documents = {"orchid": "watering orchids", "fern": "ferns prefer shade"}
        references = {key: {"document_id": key} for key in documents}
        result = review_candidates(benchmark, documents, references,
                                   [(uuid4(), "baseline", CandidateConfig().model_dump(mode="json"))],
                                   ranker=lambda docs, qs, config: {"question": ["fern"]})
        self.assertEqual(result["questions_with_misses"], 1)
        self.assertEqual(result["examples"][0]["missed"], [references["orchid"]])
        study = run_retrieval_study({"documents": documents,
                                     "questions": {"question": "ferns", "absent": "quantum"},
                                     "relevance": {"question": ["fern"], "absent": []}})
        self.assertEqual(study["unanswerable_question_count"], 1)
        self.assertEqual(len(study["runs"]), 3)
        self.assertTrue(all(row["unanswerable_queries_with_hits"] == 0 for row in study["runs"]))

    def test_followup_is_scoped_and_rejects_nested_delegation(self):
        scope = ResearchScope(workspace_id=uuid4(), project_id=uuid4(), campaign_id=uuid4())
        spec = AgentSpec(role="Researcher", objective="Review retrieval", model_profile="research",
                         max_output_tokens=100)
        task = TaskSpec(id=uuid4(), agent_id=uuid4(), model_id="model", spec=spec, scope=scope)
        tasks = Mock()
        tasks.load_tasks.return_value = [task]
        tasks.claim_task.return_value = None
        specialist = Mock(return_value=SpecialistFinding(summary="Follow-up finished", followup=spec))
        results = {str(task.id): {"followup": spec.model_dump(mode="json"), "summary": "Parent evidence"}}
        decision = _followup(tasks, scope, uuid4(), results, {"research": "model"}, specialist, None)
        child, _ = specialist.call_args.args
        self.assertEqual(child.scope, scope)
        self.assertEqual(child.parent_task_id, task.id)
        self.assertTrue(decision["nested_request_rejected"])
        self.assertEqual(specialist.call_count, 1)
