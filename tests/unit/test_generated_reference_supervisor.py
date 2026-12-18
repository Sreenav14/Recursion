"""Generated comparator handoff uses the existing independent preparation lane."""
from contextlib import nullcontext
from dataclasses import asdict
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from research.development import python_baseline_setup as setup
from research.evaluation.reference_manifests import (
    PERSISTENCE, POPULARITY, SEASONAL_LAG, reference_manifest_from_pins,
)
from research.evaluation.research_metrics import ResearchMetricSpec
from research.kernel import Scope
from research.kernel.research_contracts import PlannedGeneratedReference
from research.kernel.research_resources import MIB, ResearchResourceBudget


class GeneratedReferenceSupervisorTests(TestCase):
    def test_only_the_exact_additional_project_may_request_setup(self):
        permitted = Scope.parse(uuid4(), uuid4())
        for other in (Scope.parse(permitted.workspace_id, uuid4()), Scope.parse(uuid4(), permitted.project_id)):
            with self.assertRaises(PermissionError):
                setup.pending_python_reference(self.connect, other, approved_scopes={permitted})
        self.connect.assert_not_called()
        self.cursor.fetchone.side_effect = [(True,), None]
        self.assertIsNone(setup.pending_python_reference(self.connect, permitted, approved_scopes={permitted}))
        self.assertEqual(self.cursor.execute.call_args.args[1], (permitted.workspace_id, permitted.project_id))

    def test_intake_reads_only_the_enrolled_projects_feature_version(self):
        from research.api.object_storage import ObjectRef, ObjectStorageError
        from research.development.reference_feature_store import ReferenceFeatureStore

        scope = Scope.parse(uuid4(), uuid4())
        key = f"{scope.workspace_id}/{scope.project_id}"
        env = {"RECURSION_PYTHON_PROJECT_SCOPES": key,
               "RECURSION_PYTHON_REVIEW_FEATURE_KEYS": json.dumps({key: ["access", "secret"]})}
        store = ReferenceFeatureStore(env, Mock())
        ref = ObjectRef("ar-sources", f"research-features/{key}/{uuid4()}/{uuid4()}/" + "a"*64,
                        "version", "a"*64, 10)
        with patch("research.development.scoped_lab_python._scoped_store") as build:
            build.return_value.read.return_value = b"verified"
            self.assertEqual(store.read(ref), b"verified")
            self.assertEqual(build.call_args.args[:2], ("feature-reader", scope))
            env["RECURSION_PYTHON_HOT_STORAGE_FILE"] = "missing"
            with self.assertRaises(ObjectStorageError):
                store.read(ref)
            build.assert_called_once()

    def setUp(self):
        self.scope = Scope.parse(UUID(setup.REGULAR_WORKSPACE), uuid4())
        self.plan = uuid4()
        self.selected = {"dataset_id": str(uuid4()), "version_id": str(uuid4()),
                         "manifest_sha256": "a" * 64}
        self.resources = ResearchResourceBudget(1, 256*MIB, 128*MIB, 40, 4, 2,
            128*MIB, 64, 32, 64*1024, 4096, 4096, 0, 0, 0, 4096, 100, 250, 65536)
        self.cursor = Mock()
        self.conn = Mock()
        self.conn.transaction.return_value = nullcontext()
        self.conn.cursor.return_value = nullcontext(self.cursor)
        self.connect = Mock(return_value=nullcontext(self.conn))

    def recipe(self, method, metric, period=None):
        built = reference_manifest_from_pins(method=method, feature_sha256="b"*64,
            training_sha256="c"*64, metric=metric, period=period)
        raw = dict(method=method, metric=metric.metric, k=metric.k, period=period,
            feature_sha256=built.feature_sha256, training_sha256=built.training_sha256,
            schema_sha256="d"*64, manifest_sha256=built.manifest_sha256,
            workspace_version_sha256=built.workspace_version_sha256)
        return built, raw

    def pending(self, objective, raw, resources=None):
        self.cursor.fetchone.side_effect = [(True,), (
            self.plan, "e"*64, objective, self.selected,
            asdict(resources or self.resources), raw, [],
            None, None, None, None, None, None, [],
        )]
        return setup.pending_python_reference(self.connect, self.scope)

    def test_generated_references_discovered_and_prepared_using_exact_manifest(self):
        for objective, method, metric, period in (
            ("Forecast with MAE against the same month of the previous year.",
             SEASONAL_LAG, ResearchMetricSpec("mae"), 12),
            ("Predict with RMSE against the last training observation.",
             PERSISTENCE, ResearchMetricSpec("rmse"), None),
            ("Evaluate NDCG@5 against item popularity.",
             POPULARITY, ResearchMetricSpec("ndcg_at_k", 5), None),
        ):
            with self.subTest(method=method):
                built, raw = self.recipe(method, metric, period)
                pending = self.pending(objective, raw)
                self.assertIsInstance(pending.recipe, PlannedGeneratedReference)
                self.assertIsNone(pending.source)
                self.assertEqual((pending.proposal.metric, pending.proposal.k), (metric.metric, metric.k))
                runtime = SimpleNamespace(image_ref="approved-image", digest="f"*64)
                transport = Mock()
                transport._transaction.return_value = nullcontext(self.cursor)
                prepared, store = Mock(), Mock()
                with (patch.object(setup, "pending_python_reference", return_value=pending),
                      patch.object(setup, "ObjectResultTransport", return_value=transport),
                      patch.object(setup.RuntimeCatalog, "approved", return_value={runtime.digest: runtime}),
                      patch.object(setup.RuntimeCatalog, "_python_eligible", return_value=True),
                      patch.object(setup, "prepare_python_baseline", return_value=prepared) as prepare):
                    result = setup.prepare_owner_python_reference(self.connect, self.connect,
                        self.scope, source_store=store, cached=lambda _: True)
                self.assertEqual(result, (transport, prepared))
                self.assertEqual(prepare.call_args.kwargs["baseline_manifest"], json.loads(built.manifest_bytes))
                self.assertEqual(prepare.call_args.kwargs["baseline_manifest_sha256"], built.manifest_sha256)
                self.assertEqual(prepare.call_args.kwargs["runtime_sha256"], runtime.digest)
                store.assert_not_called()

    def test_cutoff_mismatch_and_incompatible_metric_fail_closed(self):
        _, raw = self.recipe(POPULARITY, ResearchMetricSpec("ndcg_at_k", 5))
        self.assertIsNone(self.pending("Evaluate NDCG@3 against item popularity.", raw))
        self.assertIsNone(self.pending("Evaluate MAE against item popularity.", raw))

    def test_owner_pinned_arbitrary_ranking_reference_uses_same_review_path(self):
        digest = "f"*64
        key = f"{self.scope.workspace_id}/{self.scope.project_id}/manual/{digest}"
        self.cursor.fetchone.side_effect = [(True,), (
            self.plan, "e"*64, "Compare NDCG@5 against a user-selected matrix factorization model.",
            self.selected, asdict(self.resources), None, [],
            "ar-artifacts", key, "version-1", digest, 1000, "application/json", [],
        )]
        pending = setup.pending_python_reference(self.connect, self.scope)
        self.assertIsNotNone(pending)
        self.assertIsNone(pending.recipe)
        self.assertEqual(pending.source.sha256, digest)
        self.assertEqual((pending.proposal.metric, pending.proposal.k), ("ndcg_at_k", 5))

    def test_manifest_tampering_never_reaches_preparation(self):
        _, raw = self.recipe(PERSISTENCE, ResearchMetricSpec("mae"))
        pending = self.pending("Predict with MAE against the last training observation.",
                               raw | {"manifest_sha256": "0"*64})
        runtime = SimpleNamespace(image_ref="approved-image", digest="f"*64)
        transport = Mock()
        transport._transaction.return_value = nullcontext(self.cursor)
        with (patch.object(setup, "pending_python_reference", return_value=pending),
              patch.object(setup, "ObjectResultTransport", return_value=transport),
              patch.object(setup.RuntimeCatalog, "approved", return_value={runtime.digest: runtime}),
              patch.object(setup.RuntimeCatalog, "_python_eligible", return_value=True),
              patch.object(setup, "prepare_python_baseline") as prepare,
              patch("research.persistence.python_plan_review.decide_review") as decide):
            self.assertIsNone(setup.prepare_owner_python_reference(self.connect, self.connect,
                self.scope, source_store=Mock(), cached=lambda _: True))
            prepare.assert_not_called()
            decide.assert_called_once_with(transport, pending.plan_id, pending.plan_sha256,
                                           decline_reason="policy_mismatch")

    def test_transient_source_failure_preserves_nondefault_scope_for_retry(self):
        from research.api.object_storage import ObjectStorageError

        scope = Scope.parse(uuid4(), uuid4())
        runtime = SimpleNamespace(image_ref="approved-image", digest="f"*64)
        transport = Mock()
        transport._transaction.return_value = nullcontext(self.cursor)
        pending = SimpleNamespace(recipe=None, source=SimpleNamespace(sha256="a"*64),
                                  plan_id=self.plan, plan_sha256="e"*64, dataset=self.selected,
                                  resources=self.resources, proposal=Mock())
        prepared = Mock()
        with (patch.object(setup, "pending_python_reference", return_value=pending) as discover,
              patch.object(setup, "ObjectResultTransport", return_value=transport),
              patch.object(setup.RuntimeCatalog, "approved", return_value={runtime.digest: runtime}),
              patch.object(setup.RuntimeCatalog, "_python_eligible", return_value=True),
              patch.object(setup, "read_python_baseline_source",
                           side_effect=[ObjectStorageError("timeout"), ({"manifest": "fixture"}, "b"*64)]) as read,
              patch.object(setup, "prepare_python_baseline", return_value=prepared) as prepare,
              patch("research.persistence.python_plan_review.decide_review") as decide):
            def attempt():
                return setup.prepare_owner_python_reference(
                    self.connect, self.connect, scope, source_store=Mock(), cached=lambda _: True,
                    approved_scopes={scope},
                )

            with self.assertRaises(ObjectStorageError):
                attempt()
            prepare.assert_not_called()
            decide.assert_not_called()
            self.assertEqual(attempt(), (transport, prepared))
            discover.assert_called_with(self.connect, scope, approved_scopes={scope})
            self.assertEqual([call.args[0] for call in read.call_args_list], [scope, scope])
            prepare.assert_called_once()
            decide.assert_not_called()
