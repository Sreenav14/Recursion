import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

from research.agents.contracts import AgentSpec, ResearchScope, SpecialistFinding, TaskSpec
from research.evaluation.development_review import review_candidates
from research.evaluation.retrieval_study import run_retrieval_study
from research.experiments.config import CandidateConfig
from research.kernel import Scope
from research.knowledge.embedding_usage import EmbeddingAdmissionError, EmbeddingLimits, PostgresEmbeddingMeter
from research.orchestration.durable_draft import _followup
from research.persistence.campaigns import PostgresCampaignCommands


class TestDurableV1Workflows(unittest.TestCase):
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
