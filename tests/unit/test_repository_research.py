from contextlib import contextmanager
from datetime import UTC, datetime
import io
import hashlib
import json
import stat
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from fastapi.testclient import TestClient
from recursion_benchmarks import repository_confirmation_cases, repository_flags

from research.api import Hs256Verifier, Store, create_app, sign_hs256_token
from research.api.contracts import CampaignCreate, ProjectView
from research.api.durable_reports import PostgresReportCatalog
from research.api.object_storage import MemoryObjectStorage, ObjectRef, ObjectStorageError
from research.evaluation.repository_equivalence import repository_fixture_report
from research.evaluation import repository_flags as flags_evaluator
from research.evaluation.repository_fixtures import FIXTURES
from research.kernel import Problem, Scope, fingerprint
from research.kernel.research_contracts import (
    FIXTURE_OBJECTIVE, FLAGS_OBJECTIVE, RepositorySnapshot, RepositoryUpload, ResearchIntake, ResearchLane, ResearchLaneEvent,
    ResearchMemory, ResearchPlan, ResearchRevision, ResearchRun,
)
from research.knowledge.repository_analysis import propose_scope
from research.knowledge.repository_snapshot import InvalidRepository, inspect_zip, read_source_entry
from research.orchestration.repository_review import follow_up_repository, repository_review_fingerprint, review_repository
from research.orchestration.objective_plan import objective_plan, resolve_method
from research.persistence.computation_reports import computation_report_bytes
from research.persistence.research_intake import PostgresResearchIntake

SECRET, ISSUER, AUDIENCE = "test-key", "test-issuer", "test-audience"


def _headers(subject="alice"):
    token = sign_hs256_token(SECRET, {"iss": ISSUER, "aud": AUDIENCE, "sub": subject,
                                     "exp": int(time.time()) + 300})
    return {"Authorization": f"Bearer {token}"}


def source_zip(entries):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for path, content in entries:
            archive.writestr(path, content)
    return buffer.getvalue()


SOURCES = [
    ("inventory/export.py", "from .catalog import load_catalog\ndef export_rows(rows): return load_catalog(rows)"),
    ("inventory/catalog.py", "def load_catalog(rows): return tuple(rows)"),
    ("tests/test_export.py", "from inventory.export import export_rows"),
    ("ui/unused.py", "raise RuntimeError('Source must never be executed')"),
]


class RepositoryAnalysisTests(unittest.TestCase):
    def test_objective_only_input_selects_a_review_without_requiring_a_repository(self):
        examples = [
            ("Investigate how teams validate accessibility", "exploratory_research"),
            ("Research and develop a tool that checks visual consistency", "greenfield_engineering"),
            ("Investigate a faster algorithm to remove duplicates", "algorithm_experimentation"),
            ("Compare database architecture for an event log", "architecture_comparison"),
        ]
        for objective, expected in examples:
            body = ResearchIntake(objective=objective)
            self.assertEqual(resolve_method(body), "exploratory_research")
            self.assertEqual(resolve_method(body.model_copy(update={"domain": expected})), expected)
            proposal = objective_plan(resolve_method(body), has_snapshot=False, has_fixture=False, automatic=True)
            self.assertEqual(proposal["title"], "Objective review")
            self.assertTrue(proposal["execution_capabilities"]["can_start_run"])
            self.assertFalse(proposal["execution_capabilities"]["sandbox_python_experiment"])
            self.assertTrue(all(not resource["required"] for resource in proposal["required_resources"]))
        self.assertEqual(resolve_method(ResearchIntake(objective=examples[0][0], snapshot_id=uuid4())), "repository")

    def test_adaptive_candidate_without_a_gain_keeps_the_baseline(self):
        with patch.object(repository_flags, "source_path_candidate", repository_flags.extracted_path):
            receipt = flags_evaluator.experiment()
        self.assertEqual(receipt["status"], "no_qualifying_candidate")
        self.assertEqual([item["status"] for item in receipt["candidate_history"]],
                         ["rejected_changed_output", "rejected"])
        self.assertIsNone(receipt["selected_candidate"])
        self.assertNotIn("confirmation", receipt)

    def test_evaluator_rejects_changed_packaged_confirmation_cases(self):
        with patch.object(repository_confirmation_cases, "FLAGS_CONFIRMATION", ()):
            self.assertEqual(flags_evaluator.development()["status"], "awaiting_followup")
            with self.assertRaisesRegex(ValueError, "evaluator inputs have changed"):
                flags_evaluator.confirmation("exact_rule_cache")

    def test_flag_experiment_stops_at_a_baseline_mismatch(self):
        with (patch.object(repository_flags, "extracted_path", return_value=[]),
              patch.object(flags_evaluator, "_validate_patch") as patch_check):
            receipt = flags_evaluator.experiment()
        self.assertEqual(receipt["status"], "baseline_mismatch")
        self.assertNotIn("confirmation", receipt)
        patch_check.assert_not_called()

    def test_flag_experiment_keeps_the_baseline_on_confirmation_mismatch(self):
        original = repository_flags.source_path_candidate

        def candidate(requests, parse):
            rows = list(requests)
            observed = original(rows, parse)
            if rows[0][1] == "Beta":
                observed[0] = False
            return observed

        with (patch.object(repository_flags, "source_path_candidate", side_effect=candidate),
              patch.object(flags_evaluator, "_validate_patch") as patch_check):
            receipt = flags_evaluator.experiment()
        self.assertEqual(receipt["status"], "keep_baseline")
        self.assertFalse(receipt["confirmation"]["accepted"])
        self.assertNotIn("patch", receipt)
        patch_check.assert_not_called()

    def test_manifest_is_order_independent_and_static_scope_follows_dependencies(self):
        inspected = inspect_zip(source_zip(SOURCES))
        self.assertEqual(inspected, inspect_zip(source_zip(reversed(SOURCES))))
        scope, findings, hypothesis = propose_scope("Improve inventory export throughput", inspected)
        self.assertEqual([item.path for item in scope],
                         ["inventory/export.py", "inventory/catalog.py", "tests/test_export.py"])
        self.assertEqual(scope[0].line, 2)
        self.assertIn("baseline equivalence", findings[0])
        self.assertIn("inventory/export.py", hypothesis)
        self.assertNotEqual(inspected, inspect_zip(source_zip([*SOURCES[:-1], ("ui/unused.py", "")])))

    def test_reports_missing_dynamic_and_unparseable_sources_without_inventing_a_dependency(self):
        inspected = inspect_zip(source_zip([
            ("export.py", "import missing\ndef export_rows(rows): return __import__('dynamic')"),
            ("large.py", "invalid syntax"),
        ]))
        scope, findings, _ = propose_scope("Improve export speed", inspected)
        self.assertEqual([item.path for item in scope], ["export.py"])
        self.assertTrue(any("missing" in item for item in findings))
        self.assertTrue(any("Dynamic" in item for item in findings))
        self.assertTrue(any("could not be analyzed" in item for item in findings))
        self.assertEqual(propose_scope("Predict regional rainfall", inspected)[0], [])

    def test_rejects_unsafe_entries_before_registration(self):
        symlink = ZipInfo("link")
        symlink.create_system = 3
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        bad_archives = [
            [("../outside.py", "")], [("C:/source.py", "")], [("src/NUL.txt", "")],
            [("dir/.git/config", "")], [("app/.env.local", "")], [("item", "-----BEGIN PRIVATE KEY-----")],
            [("A/code.py", ""), ("a/other.py", "")], [("tree", ""), ("tree/child.py", "")],
            [("src/deps.zip", "other archive")], [("src/renamed", source_zip(SOURCES))],
            [(symlink, "target")], [("large.py", "x" * (4 * 1024 * 1024 + 1))],
        ]
        for entries in bad_archives:
            with self.subTest(first=entries[0][0]), self.assertRaises(InvalidRepository):
                inspect_zip(source_zip(entries))
        with self.assertRaises(InvalidRepository):
            inspect_zip(b"not a zip")

    def test_fixture_rejects_the_faster_but_incorrect_candidate_and_checks_distinct_inputs(self):
        first = repository_fixture_report()
        self.assertEqual(first, repository_fixture_report())
        self.assertEqual(first["baseline_equivalence"], "matched")
        self.assertEqual(first["baseline_calls"], 7)
        rejected, selected = first["candidate_history"]
        self.assertEqual(rejected["status"], "rejected_changed_output")
        self.assertLess(rejected["calls"], first["baseline_calls"])
        self.assertEqual(selected["name"], "batch_lookup")
        self.assertNotEqual(first["development_sha256"], first["confirmation_sha256"])
        self.assertEqual(first["confirmation"], {"accepted": True, "baseline_calls": 8, "selected_calls": 3})
        self.assertEqual(first["specialist"]["mismatches"], [{"case": 3, "expected_rows": 3, "observed_rows": 2}])
        patch = first["patch"]
        self.assertEqual((patch["status"], patch["cases"]), ("verified_fixture_patch", 4))
        self.assertNotEqual(patch["base_sha256"], patch["result_sha256"])
        self.assertEqual(hashlib.sha256(patch["diff"].encode()).hexdigest(), patch["diff_sha256"])
        self.assertIn("+    rows = batched_candidate(skus, catalog)", patch["diff"])

    def test_reads_the_exact_member_and_denies_a_changed_blob(self):
        archive = source_zip(SOURCES)
        member = next(item for item in inspect_zip(archive)["files"] if item["path"] == "inventory/export.py")
        self.assertEqual(read_source_entry(archive, member), SOURCES[0][1])
        changed = source_zip([(member["path"], "changed")])
        with self.assertRaises(InvalidRepository):
            read_source_entry(changed, member)


