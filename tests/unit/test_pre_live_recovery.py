from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from research.agents.contracts import AgentSpec, ResearchScope, TaskSpec
from research.evaluation.private_import import import_private_benchmark
from research.kernel import Scope
from research.knowledge.project_evidence import search_project_findings, search_project_sources
from research.persistence.research_calls import DraftResearchStopped, _audit_tool, _check_cumulative_budget
from research.persistence.staged_assets import StagedAssets
from research.persistence.worker_health import WorkerHealth, read_worker_health


class TestPreLiveRecovery(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.research = ResearchScope(**self.scope.model_dump(), campaign_id=uuid4())
        self.cursor = Mock(rowcount=1)
        self.jobs = SimpleNamespace(_transaction=self.transaction)

    @contextmanager
    def transaction(self):
        yield self.cursor

    def test_project_search_discards_retracted_or_wrong_corpus_hits(self):
        index = Mock()
        build, corpus, source, version, foreign = (uuid4() for _ in range(5))
        self.cursor.fetchall.side_effect = [[(build, corpus)], [(corpus, source, version)]]
        index.search.return_value = [
            {"chunk_id": "a" * 64, "source_id": str(source), "source_version_id": str(version),
             "source_name": "Allowed", "excerpt": "Development evidence", "score": 10},
            {"chunk_id": "b" * 64, "source_id": str(source), "source_version_id": str(foreign),
             "source_name": "Revoked", "excerpt": "Unavailable", "score": 11},
        ]
        results = search_project_sources(self.jobs, self.research, index, "orchid")
        self.assertEqual([item.source_version_id for item in results], [version])
        index.search.assert_called_once_with(self.research, build, "orchid", 5, mode="bm25")
        self.assertIn("s.status = 'active'", self.cursor.execute.call_args.args[0])
        self.cursor.fetchall.side_effect = [[(uuid4(), uuid4(), 2, "A development result")]]
        self.assertEqual(search_project_findings(self.jobs, self.research, "orchid")[0].revision, 2)
        self.assertIn("f.evaluation_id IS NULL", self.cursor.execute.call_args.args[0])

    def test_sticky_tool_receipt_is_revalidated_before_retry(self):
        task = TaskSpec(id=uuid4(), agent_id=uuid4(), scope=self.research, model_id="test",
                        spec=AgentSpec(role="Researcher", objective="Inspect the baseline", model_profile="research",
                                       tool_names=["get_baseline"], max_tool_calls=1, max_output_tokens=100))
        digest = "e" * 64
        identity = (self.scope.workspace_id, self.scope.project_id, self.research.campaign_id)
        self.cursor.fetchone.side_effect = [None, (0,), (task.id,)]
        _audit_tool(self.cursor, identity, SimpleNamespace(task=task), digest, 1)
        self.assertIn("INSERT INTO ar.research_tool_audit", self.cursor.execute.call_args.args[0])
        self.cursor.reset_mock()
        self.cursor.fetchone.side_effect = [("get_baseline", digest), None]
        with self.assertRaisesRegex(DraftResearchStopped, "research_tool_grant_changed"):
            _audit_tool(self.cursor, identity, SimpleNamespace(task=task), digest, 1)
        self.assertFalse(any("INSERT" in call.args[0] for call in self.cursor.execute.call_args_list))

    def test_cumulative_budget_accounts_for_previous_round_attempts(self):
        self.cursor.fetchone.return_value = (8, 60_000, 540)
        with self.assertRaisesRegex(DraftResearchStopped, "campaign_resource_limit"):
            _check_cumulative_budget(self.cursor, tuple(self.research.model_dump().values()), 2, 5_000)
        _check_cumulative_budget(self.cursor, tuple(self.research.model_dump().values()), 2, 4_000)

    def test_cleanup_claim_skips_missing_version_and_never_deletes_unclaimed_asset(self):
        stage = StagedAssets(self.transaction, self.scope)
        expiration = datetime(2026, 12, 3, tzinfo=timezone.utc)
        prefix = f"{self.scope.workspace_id}/{self.scope.project_id}/"
        self.cursor.fetchall.return_value = [
            ("ar-reports", prefix + "unknown", None, expiration),
            ("ar-reports", prefix + "referenced-now", "v2", expiration),
            ("ar-artifacts", prefix + "reconciled", "v3", expiration),
            ("ar-artifacts", "another/project/other", "v4", expiration),
        ]
        self.cursor.fetchone.side_effect = lambda: (
            None if self.cursor.execute.call_args.args[1][4] == prefix + "referenced-now"
            else (self.cursor.execute.call_args.args[1][0],)
        )
        remove = Mock()
        self.assertEqual([item["key"] for item in stage.cleanup(remove)], [prefix + "reconciled"])
        remove.assert_called_once_with("ar-artifacts", prefix + "reconciled", "v3")
        claims = [call.args[0] for call in self.cursor.execute.call_args_list if "SET state = 'deleting'" in call.args[0]]
        self.assertTrue(all("ar.staged_asset_referenced" in sql and "IS NOT DISTINCT FROM" in sql for sql in claims))

    def test_worker_health_distinguishes_missing_from_expired(self):
        health = WorkerHealth(self.transaction, self.scope, "research")
        health.record("ready")
        health.record("ready")
        self.assertEqual(self.cursor.execute.call_count, 1)
        self.assertEqual(self.cursor.execute.call_args.args[1][2:], ("ready", 45, "ready", ["research"]))
        health.record_capabilities("ready", "objective_model")
        self.assertEqual(self.cursor.execute.call_count, 2)
        self.assertEqual(self.cursor.execute.call_args.args[1][2:], ("ready", 45, "ready", ["research", "objective_model"]))
        self.cursor.fetchall.side_effect = [[("research", "stale", None, None)], [("ranking", 2, None)]]
        rows = read_worker_health(self.cursor, self.scope)
        statuses = {item["capability"]: item["state"] for item in rows}
        self.assertEqual(statuses["research"], "stale")
        self.assertEqual(statuses["ranking"], "unavailable")
        self.assertEqual(next(item["pending"] for item in rows if item["capability"] == "ranking"), 2)

    def test_import_writes_versioned_objects_outside_sql_transactions(self):
        import json

        corpus, dataset, version, source = (uuid4() for _ in range(4))
        data = b"\n".join(json.dumps({"id": split, "split": split, "query": "orchid " + split,
                                      "relevant_document_ids": [str(source)]}).encode()
                          for split in ("development", "validation", "holdout"))
        self.cursor.fetchone.side_effect = [("active",), ("frozen",), None, None, ("active",), None, None, (1,)]
        self.cursor.fetchall.return_value = [(source,)]
        active = False

        @contextmanager
        def transaction():
            nonlocal active
            self.assertFalse(active)
            active = True
            try:
                yield
            finally:
                active = False

        storage = Mock()
        storage.get_bucket_versioning.return_value = {"Status": "Enabled"}
        connection = SimpleNamespace(transaction=transaction, cursor=self.transaction)

        def write(s3, key, kind, body):
            self.assertFalse(active)
            return SimpleNamespace(bucket="ar-benchmarks", object_version="v1", object_key=key, kind=kind,
                                   sha256="a" * 64, size_bytes=len(body))

        with (
            patch("research.evaluation.private_import._importer_scope"),
            patch("research.evaluation.private_import._write_object", side_effect=write) as writes,
        ):
            result = import_private_benchmark(connection, storage, workspace_id=self.scope.workspace_id,
                                              project_id=self.scope.project_id, corpus_id=corpus, dataset_id=dataset,
                                              version_id=version, name="Synthetic", content=data)
        self.assertEqual(result.id, version)
        self.assertEqual(writes.call_count, 6)
        self.assertIn("status = 'frozen'", self.cursor.execute.call_args.args[0])
