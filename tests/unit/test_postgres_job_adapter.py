from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock
from uuid import uuid4

from research.agents.contracts import AgentSpec, ResearchScope, RetrievalEvidence, RetrievalMiss
from research.experiments.config import CandidateConfig
from research.kernel import Scope
from research.persistence.jobs import PostgresJobs
from research.persistence.tasks import PostgresResearchTasks


class TestPostgresJobAdapter(TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.connection = MagicMock()
        self.connection.__enter__.return_value = self.connection
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.jobs = PostgresJobs(lambda: self.connection, self.scope)
        self.job_id = uuid4()

    def test_claim_scopes_sql_and_restores_worker_job_type(self):
        now = datetime.now(timezone.utc)
        self.cursor.fetchone.return_value = (
            self.job_id, self.scope.project_id, "op", "campaign_run", {}, 0, 3,
            "running", now, "worker", now, 2, 1, None, self.scope.workspace_id,
        )
        result = self.jobs.claim("worker", ["campaign.run"])
        scope_call, claim_call = self.cursor.execute.call_args_list
        self.assertEqual(scope_call.args[1], (str(self.scope.workspace_id),))
        self.assertEqual(claim_call.args[1], (
            self.scope.workspace_id, self.scope.project_id, ["campaign_run"], "worker", 60))
        self.assertEqual((result.id, result.job_type, result.lease_until, result.fencing_token),
                         (self.job_id, "campaign.run", now.timestamp(), 2))

    def test_finish_propagates_database_fence_rejection(self):
        self.cursor.fetchone.return_value = (False,)
        self.assertFalse(self.jobs.finish(self.job_id, "worker", 2, "succeeded"))
        self.assertEqual(self.cursor.execute.call_args.args[1], (
            self.scope.workspace_id, self.scope.project_id, self.job_id,
            "worker", 2, "succeeded", None))

    def test_get_never_looks_up_unscoped_job_id(self):
        self.cursor.fetchone.return_value = None
        with self.assertRaises(KeyError):
            self.jobs.get(self.job_id)
        self.assertEqual(self.cursor.execute.call_args.args[1], (
            self.scope.workspace_id, self.scope.project_id, self.job_id))


class TestPostgresTaskEvidence(TestCase):
    def test_reload_restores_evidence_and_accepts_older_tasks(self):
        scope = ResearchScope(workspace_id=uuid4(), project_id=uuid4(), campaign_id=uuid4())
        spec = AgentSpec(role="Analyst", objective="Compare retrieval", model_profile="research",
                         max_output_tokens=100)
        evidence = RetrievalEvidence(baseline_config=CandidateConfig(), misses=[
            RetrievalMiss(query_id="d1", query="Where is the policy?", retrieved_document_ids=[],
                          missed_document_ids=["policy"]),
        ])
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            (uuid4(), uuid4(), "model", spec.model_dump(mode="json"), None),
            (uuid4(), uuid4(), "model", spec.model_dump(mode="json"), evidence.model_dump(mode="json")),
        ]
        tasks = PostgresResearchTasks._load(cursor, scope, uuid4())
        self.assertIsNone(tasks[0].retrieval_evidence)
        self.assertEqual(tasks[1].retrieval_evidence, evidence)