class ResearchApiTests(unittest.TestCase):
    def setUp(self):
        self.workspace, self.project, self.snapshot, self.plan = (uuid4() for _ in range(4))
        self.headers = _headers()
        self.catalog = Mock(spec=PostgresReportCatalog)
        self.catalog.research = Mock()
        self.catalog.project.side_effect = lambda scope, who: (
            ProjectView(id=self.project, workspace_id=self.workspace, name="Inventory",
                        status="active", durable=True)
            if (scope.workspace_id, scope.project_id, who.subject) ==
            (self.workspace, self.project, "alice") else None
        )
        self.client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=self.catalog))
        self.path = f"/api/v1/workspaces/{self.workspace}/projects/{self.project}/research"

    def test_upload_passes_checked_bytes_and_scope_to_catalog(self):
        self.catalog.research.ingest.return_value = RepositorySnapshot(
            id=self.snapshot, archive_sha256="a"*64, manifest_sha256="b"*64, file_count=4, analyzed_files=4)
        content = source_zip(SOURCES)
        response = self.client.post(self.path + "/repositories", content=content,
                                    headers={**self.headers, "Content-Type": "application/zip"})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["id"], str(self.snapshot))
        scope, who, _, raw = self.catalog.research.ingest.call_args.args
        self.assertEqual((scope.project_id, who.subject, raw), (self.project, "alice", content))
        self.catalog.research.ingest.reset_mock()
        response = self.client.post(self.path + "/repositories", content=content, headers=self.headers)
        self.assertEqual(response.status_code, 415)
        response = self.client.post(self.path + "/repositories", content=b"x" * (10*1024*1024+1),
                                    headers={**self.headers, "Content-Type": "application/zip"})
        self.assertEqual(response.status_code, 413)
        self.catalog.research.ingest.assert_not_called()

    def test_memory_is_project_scoped_and_exposes_only_the_receipt_reference(self):
        memory = ResearchMemory(plan_id=self.plan, plan_sha256="a" * 64, receipt_sha256="b" * 64,
                                objective="Improve exports", domain="repository",
                                outcome="static_review_completed", evidence="static")
        self.catalog.research.memory.return_value = [memory]
        self.assertEqual(self.client.get(self.path + "/memory", headers=_headers("bob")).status_code, 404)
        self.catalog.research.memory.assert_not_called()
        result = self.client.get(self.path + "/memory", headers=self.headers)
        self.assertEqual(result.json(), [memory.model_dump(mode="json")])
        scope, who = self.catalog.research.memory.call_args.args
        self.assertEqual((scope.project_id, who.subject), (self.project, "alice"))

    def test_queued_upload_admits_raw_bytes_and_scopes_status(self):
        enabled = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=self.catalog,
                                        queued_repository_intake_enabled=True))
        job = uuid4()
        self.catalog.research.queue_upload.return_value = RepositoryUpload(id=job, status="queued")
        content = b"inspection happens on the worker"
        headers = {**self.headers, "Content-Type": "application/zip"}
        path = self.path + "/repository-uploads"
        self.assertEqual(self.client.post(path, content=content, headers=headers).status_code, 409)
        response = enabled.post(path, content=content, headers=headers)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["id"], str(job))
        scope, who, _, raw = self.catalog.research.queue_upload.call_args.args
        self.assertEqual((scope.project_id, who.subject, raw), (self.project, "alice", content))
        self.catalog.research.ingest.assert_not_called()
        self.catalog.research.upload_status.return_value = RepositoryUpload(id=job, status="running")
        self.assertEqual(enabled.get(f"{path}/{job}", headers=_headers("bob")).status_code, 404)
        self.catalog.research.upload_status.assert_not_called()
        self.assertEqual(enabled.get(f"{path}/{job}", headers=self.headers).json()["status"], "running")

    def test_computation_report_rejects_pending_evaluation_and_hashes_download(self):
        terminal = ResearchLane(status="succeeded", attempt=1, evidence={"status": "confirmed_improvement"})
        queued = ResearchLane(status="queued", attempt=0)
        run = ResearchRun(plan_id=self.plan, plan_sha256="a" * 64, fixture="controlled_dedup_v1",
                          investigation=terminal, experiment=terminal, confirmation_required=True, confirmation=queued)
        self.assertIsNone(computation_report_bytes(run))
        objects = MemoryObjectStorage()
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=self.catalog,
                                       store=Store(objects=objects)))
        self.catalog.research_runs = Mock()
        self.catalog.research_runs.computation_report.return_value = None
        path = f"{self.path}/intakes/{self.plan}/computation-report"
        self.assertEqual(client.get(path, headers=self.headers).status_code, 404)
        content = computation_report_bytes(run.model_copy(update={"confirmation": terminal}))
        digest = hashlib.sha256(content).hexdigest()
        bucket, key = "ar-reports", f"{self.workspace}/{self.project}/{self.plan}/computation-report/{digest}.json"
        version = objects.put(bucket, key, content)
        self.catalog.research_runs.computation_report.return_value = ObjectRef(bucket, key, version, digest, len(content))
        response = client.get(path, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["evaluator"], terminal.evidence)
        self.assertEqual(response.content, content)
        self.assertEqual(digest, response.headers["X-Content-SHA256"])
        objects.objects[bucket, key] = b"corrupt"
        self.assertEqual(client.get(path, headers=self.headers).status_code, 503)

    def test_activity_paginates_more_than_one_hundred_transitions_without_duplicates(self):
        self.catalog.research_runs = Mock()
        events = tuple(ResearchLaneEvent(id=str(index), lane="experiment", status="running", attempt=1,
                                        occurred_at=datetime(2026, 1, 1, tzinfo=UTC))
                       for index in range(105, 0, -1))
        self.catalog.research_runs.activity.side_effect = lambda _scope, _who, _plan, before, limit: [
            event for event in events if before is None or int(event.id) < before
        ][:limit]
        path = f"{self.path}/intakes/{self.plan}/activity"
        self.assertEqual(self.client.get(path, headers=_headers("bob")).status_code, 404)
        self.catalog.research_runs.activity.assert_not_called()
        first = self.client.get(path, params={"limit": 100}, headers=self.headers)
        self.assertEqual(first.status_code, 200, first.text)
        next_page = self.client.get(path, params={"before": first.json()["next_cursor"]}, headers=self.headers)
        self.assertEqual(next_page.status_code, 200, next_page.text)
        self.assertIsNone(next_page.json()["next_cursor"])
        self.assertEqual([int(event["id"]) for event in first.json()["items"] + next_page.json()["items"]],
                         list(range(105, 0, -1)))

    def test_plan_uses_scoped_idempotency_key_and_denies_unrelated_project(self):
        self.catalog.research.create.return_value = ResearchPlan(
            id=self.plan, objective="Inventory export", domain="repository", snapshot_id=self.snapshot,
            state="scope_proposed", plan_sha256="a"*64, next_action="Review source scope.")
        body = {"objective": " Inventory export ", "domain": "repository", "snapshot_id": str(self.snapshot)}
        response = self.client.post(self.path + "/intakes", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 400)
        response = self.client.post(self.path + "/intakes", json=body,
                                    headers={**self.headers, "Idempotency-Key": "request-key"})
        self.assertEqual(response.status_code, 201, response.text)
        _, who, intake, key = self.catalog.research.create.call_args.args
        self.assertEqual((who.subject, intake.objective, intake.snapshot_id, key),
                         ("alice", "Inventory export", self.snapshot, "request-key"))
        self.catalog.research.read.reset_mock()
        response = self.client.get(f"{self.path}/intakes/{self.plan}", headers=_headers("bob"))
        self.assertEqual(response.status_code, 404)
        self.catalog.research.read.assert_not_called()

    def test_revision_requires_scoped_access_idempotency_and_a_plan_digest(self):
        path = f"{self.path}/intakes/{self.plan}"
        body = {"objective": "Preserve ordering during export", "plan_sha256": "a" * 64}
        headers = {**self.headers, "Idempotency-Key": "revision-key"}
        self.assertEqual(self.client.patch(path, json=body, headers=self.headers).status_code, 400)
        self.assertEqual(self.client.patch(path, json=body, headers=_headers("bob")).status_code, 404)
        self.assertEqual(self.client.patch(path, json=body | {"plan_sha256": "wrong"}, headers=headers).status_code, 422)
        self.catalog.research.revise.assert_not_called()
        self.catalog.research.revise.return_value = ResearchPlan(
            id=uuid4(), revision=2, supersedes_plan_id=self.plan, objective=body["objective"], domain="repository",
            snapshot_id=self.snapshot, next_action="Review scope", state="scope_proposed", plan_sha256="b" * 64)
        response = self.client.patch(path, json=body, headers=headers)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["supersedes_plan_id"], str(self.plan))
        scope, who, plan_id, revision, key = self.catalog.research.revise.call_args.args
        self.assertEqual((scope.project_id, who.subject, plan_id, revision.plan_sha256, key),
                         (self.project, "alice", self.plan, body["plan_sha256"], "revision-key"))
        self.assertFalse(revision.clear_python_evaluation)
        self.catalog.research.revise.reset_mock()
        self.assertEqual(self.client.patch(path, json=body | {"clear_python_evaluation": "true"},
                                           headers=headers).status_code, 422)
        self.catalog.research.revise.assert_not_called()
        result = self.client.patch(path, json=body | {"clear_python_evaluation": True},
                                   headers=headers | {"Idempotency-Key": "clear-python"})
        self.assertEqual(result.status_code, 201, result.text)
        self.assertTrue(self.catalog.research.revise.call_args.args[3].clear_python_evaluation)

    def test_history_uses_an_inclusive_scoped_anchor_and_omits_it_from_next_page(self):
        plans = [ResearchPlan(id=uuid4(), objective=f"Objective {i}", domain="repository", snapshot_id=None,
                              state="needs_input", plan_sha256="a"*64, next_action="Attach a ZIP.")
                 for i in range(3)]
        self.catalog.research.list.side_effect = [plans[:2], plans]
        first = self.client.get(self.path + "/intakes", params={"limit": 1}, headers=self.headers).json()
        self.assertEqual(first["items"][0]["id"], str(plans[0].id))
        second = self.client.get(self.path + "/intakes",
                                 params={"limit": 1, "cursor": first["next_cursor"]}, headers=self.headers).json()
        self.assertEqual(second["items"][0]["id"], str(plans[1].id))
        self.assertEqual(self.catalog.research.list.call_args.kwargs, {"after": plans[0].id, "limit": 3})

    def test_fixture_approval_requires_feature_admission_and_a_valid_digest(self):
        request = {"revision": 1, "plan_sha256": "a" * 64}
        path = f"{self.path}/intakes/{self.plan}/approve"
        self.catalog.research_runs = Mock()
        fixture_intake = {"objective": FIXTURE_OBJECTIVE, "domain": "repository", "fixture": "inventory_export_v1"}
        # The endpoint consults the saved plan before selecting its admission policy.
        # A bare Mock is truthy for python_evaluation_draft and isn't a saved fixture.
        self.catalog.research.read.return_value = ResearchPlan(
            id=self.plan, objective=FIXTURE_OBJECTIVE, domain="repository",
            next_action="Approve fixture", state="plan_ready",
            plan_sha256=request["plan_sha256"], fixture="inventory_export_v1",
        )
        disabled = self.client.post(self.path + "/intakes", json=fixture_intake,
                                    headers={**self.headers, "Idempotency-Key": "fixture"})
        self.assertEqual(disabled.status_code, 409)
        self.assertEqual(self.client.post(path, json=request, headers=self.headers).status_code, 409)
        self.catalog.research_runs.approve.assert_not_called()
        app = create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=self.catalog,
                         repository_fixture_enabled=True)
        client = TestClient(app)
        available = client.get(self.path + "/capabilities", headers=self.headers)
        self.assertEqual({item["id"] for item in available.json()["fixtures"]}, set(FIXTURES))
        self.assertTrue(available.json()["repository_review"])
        unavailable = self.client.get(self.path + "/capabilities", headers=self.headers)
        self.assertEqual(unavailable.json()["fixtures"], [])
        self.assertFalse(unavailable.json()["repository_review"])
        self.catalog.check_ready.side_effect = RuntimeError("missing repository schema")
        self.assertEqual(client.get("/health/ready").status_code, 503)
        self.catalog.check_ready.assert_called_once_with(include_research=True)
        self.catalog.check_ready.side_effect = None
        self.assertEqual(client.post(path, json=request | {"plan_sha256": "invalid"},
                                     headers=self.headers).status_code, 422)
        lane = ResearchLane(status="queued", attempt=0)
        self.catalog.research_runs.approve.return_value = ResearchRun(
            plan_id=self.plan, plan_sha256=request["plan_sha256"], investigation=lane, experiment=lane)
        response = client.post(path, json=request, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["experiment"]["status"], "queued")
        scope, who, plan_id, approval = self.catalog.research_runs.approve.call_args.args
        self.assertEqual((scope.project_id, who.subject, plan_id, approval.plan_sha256),
                         (self.project, "alice", self.plan, request["plan_sha256"]))

    def test_run_get_projects_verified_quotes_without_mutating_receipt(self):
        self.catalog.research_runs = Mock()
        path = f"{self.path}/intakes/{self.plan}/run"
        quote = "Transactions read from a snapshot."
        study = {
            "review_kind": "live_objective_study",
            "collected_public_sources": [{"id": "good", "excerpt": quote},
                                         {"id": "changed", "excerpt": "A different passage."},
                                         {"id": ["bad"], "excerpt": quote}, ["malformed source"]],
            "collected_project_sources": {"malformed": "not a source list"},
            "specialists": [{"evidence": False}, False],
            "citation_audit": [{"claims": [
                {"evidence_id": "good", "quote": quote, "quote_matched": True},
                {"evidence_id": "changed", "quote": quote, "quote_matched": True},
                {"evidence_id": ["bad"], "quote": quote, "quote_matched": True},
                {"evidence_id": "legacy", "quote": quote},
            ], "matching_quotes": 3, "unverified_citations": 1}],
        }
        lane = ResearchLane(status="succeeded", attempt=1, evidence=study)
        run = ResearchRun(plan_id=self.plan, plan_sha256="a" * 64, investigation=lane,
                          experiment=ResearchLane(status="queued", attempt=0))
        before = run.model_dump(mode="json")
        self.catalog.research_runs.read.return_value = run
        response = self.client.get(path, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        audit = response.json()["investigation"]["evidence"]["citation_audit"][0]
        self.assertEqual([claim.get("quote_matched") for claim in audit["claims"]], [True, False, False, None])
        self.assertNotIn("quote_matched", audit["claims"][3])
        self.assertEqual((audit["matching_quotes"], audit["unverified_citations"]), (1, 3))
        self.assertEqual(run.model_dump(mode="json"), before)

    def test_exact_project_reference_staging_gate_defaults_to_deny(self):
        from research.api.primary_app import PROJECT_PATH, reference_staging_writer_for_request

        key = f"{self.workspace}/{self.project}"
        url = f"{self.path}/intakes/{self.plan}/run/reference-workspaces/" + "a" * 64
        match = PROJECT_PATH.fullmatch(url)
        self.assertIsNotNone(match)
        writer = Mock()
        resolve = Mock(side_effect=[None, writer])
        commissioned, active = Mock(return_value=True), Mock(return_value=True)
        denied = Mock()
        checks = (commissioned, active, resolve, denied)
        for method, path, grant in (("POST", match, None), ("POST", match, f"{self.workspace}/{uuid4()}"),
                                    ("POST", PROJECT_PATH.fullmatch(url + "/extra"), key), ("GET", match, key)):
            self.assertIsNone(reference_staging_writer_for_request(method, path, grant, *checks))
        commissioned.assert_not_called()
        active.assert_not_called()
        resolve.assert_not_called()
        denied.assert_not_called()
        commissioned.return_value = False
        self.assertIsNone(reference_staging_writer_for_request("POST", match, key, *checks))
        commissioned.return_value = True
        active.return_value = False
        self.assertIsNone(reference_staging_writer_for_request("POST", match, key, *checks))
        resolve.assert_not_called()
        active.return_value = True
        self.assertIsNone(reference_staging_writer_for_request("POST", match, key, *checks))
        self.assertIs(reference_staging_writer_for_request("POST", match, key, *checks), writer)
        self.assertEqual(resolve.call_count, 2)
        self.assertEqual([call.args[0] for call in denied.call_args_list],
                         ["not_commissioned", "not_active", "writer_unavailable"])

    def test_reference_staging_startup_status_is_bounded_and_opt_in(self):
        from research.api.primary_app import reference_staging_startup_status

        scope = f"{self.workspace}/{self.project}"
        commissioned = Mock(return_value=True)
        active = Mock(return_value=True)
        writer = Mock(side_effect=PermissionError("private cause"))
        probes = (commissioned, active, writer)
        self.assertIsNone(reference_staging_startup_status(None, *probes))
        self.assertEqual(reference_staging_startup_status("invalid", *probes), {
            "selector_present": True, "active": False, "commissioned": False, "writer_available": False})
        for probe in probes:
            probe.assert_not_called()
        self.assertEqual(reference_staging_startup_status(scope, *probes), {
            "selector_present": True, "active": True, "commissioned": True, "writer_available": False})
        writer.side_effect = None
        self.assertTrue(reference_staging_startup_status(scope, *probes)["writer_available"])

    def test_reference_handler_denies_unconfigured_staging_and_uses_dedicated_writer(self):
        from research.api.object_storage import ObjectRef, baseline_source_metadata_eligible, sha256_hex

        writer = Mock()
        self.catalog.research_runs = Mock()
        self.catalog.content = Mock()
        lane = ResearchLane(status="succeeded", attempt=1, evidence={"review_kind": "live_objective_study"})
        self.catalog.research_runs.read.return_value = ResearchRun(
            plan_id=self.plan, plan_sha256="a" * 64, investigation=lane,
            experiment=ResearchLane(status="queued", attempt=0))
        digest = "b" * 64
        path = f"{self.path}/intakes/{self.plan}/run/reference-workspaces/{digest}"
        self.client.app.state.reference_workspace_staging = lambda _scope, _request: None
        headers = self.headers | {"Idempotency-Key": "reference-staging-test"}
        content = b'{"manifest":"canonical"}'
        with patch("research.persistence.python_baseline_publication.reference_manifest_from_study",
                   return_value=content) as manifest:
            blocked = self.client.post(path, headers=headers)
            self.assertEqual(blocked.status_code, 403, blocked.text)
            self.catalog.content.register_artifact.assert_not_called()
            self.client.app.state.reference_workspace_staging = lambda scope, _request: (
                writer if str(scope.project_id) == str(self.project) else None)
            self.catalog.content.register_artifact.return_value = {"saved": True}
            approved = self.client.post(path, headers=headers)
            self.assertEqual(approved.status_code, 201, approved.text)
            manifest.assert_called_with(lane.evidence, digest)
        _, _, actual_writer, _, actual_content, key = self.catalog.content.register_artifact.call_args.args
        self.assertIs(actual_writer, writer)
        self.assertEqual((actual_content, key), (content, "reference-staging-test"))
        self.assertEqual(self.catalog.content.register_artifact.call_args.kwargs, {"stage_reference": True})
        checksum = sha256_hex(content)
        scope = f"{self.workspace}/{self.project}"
        ref = ObjectRef("ar-artifacts", f"{scope}/reference-workspaces/{checksum}", "v1", checksum, len(content))
        self.assertTrue(baseline_source_metadata_eligible(self.workspace, self.project, ref, "application/json"))
        self.assertFalse(baseline_source_metadata_eligible(self.workspace, uuid4(), ref, "application/json"))
        wrong = ObjectRef(ref.bucket, f"{scope}/reference-workspaces/{digest}", "v1", checksum, len(content))
        self.assertFalse(baseline_source_metadata_eligible(self.workspace, self.project, wrong, "application/json"))

    def test_patch_download_requires_confirmed_evidence_and_hash_match(self):
        receipt = repository_fixture_report()
        self.catalog.research_runs = Mock()
        queued = ResearchLane(status="queued", attempt=0)
        path = f"{self.path}/intakes/{self.plan}/patch"
        self.catalog.research_runs.read.return_value = ResearchRun(
            plan_id=self.plan, plan_sha256="a"*64, investigation=queued, experiment=queued)
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)
        complete = ResearchLane(status="succeeded", attempt=1, evidence=receipt)
        self.catalog.research_runs.read.return_value = ResearchRun(
            plan_id=self.plan, plan_sha256="a"*64, investigation=queued, experiment=complete)
        response = self.client.get(path, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, receipt["patch"]["diff"].encode())
        self.assertEqual(response.headers["X-Content-SHA256"], receipt["patch"]["diff_sha256"])
        original = self.catalog.research_runs.read.return_value
        self.catalog.research_runs.read.return_value = original.model_copy(update={"mode": "static_review"})
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)
        self.catalog.research_runs.read.return_value = original
        self.catalog.research_runs.read.return_value = self.catalog.research_runs.read.return_value.model_copy(
            update={"control_state": "cancelled"})
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)
        self.catalog.research_runs.read.return_value = self.catalog.research_runs.read.return_value.model_copy(
            update={"control_state": "running"})
        receipt["patch"]["diff"] += "changed"
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 503)

    def test_execution_route_is_scoped_and_does_not_reapprove_investigation(self):
        self.catalog.research_runs = Mock()
        path = f"{self.path}/intakes/{self.plan}/run/execution"
        body = {"workspace_version_sha256": "b" * 64}
        self.assertEqual(self.client.post(path, json=body, headers=_headers("bob")).status_code, 404)
        self.assertEqual(self.client.post(path, json=body | {"workspace_version_sha256": "bad"},
                                          headers=self.headers).status_code, 422)
        self.catalog.research_runs.start_restricted_execution.assert_not_called()
        from research.kernel.research_contracts import RestrictedExecutionView

        lane = ResearchLane(status="succeeded", attempt=1, evidence={"original": "preserved"})
        self.catalog.research_runs.start_restricted_execution.return_value = ResearchRun(
            plan_id=self.plan, plan_sha256="a" * 64, investigation=lane, experiment=lane, mode="objective_review",
            restricted_execution=RestrictedExecutionView(status="queued", workspace_version_sha256="b" * 64),
        )
        response = self.client.post(path, json=body, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["investigation"]["evidence"], {"original": "preserved"})
        self.assertEqual(response.json()["restricted_execution"]["status"], "queued")
        scope, who, plan, version = self.catalog.research_runs.start_restricted_execution.call_args.args
        self.assertEqual((scope.project_id, who.subject, plan, version), (self.project, "alice", self.plan, "b" * 64))
        self.catalog.research_runs.approve.assert_not_called()

    def test_run_control_validates_revision_scope_and_disabled_resume(self):
        self.catalog.research_runs = Mock()
        path = f"{self.path}/intakes/{self.plan}/run/commands"
        body = {"action": "resume", "control_revision": 1}
        self.assertEqual(self.client.post(path, json=body, headers=self.headers).status_code, 409)
        body["action"] = "cancel"
        self.assertEqual(self.client.post(path, json=body | {"control_revision": -1}, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.post(path, json=body, headers=_headers("bob")).status_code, 404)
        self.catalog.research_runs.command.assert_not_called()
        lane = ResearchLane(status="cancelled", attempt=0)
        self.catalog.research_runs.command.return_value = ResearchRun(
            plan_id=self.plan, plan_sha256="a" * 64, investigation=lane, experiment=lane,
            control_state="cancelled", control_revision=2)
        response = self.client.post(path, json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["control_state"], "cancelled")
        scope, who, plan_id, command = self.catalog.research_runs.command.call_args.args
        self.assertEqual((scope.project_id, who.subject, plan_id, command.action, command.control_revision),
                         (self.project, "alice", self.plan, "cancel", 1))

    def test_registered_cancellation_accepts_exact_browser_json_without_weakening_scope(self):
        self.catalog.research_runs = Mock()
        path = f"{self.path}/intakes/{self.plan}/run/commands"
        comparison = uuid4()
        body = {"action": "cancel_registered_experiment", "control_revision": 2,
                "plan_sha256": "a" * 64, "comparison_id": str(comparison)}
        for invalid in (body | {"comparison_id": "not-a-uuid"},
                        body | {"comparison_id": 12345},
                        body | {"comparison_id": None},
                        body | {"plan_sha256": "wrong"},
                        body | {"control_revision": "2"},
                        body | {"action": "cancel"}):
            with self.subTest(invalid=invalid):
                response = self.client.post(path, json=invalid, headers=self.headers)
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.post(path, json=body, headers=_headers("bob")).status_code, 404)
        self.catalog.research_runs.command.assert_not_called()
        lane = ResearchLane(status="reconciling", attempt=1)
        self.catalog.research_runs.command.return_value = ResearchRun(
            plan_id=self.plan, plan_sha256=body["plan_sha256"], investigation=lane, experiment=lane,
            control_state="cancelled", control_revision=3, registered_experiment_cleanup_pending=True)
        response = self.client.post(path, json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["registered_experiment_cleanup_pending"])
        scope, who, plan, command = self.catalog.research_runs.command.call_args.args
        self.assertEqual((scope.project_id, who.subject, plan, command.comparison_id,
                          command.control_revision, command.plan_sha256),
                         (self.project, "alice", self.plan, comparison, 2, body["plan_sha256"]))

    def test_feature_flags_patch_download_is_bound_to_the_run_fixture(self):
        evidence = flags_evaluator.experiment()
        complete = ResearchLane(status="succeeded", attempt=1, evidence=evidence)
        self.catalog.research_runs = Mock()
        run = ResearchRun(plan_id=self.plan, plan_sha256="a" * 64, investigation=complete, experiment=complete,
                          fixture="feature_flags_v1", confirmation_required=True)
        self.catalog.research_runs.read.return_value = run
        path = f"{self.path}/intakes/{self.plan}/patch"
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)
        run = run.model_copy(update={"confirmation": complete})
        self.catalog.research_runs.read.return_value = run
        response = self.client.get(path, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("repository_flags.patch", response.headers["content-disposition"])
        self.assertEqual(hashlib.sha256(response.content).hexdigest(), evidence["patch"]["diff_sha256"])
        self.catalog.research_runs.read.return_value = run.model_copy(update={"fixture": "inventory_export_v1"})
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 503)


class ResearchPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        self.actor = uuid4()
        self.cursor = Mock(rowcount=1)
        self.who = object()
        self.authorize = Mock(side_effect=self.transaction)
        self.repository = PostgresResearchIntake(self.authorize)

    @contextmanager
    def transaction(self, workspace_id, who, *, write=False):
        self.assertEqual(workspace_id, self.scope.workspace_id)
        self.assertIs(who, self.who)
        yield self.cursor, self.actor

    def test_preview_selected_dataset_only_exposes_verified_binding_presence(self):
        from types import SimpleNamespace

        dataset_id, version_id = uuid4(), uuid4()
        digest = "a" * 64
        body = SimpleNamespace(dataset_version_id=version_id, source_version_ids=[], repo_context_id=None,
                               reference_baseline_artifact_id=None)
        selected_row = ("Frozen data", dataset_id, digest)
        self.cursor.fetchone.side_effect = [("active",), selected_row] * 2
        with patch("research.persistence.research_intake._trusted_scalar_reference") as reference:
            reference.return_value = object()
            result = self.repository.preview_study_attachments(self.scope, self.who, body)
            self.assertEqual(result, {"contents_included": False, "development_dataset": "Frozen data",
                                      "frozen_development_binding": True})
            reference.assert_called_once_with(self.cursor, self.scope, {
                "dataset_id": str(dataset_id), "version_id": str(version_id), "manifest_sha256": digest}, "mae")
            reference.return_value = None
            self.assertEqual(self.repository.preview_study_attachments(self.scope, self.who, body),
                             {"contents_included": False, "development_dataset": "Frozen data"})

    def test_preview_reference_selection_is_scoped_and_metadata_only(self):
        from types import SimpleNamespace

        artifact_id = uuid4()
        body = SimpleNamespace(dataset_version_id=None, source_version_ids=[], repo_context_id=None,
                               reference_baseline_artifact_id=artifact_id)
        staged_digest = "a" * 64
        scoped = f"{self.scope.workspace_id}/{self.scope.project_id}"
        self.cursor.fetchone.side_effect = [
            ("active",), ("ar-artifacts", f"{scoped}/reference-workspaces/{staged_digest}", "v1",
                          staged_digest, 52), ("active",), None,
        ]
        self.assertEqual(self.repository.preview_study_attachments(self.scope, self.who, body),
                         {"contents_included": False, "selected_reference_present": True})
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         (self.scope.workspace_id, self.scope.project_id, artifact_id))
        with self.assertRaises(Problem) as denied:
            self.repository.preview_study_attachments(self.scope, self.who, body)
        self.assertEqual(denied.exception.code, "REFERENCE_BASELINE_UNAVAILABLE")

    def test_uninterpreted_objectives_stay_pending_and_keep_explicit_choices(self):
        cases = (
            ("Develop a forecast of CO2 from NOAA observations with a 12-month horizon.", "greenfield_engineering", False),
            ("Compare sorting algorithms on stability and runtime using generated cases.", "algorithm_experimentation", True),
            ("Compare RAG methodologies using only peer-reviewed documents.", "exploratory_research", False),
            ("Build an argument that there are infinitely many primes; use no dataset or code.", "greenfield_engineering", False),
            ("Design a warehouse ingestion system; compare failure recovery but write no code.", "greenfield_engineering", False),
            ("Analyze a software repository's parser behavior and propose tests.", "exploratory_research", False),
        )
        for objective, _keyword_hint, generate in cases:
            with self.subTest(objective=objective):
                saved = []
                def capture(sql, args):
                    if "INSERT INTO ar.research_intakes" in sql:
                        saved.append((args[5], json.loads(args[-1])))
                self.cursor.reset_mock()
                self.cursor.execute.side_effect = capture
                responses = iter([("active",), None, ("active",)])
                self.cursor.fetchone.side_effect = lambda: saved[0] if saved else next(responses)
                constraints = ["Do not fetch external resources in this review."]
                plan = self.repository.create(self.scope, self.who, ResearchIntake(
                    objective=objective, constraints=constraints, generate_workspace=generate), "test")
                self.assertEqual((plan.objective, plan.constraints, plan.requested_domain, plan.domain),
                                 (objective, constraints, "auto", "auto"))
                self.assertEqual(plan.title, "Objective review")
                self.assertEqual(plan.generate_workspace, generate)
                self.assertTrue(plan.objective_review_pending)
                self.assertEqual(plan.state, "needs_input")
                self.assertIsNone(plan.experimental_execution_scope)
                self.assertIsNone(plan.methodology)
                self.assertIsNone(plan.development_dataset)
                self.assertFalse(any(resource.required for resource in plan.required_resources))
                self.assertFalse(any("FROM ar.dataset_versions" in call.args[0] for call in self.cursor.execute.call_args_list))

    def test_auto_revision_reconsiders_objective_without_overriding_explicit_method(self):
        for preference, expected in (("auto", "exploratory_research"),
                                     ("greenfield_engineering", "greenfield_engineering"),
                                     (None, "greenfield_engineering")):
            with self.subTest(preference=preference):
                parent = ResearchPlan(id=uuid4(), objective="Build a scheduling service.", domain="greenfield_engineering",
                                      requested_domain=preference, state="plan_ready", next_action="Review", plan_sha256="a" * 64)
                revision = ResearchRevision(objective="Compare sorting algorithms for stability.", plan_sha256=parent.plan_sha256)
                self.repository.read = Mock(return_value=parent)
                with patch.object(self.repository, "_save_plan") as save:
                    self.repository.revise(self.scope, self.who, parent.id, revision, "revision")
                intake = save.call_args.args[2]
                self.assertEqual(resolve_method(intake), expected)
                self.assertEqual(intake.generate_workspace, parent.generate_workspace)

    def test_deployed_legacy_implicit_workspace_replays_without_rewriting_old_plan(self):
        plan = ResearchPlan(id=uuid4(), objective="Design a scheduling service.", domain="greenfield_engineering",
                            state="plan_ready", next_action="Review", plan_sha256="a" * 64, generate_workspace=True)
        body = ResearchIntake(objective=plan.objective)
        old_digest = fingerprint({"objective": plan.objective, "domain": "auto", "snapshot_id": None,
                                  "generate_workspace": True})
        self.cursor.fetchone.side_effect = [("active",), (old_digest, plan.model_dump(mode="json"))]
        self.assertEqual(self.repository.create(self.scope, self.who, body, "legacy"), plan)
        self.assertFalse(any("INSERT INTO ar.research_intakes" in call.args[0] for call in self.cursor.execute.call_args_list))

    def test_scoped_selected_dataset_is_pinned_without_fixed_domain_or_workspace(self):
        dataset, version = uuid4(), uuid4()
        intake = ResearchIntake(objective="Compare ranking algorithms", python_evaluation_draft=True,
                                dataset_version_id=version, generate_workspace=True, require_objective_completeness=True)
        written = []
        def record(sql, args):
            if "INSERT INTO ar.research_intakes" in sql:
                written.append((args[5], json.loads(args[-1])))
        self.cursor.execute.side_effect = record
        rows = iter([("active",), None, (dataset, version, "Development inputs", "a" * 64), ("active",)])
        self.cursor.fetchone.side_effect = lambda: written[0] if written else next(rows)
        plan = self.repository.create(self.scope, self.who, intake, "data-pin", require_python_plan_review=True)
        self.assertTrue(plan.objective_review_pending)
        self.assertIsNone(plan.methodology)
        self.assertEqual(plan.development_dataset.version_id, version)
        self.assertEqual(written[0][1]["development_dataset"]["manifest_sha256"], "a" * 64)
        self.assertTrue(plan.python_plan_review_required)

        written.clear()
        self.cursor.fetchone.side_effect = [("active",), None, None]
        with self.assertRaises(Problem) as error:
            self.repository.create(self.scope, self.who, intake, "wrong-scope", require_python_plan_review=True)
        self.assertEqual(error.exception.status, 404)
        self.assertFalse(written)

    def test_prior_outcomes_are_pinned_without_copying_private_evidence(self):
        old = uuid4()
        prior = ResearchMemory(plan_id=old, plan_sha256="a" * 64, receipt_sha256="b" * 64,
                               objective="Preserve row order", domain="repository",
                               outcome="no_qualifying_candidate", evidence="development")
        intake = ResearchIntake(objective="Improve retrieval", domain="rag_retrieval", prior_plan_id=old)
        response = iter([("active",), None, ("active",)])
        saved = []

        def record(sql, args):
            if "INSERT INTO ar.research_intakes" in sql:
                saved.append((args[5], json.loads(args[-1])))

        self.cursor.execute.side_effect = record
        self.cursor.fetchone.side_effect = lambda: saved[0] if saved else next(response)
        with patch("research.persistence.research_intake.research_memory", return_value=[prior]) as load:
            plan = self.repository.create(self.scope, self.who, intake, "reference")
        load.assert_called_once_with(self.cursor, self.scope, plan_id=old)
        self.assertEqual(plan.prior_evidence, prior)
        self.assertEqual(saved[0][1]["prior_evidence"]["receipt_sha256"], "b" * 64)
        self.cursor.fetchone.side_effect = [("active",), None]
        with patch("research.persistence.research_intake.research_memory", return_value=[]):
            with self.assertRaises(Problem) as error:
                self.repository.create(self.scope, self.who, intake, "unclear-reference")
        self.assertEqual(error.exception.status, 404)
        self.assertEqual(len(saved), 1)

    def test_adopting_specialist_scope_pins_receipt_in_a_new_revision(self):
        objective = "Improve inventory export"
        manifest = inspect_zip(source_zip([
            ("inventory/export.py", "def export(): return []"),
            ("inventory/helper.py", "from inventory.export import export"),
            ("tests/test_flow.py", "from inventory.helper import export"),
        ]))
        paths, findings, hypothesis = propose_scope(objective, manifest)
        parent = ResearchPlan(id=uuid4(), objective=objective, domain="repository", snapshot_id=uuid4(),
                              scope=paths, findings=findings, hypothesis=hypothesis, next_action="Review scope",
                              state="scope_proposed", plan_sha256="a" * 64)
        document = parent.model_dump(mode="json")
        pin, policy = fingerprint(manifest), repository_review_fingerprint()
        dependency = review_repository("experiment", document, manifest, pin, policy)
        specialist = follow_up_repository(document, manifest, pin, policy, dependency, fingerprint(dependency))
        written = []

        def capture_insert(sql, args):
            if "INSERT INTO ar.research_intakes" in sql:
                written.append((args[5], json.loads(args[-1])))

        self.cursor.execute.side_effect = capture_insert
        responses = iter([("active",), (document, None, None), ("active",), None, None, (False,),
                          (manifest,), (specialist,), ("active",), None, None, (False,)])
        self.cursor.fetchone.side_effect = lambda: written[0] if written else next(responses)
        revised = self.repository.revise(self.scope, self.who, parent.id,
                                        ResearchRevision(objective=objective, plan_sha256=parent.plan_sha256,
                                                         adopt_specialist_scope=True), "adopt-tests")
        self.assertEqual(revised.revision, 2)
        self.assertEqual(revised.snapshot_id, parent.snapshot_id)
        self.assertEqual(revised.adopted_specialist_sha256, fingerprint(specialist))
        self.assertEqual({item.path for item in revised.scope},
                         {"inventory/export.py", "inventory/helper.py", "tests/test_flow.py"})
        remembered = ResearchMemory(plan_id=parent.id, plan_sha256=parent.plan_sha256, receipt_sha256="b" * 64,
                                    objective=objective, domain="repository", outcome="static_review_completed", evidence="static")
        written.clear()
        responses = iter([("active",), None, (manifest,), (specialist,), ("active",)])
        with patch("research.persistence.research_intake.research_memory", return_value=[remembered]):
            memory_plan = self.repository.create(self.scope, self.who, ResearchIntake(
                objective=objective, domain="repository", snapshot_id=parent.snapshot_id, prior_plan_id=parent.id), "remember-tests")
        self.assertEqual(memory_plan.prior_evidence, remembered)
        self.assertEqual(memory_plan.adopted_specialist_sha256, fingerprint(specialist))
        self.assertEqual(memory_plan.scope, revised.scope)

    def test_revision_reuses_exact_snapshot_and_binds_idempotency_to_the_predecessor(self):
        parent = ResearchPlan(id=uuid4(), objective="Improve inventory", domain="repository", snapshot_id=uuid4(),
                              next_action="Review scope", state="scope_proposed", plan_sha256="a" * 64)
        parent_json = parent.model_dump(mode="json")
        revision = ResearchRevision(objective="Improve inventory export ordering", plan_sha256=parent.plan_sha256)
        written = []

        def capture_insert(sql, args):
            if "INSERT INTO ar.research_intakes" in sql:
                written.append((args, json.loads(args[-1])))

        self.cursor.execute.side_effect = capture_insert
        responses = iter([("active",), (parent_json, None, None), ("active",), None, None, (False,),
                          (inspect_zip(source_zip(SOURCES)),), ("active",), None, None, (False,)])

        def fetch():
            return (written[0][0][5], written[0][1]) if written else next(responses)

        self.cursor.fetchone.side_effect = fetch
        revised = self.repository.revise(self.scope, self.who, parent.id, revision, "revise")
        self.assertNotEqual(revised.id, parent.id)
        self.assertNotEqual(revised.plan_sha256, parent.plan_sha256)
        self.assertEqual((revised.revision, revised.supersedes_plan_id, revised.snapshot_id), (2, parent.id, parent.snapshot_id))
        self.assertEqual(written[0][0][7], parent.id)
        self.assertIn("inventory/export.py", [item.path for item in revised.scope])
        self.assertTrue(revised.objective_review_pending)
        self.assertIsNone(revised.objective_understanding)
        self.assertEqual(parent_json["objective"], "Improve inventory")
        replay = (written[0][0][5], written[0][1])
        self.cursor.fetchone.side_effect = [("active",), (parent_json, None, revised.id), ("active",), replay]
        self.assertEqual(self.repository.revise(self.scope, self.who, parent.id, revision, "revise"), revised)
        self.assertEqual(len(written), 1)

    def test_revision_checks_for_a_concurrent_successor_before_inserting(self):
        parent = ResearchPlan(id=uuid4(), objective="Find manuals", domain="rag_retrieval", snapshot_id=None,
                              next_action="Select protocol", state="needs_input", plan_sha256="a" * 64)
        revision = ResearchRevision(objective="Find setup manuals", plan_sha256=parent.plan_sha256)
        self.cursor.fetchone.side_effect = [("active",), (parent.model_dump(mode="json"), None, None),
                                           ("active",), None, None, (False,), ("active",), None, (uuid4(),)]
        with self.assertRaises(Problem) as superseded:
            self.repository.revise(self.scope, self.who, parent.id, revision, "new-revision")
        self.assertEqual(superseded.exception.code, "RESEARCH_PLAN_SUPERSEDED")
        self.assertFalse(any("INSERT INTO ar.research_intakes" in call.args[0] for call in self.cursor.execute.call_args_list))

    def test_revision_cannot_attach_a_snapshot_from_another_project(self):
        parent = ResearchPlan(id=uuid4(), objective="Improve inventory", domain="repository", snapshot_id=None,
                              next_action="Attach source", state="needs_input", plan_sha256="a" * 64)
        revision = ResearchRevision(objective=parent.objective, plan_sha256=parent.plan_sha256, snapshot_id=uuid4())
        self.cursor.fetchone.side_effect = [("active",), (parent.model_dump(mode="json"), None, None),
                                           ("active",), None, None, (False,), None]
        with self.assertRaises(Problem) as denied:
            self.repository.revise(self.scope, self.who, parent.id, revision, "foreign-snapshot")
        self.assertEqual(denied.exception.status, 404)
        self.assertEqual(self.cursor.execute.call_args.args[1],
                         (self.scope.workspace_id, self.scope.project_id, revision.snapshot_id))

    def test_registers_only_the_verified_archive_version(self):
        archive = source_zip(SOURCES)
        inspected = inspect_zip(archive)
        objects = Mock()
        objects.put.return_value = "exact-version"
        objects.read.return_value = archive
        self.cursor.fetchone.side_effect = [
            ("active",), None, ("active",), ("staging",), ("active",),
            None, (None,), ("exact-version", inspected),
        ]
        snapshot = self.repository.ingest(self.scope, self.who, objects, archive)
        self.assertEqual(snapshot.manifest_sha256, inspected["manifest_sha256"])
        ref = objects.read.call_args.args[0]
        self.assertEqual((ref.version_id, ref.sha256), ("exact-version", snapshot.archive_sha256))
        self.assertTrue(ref.key.startswith(f"{self.scope.workspace_id}/{self.scope.project_id}/repository/"))
        self.assertTrue(self.authorize.call_args.kwargs["write"])

        self.cursor.reset_mock()
        self.cursor.fetchone.side_effect = [
            ("active",), None, ("active",), ("staging",), ("active",), None, (None,),
        ]
        objects.read.return_value = b"corrupt"
        with self.assertRaises(ObjectStorageError):
            self.repository.ingest(self.scope, self.who, objects, archive)
        statements = [call.args[0] for call in self.cursor.execute.call_args_list]
        self.assertFalse(any("INSERT INTO ar.repository_snapshots" in sql for sql in statements))

    def test_archive_and_foreign_snapshot_cannot_create_a_plan(self):
        intake = ResearchIntake(objective="Improve export", domain="repository", snapshot_id=uuid4())
        self.cursor.fetchone.side_effect = [("archived",)]
        with self.assertRaises(Problem) as caught:
            self.repository.create(self.scope, self.who, intake, "key")
        self.assertEqual(caught.exception.code, "PROJECT_ARCHIVED")
        self.cursor.fetchone.side_effect = [("active",), None, None]
        with self.assertRaises(Problem) as caught:
            self.repository.create(self.scope, self.who, intake, "key")
        self.assertEqual(caught.exception.status, 404)

    def test_source_cannot_read_outside_the_plan_scope(self):
        self.cursor.fetchone.side_effect = [("active",), ({"scope": [{"path": "inside.py"}]}, None, None, None, None, None)]
        objects = Mock()
        with self.assertRaises(Problem) as caught:
            self.repository.source(self.scope, self.who, uuid4(), "outside.py", objects)
        self.assertEqual(caught.exception.status, 404)
        objects.read.assert_not_called()

    def test_feature_flags_plan_pins_source_and_rejects_an_uploaded_snapshot(self):
        fixture = FIXTURES["feature_flags_v1"]
        intake = ResearchIntake(objective=FLAGS_OBJECTIVE, domain="repository", fixture="feature_flags_v1")
        with self.assertRaises(Problem) as mismatch:
            self.repository.create(self.scope, self.who, intake.model_copy(update={"snapshot_id": uuid4()}), "key")
        self.assertEqual(mismatch.exception.code, "FIXTURE_PLAN_MISMATCH")
        self.authorize.assert_not_called()
        written = []

        def capture_insert(sql, args):
            if "INSERT INTO ar.research_intakes" in sql:
                written.append((args[5], json.loads(args[-1])))

        self.cursor.execute.side_effect = capture_insert
        responses = iter([lambda: ("active",), lambda: None, lambda: ("active",), lambda: written[0]])
        self.cursor.fetchone.side_effect = lambda: next(responses)()
        plan = self.repository.create(self.scope, self.who, intake, "key")
        self.assertEqual((plan.fixture, plan.fixture_sha256, plan.scope[0].path),
                         ("feature_flags_v1", fixture.fingerprint(), fixture.path))
        objects = Mock()
        self.cursor.fetchone.side_effect = [("active",), (written[0][1], None, None, None, None, None, None)]
        result = self.repository.source(self.scope, self.who, plan.id, fixture.path, objects)
        self.assertEqual(result.sha256, hashlib.sha256(fixture.source().encode()).hexdigest())
        objects.read.assert_not_called()

    def test_historical_fixture_source_requires_the_verified_original_hash(self):
        fixture = FIXTURES["feature_flags_v1"]
        old = {"fixture_sha256": "d" * 64, "fixture": "feature_flags_v1", "scope": [{"path": fixture.path}]}
        evidence = {"status": "verified_fixture_patch", "path": fixture.path,
                    "base_sha256": hashlib.sha256(fixture.source().encode()).hexdigest()}
        plan = uuid4()
        self.cursor.fetchone.side_effect = [("active",), (old, None, None, None, None, None, evidence)]
        self.assertEqual(self.repository.source(self.scope, self.who, plan, fixture.path, Mock()).sha256,
                         evidence["base_sha256"])
        self.cursor.fetchone.side_effect = [("active",), (old, None, None, None, None, None, evidence | {"base_sha256": "b" * 64})]
        with self.assertRaises(Problem) as mismatch:
            self.repository.source(self.scope, self.who, plan, fixture.path, Mock())
        self.assertEqual(mismatch.exception.code, "FIXTURE_CHANGED")

    @patch("research.api.durable_reports.PostgresCampaignCommands")
    def test_retrieval_campaign_and_plan_link_use_the_same_authorized_transaction(self, commands):
        plan_id, campaign_id = uuid4(), uuid4()
        body = CampaignCreate.model_validate({
            "objective": "Recover manuals", "hypothesis": "Tune BM25", "budget_limit_micros": 0,
            "durable": {"protocol_id": str(uuid4()), "research_plan_id": str(plan_id), "start_immediately": False,
                        "baseline_config": {"bm25_b": 0.75}, "candidates": [{"bm25_b": 0.3}]},
        })
        catalog = PostgresReportCatalog(Mock())
        catalog._authorized = self.authorize
        catalog._campaigns = Mock(return_value=["campaign view"])
        commands.return_value.create_and_start.return_value = campaign_id
        self.cursor.fetchone.side_effect = [("active",), ("rag_retrieval", body.objective), None, (campaign_id,)]
        self.assertEqual(catalog.create_campaign(self.scope, self.who, body, "key"), "campaign view")
        create = commands.return_value.create_and_start.call_args
        self.assertIs(create.args[0], self.cursor)
        self.assertEqual(create.kwargs["idempotency_key"], f"{plan_id}:key")
        insert = next(call for call in self.cursor.execute.call_args_list if "INSERT INTO ar.research_campaign_links" in call.args[0])
        self.assertEqual(insert.args[1], (self.scope.workspace_id, self.scope.project_id, plan_id, campaign_id))
        self.cursor.fetchone.side_effect = [("active",), ("rag_retrieval", body.objective), None, (uuid4(),)]
        with self.assertRaises(Problem) as conflict:
            catalog.create_campaign(self.scope, self.who, body, "other-key")
        self.assertEqual(conflict.exception.code, "RESEARCH_PLAN_ALREADY_LINKED")
        self.cursor.fetchone.side_effect = [("active",), ("repository", body.objective)]
        commands.return_value.create_and_start.reset_mock()
        with self.assertRaises(Problem) as mismatch:
            catalog.create_campaign(self.scope, self.who, body, "key")
        self.assertEqual(mismatch.exception.code, "RESEARCH_PLAN_MISMATCH")
        commands.return_value.create_and_start.assert_not_called()
        self.cursor.fetchone.side_effect = [("active",), ("rag_retrieval", body.objective), (uuid4(),)]
        with self.assertRaises(Problem) as superseded:
            catalog.create_campaign(self.scope, self.who, body, "old-plan")
        self.assertEqual(superseded.exception.code, "RESEARCH_PLAN_SUPERSEDED")
        commands.return_value.create_and_start.assert_not_called()
