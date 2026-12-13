"""No service or model calls: exact scoped development approval behavior."""
from contextlib import nullcontext
from importlib import import_module
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.api.object_storage import ObjectStorageError
from research.kernel import Problem, Scope, fingerprint
from research.persistence.python_evaluation_packages import (
    PythonEvaluationPackages, _automatic_setup_blocker, _case_descriptor, _read_pending, _runtime_catalog_status,
    infer_development_metric, public_approved_selector,
    objective_evaluation_requirements, reviewable_package_storage_ready, work_python_evaluation_package,
)


class PythonEvaluationPackageTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan = uuid4()
        self.split = uuid4()

    def test_infer_only_a_supported_unambiguous_bounded_metric(self):
        samples = {
            "Forecast a continuous numeric time series": ("mae", None),
            "Use root mean square error": ("rmse", None),
            "Measure retrieval using graded relevance at top 5": ("ndcg_at_k", 5),
            "Rank the first top 10 recommendations": ("recall_at_k", 10),
            "Report NDCG@7": ("ndcg_at_k", 7),
        }
        for objective, wanted in samples.items():
            with self.subTest(objective=objective):
                result = infer_development_metric(objective)
                self.assertEqual((result.metric, result.k), wanted)
        for objective in ("Improve the system", "NDCG without cutoff", "MAE or RMSE",
                          "Estimate a numeric quantile", "Ranking top 5 or top 10", "Recall@101"):
            self.assertIsNone(infer_development_metric(objective))

    def test_case_descriptor_never_accepts_holdout_or_cross_scope(self):
        sha = "a"*64
        env = SimpleNamespace(resources=SimpleNamespace(max_evaluation_bytes=100, max_evaluation_samples=2))
        case = dict(bucket="ar-benchmarks", key=f"research-development-cases/{self.scope.workspace_id}/{self.scope.project_id}/{self.split}/{sha}",
                    version_id="immutable-v1", sha256=sha, size_bytes=90)
        self.assertEqual(_case_descriptor(self.scope, case, env, self.split, 1).key, case["key"])
        for bad in (dict(case,key=case["key"].replace("development", "confirmation")),
                    dict(case,key=case["key"].replace(str(self.scope.project_id),str(uuid4()))),
                    dict(case,version_id="null"), dict(case,size_bytes=101)):
            with self.assertRaises(PermissionError):
                _case_descriptor(self.scope, bad, env, self.split, 1)

    def test_absent_worker_cases_never_approve_and_no_packages_never_grant(self):
        transport = Mock()
        transport._transaction.side_effect = AssertionError("Case store unavailable")
        self.assertFalse(work_python_evaluation_package(transport, case_store=None))
        with patch("research.persistence.python_evaluation_packages._read_pending", return_value=()):
            self.assertFalse(reviewable_package_storage_ready(transport))

    def test_unscorable_immutable_cases_get_a_decline_but_storage_failure_is_retryable(self):
        plan_sha = "a" * 64
        draft = {"manifest": "sealed"}
        env = SimpleNamespace(image_ref="approved-image", resources=SimpleNamespace(max_evaluation_bytes=100))
        request = SimpleNamespace(profile=SimpleNamespace(profile="reference", revision=1,
                                                           development_split_id=self.split))
        pending = ((self.plan, plan_sha, fingerprint(draft), "reference", 1, "b" * 64, draft, {}, 1),)
        transport = Mock(scope=self.scope, expected_image_ref=env.image_ref)
        for error in (None, ObjectStorageError("object temporarily unavailable")):
            with self.subTest(error=error):
                def read(_case, destination, *, max_bytes):
                    self.assertEqual(max_bytes, 100)
                    if error:
                        raise error
                    destination.write(b"[]")  # The exact object cannot satisfy its pinned row count.

                case_store = SimpleNamespace(copy_verified=read)
                with (patch("research.persistence.python_evaluation_packages._read_pending", return_value=pending),
                      patch("research.persistence.python_evaluation_packages._restore_request", return_value=request),
                      patch("research.persistence.python_evaluation_packages._packet", return_value=(env, draft)),
                      patch("research.persistence.python_evaluation_packages._case_descriptor", return_value=object()),
                      patch("research.persistence.python_plan_review.decide_review", return_value=True) as decide):
                    self.assertEqual(work_python_evaluation_package(transport, case_store=case_store), error is None)
                if error is None:
                    decide.assert_called_once_with(transport, self.plan, plan_sha, decline_reason="policy_mismatch")
                else:
                    decide.assert_not_called()
        transport._transaction.assert_not_called()

    def test_controller_receives_whitelisted_selector_without_artifacts_or_case_refs(self):
        cursor = Mock()
        selector = {"dataset":"data","reference_baseline":"reference","resource_profile":"cpu",
                    "metric":"mae","k":None,"minimum_improvement":0.0}
        cursor.fetchone.side_effect = [(True,), (selector,)]
        self.assertEqual(public_approved_selector(cursor, self.scope, self.plan), selector)
        self.assertNotIn("vault", " ".join(c.args[0] for c in cursor.execute.call_args_list))

    def test_no_approval_from_empty_catalog_discovery(self):
        cursor = Mock()
        service = PythonEvaluationPackages(lambda *a, **k: nullcontext((cursor, uuid4())))
        # migration, no draft, saved objective, existing registry helper present, no active profile.
        cursor.fetchone.side_effect = [(True,), None, ("Predict a continuous numeric value", None), (True,), (False,)]
        with patch("research.persistence.python_evaluation_packages.RuntimeCatalog.python_images",
                   return_value=()) as images:
            result = service.discover(self.scope, object(), self.plan)
        images.assert_called_once_with(cursor, self.scope)
        self.assertEqual(result.status, "missing_assets")
        self.assertEqual(result.suggested_metric, "mae")
        self.assertIsNone(result.package)
        self.assertEqual(result.development_dataset, "not_selected")
        self.assertEqual(result.automatic_setup_blocker, "select_development_dataset")
        self.assertEqual(result.requirements.direction, "minimize")
        self.assertTrue(result.requirements.requires_exact_approved_baseline)
        self.assertTrue(result.requirements.requires_exact_approved_runtime)
        self.assertEqual(
            {check["key"]: check["state"] for check in result.setup_checks()},
            {"dataset": "blocked", "feature": "waiting", "metric": "ready",
             "runtime": "blocked", "baseline": "blocked"},
        )

    def test_objective_requirements_do_not_invent_a_score_or_a_baseline(self):
        needs_review = objective_evaluation_requirements("Choose between MAE and RMSE")
        self.assertEqual((needs_review.score_design, needs_review.metric, needs_review.direction),
                         ("needs_review", None, None))
        ranking = objective_evaluation_requirements("Compare retrieval based on NDCG@7.")
        self.assertEqual((ranking.score_design, ranking.metric, ranking.cutoff, ranking.direction),
                         ("inferred", "ndcg_at_k", 7, "maximize"))
        self.assertNotIn("sha256", ranking.model_dump_json())

    def test_discovery_checks_exact_frozen_numeric_pin_without_exposing_split_or_cases(self):
        selection = {"dataset_id": str(uuid4()), "version_id": str(uuid4()), "manifest_sha256": "a" * 64}
        for rows, state in (([], "not_ready"), ([(self.split, "b" * 64)], "ready"),
                            ([(self.split, "b" * 64), (uuid4(), "c" * 64)], "not_ready")):
            with self.subTest(state=state, rows=len(rows)):
                cursor = Mock()
                service = PythonEvaluationPackages(lambda *a, **k: nullcontext((cursor, uuid4())))
                receipt = [(True,), (False,)] if state == "ready" else []
                cursor.fetchone.side_effect = [(True,), None, ("Use explicit RMSE", selection), *receipt, (True,), (False,)]
                cursor.fetchall.return_value = rows
                with patch("research.persistence.python_evaluation_packages.RuntimeCatalog.python_images",
                           return_value=("approved",)):
                    result = service.discover(self.scope, object(), self.plan)
                self.assertEqual(result.development_dataset, state)
                self.assertEqual(result.suggested_metric, "rmse")
                self.assertEqual(result.status, "missing_assets")
                self.assertEqual(result.feature_receipt, "missing" if state == "ready" else "not_applicable")
                self.assertEqual(result.automatic_setup_blocker,
                                 "feature_receipt_missing" if state == "ready" else "development_dataset_not_ready")
                query, arguments = cursor.execute.call_args_list[3].args
                self.assertIn("v.input_kind='numeric_development'", query)
                self.assertIn("AND s.split='development'", query)
                self.assertEqual(arguments[:2], (self.scope.workspace_id, self.scope.project_id))
                self.assertEqual(tuple(map(str, arguments[2:])), tuple(selection.values()))
                self.assertNotIn("vault.", query)
                self.assertNotIn(str(self.split), result.model_dump_json())

    def test_preflight_distinguishes_catalog_absence_from_unverified_compatibility(self):
        cursor = Mock()
        objective = objective_evaluation_requirements("Measure NDCG@10")
        unclear = objective_evaluation_requirements("Choose MAE or RMSE")
        with patch("research.persistence.python_evaluation_packages.RuntimeCatalog.python_images") as images:
            self.assertEqual(_automatic_setup_blocker("ready", "unavailable", objective, "missing", "missing"),
                             "feature_receipt_unavailable")
            self.assertEqual(_automatic_setup_blocker("ready", "ready", unclear, "missing", "missing"),
                             "confirm_independent_scoring_rule")
            images.return_value = ()
            runtime = _runtime_catalog_status(cursor, self.scope)
            self.assertEqual(_automatic_setup_blocker("ready", "ready", objective, runtime, "missing"),
                             "approved_runtime_required")
            images.return_value = ("approved", "another-approved")
            runtime = _runtime_catalog_status(cursor, self.scope)
            self.assertEqual(_automatic_setup_blocker("ready", "ready", objective, runtime, "missing"),
                             "approved_baseline_required")
            for baseline in ("available", "unavailable"):
                self.assertEqual(_automatic_setup_blocker("ready", "ready", objective, runtime, baseline),
                                 "exact_profile_compatibility_unverified")
            images.side_effect = PermissionError
            runtime = _runtime_catalog_status(cursor, self.scope)
            self.assertEqual(_automatic_setup_blocker("ready", "ready", objective, runtime, "available"),
                             "runtime_catalog_needs_review")
            images.assert_called_with(cursor, self.scope)
        cursor.execute.assert_not_called()

    def test_package_does_not_register_if_the_pinned_development_split_differs(self):
        cursor = Mock()
        actor, dataset, version = uuid4(), uuid4(), uuid4()
        service = PythonEvaluationPackages(lambda *a, **k: nullcontext((cursor, actor)))
        selection = {"dataset_id": str(dataset), "version_id": str(version), "manifest_sha256": "a" * 64}
        cursor.fetchone.side_effect = [(True,), ("b" * 64, 1, "Use explicit RMSE", selection)]
        cursor.fetchall.return_value = [(self.split, "c" * 64)]
        request = SimpleNamespace(plan_sha256="b" * 64, revision=1, profile=SimpleNamespace(
            dataset_id=dataset, dataset_version_id=version, dataset_manifest_sha256="a" * 64,
            development_split_id=self.split, development_split_sha256="d" * 64,
        ))
        with patch("research.persistence.research_intake.require_current_plan"), \
             patch("research.persistence.python_evaluation_packages.ExecutionProfiles.register") as register, \
             self.assertRaises(Problem) as rejected:
            service.propose(self.scope, actor, self.plan, request)
        self.assertEqual(rejected.exception.code, "PYTHON_PACKAGE_DEVELOPMENT_SPLIT_UNAVAILABLE")
        register.assert_not_called()

    def test_owner_designated_approval_is_reused_and_never_auto_registered(self):
        cursor, actor = Mock(), uuid4()
        service = PythonEvaluationPackages(lambda *a, **k: nullcontext((cursor, actor)))
        plan_sha, contract_sha = "a" * 64, "b" * 64
        profile = Mock(profile="reference", revision=2)
        profile.model_dump.return_value = {"profile": "reference", "revision": 2, "pin": "frozen"}
        request = SimpleNamespace(plan_sha256=plan_sha, revision=1, profile=profile,
                                  approved_baseline_contract_sha256=contract_sha,
                                  proposal=SimpleNamespace(runtime_request=None))
        canonical = {"approved_baseline_contract_sha256": contract_sha}
        view = SimpleNamespace(package_sha256=fingerprint(canonical))
        for existing in (None, profile.model_dump() | {"contract_sha256": contract_sha}):
            cursor.fetchone.side_effect = [(True,), (plan_sha, 1, "Use explicit RMSE", None)]
            with (patch("research.persistence.research_intake.require_current_plan"),
                  patch("research.persistence.python_evaluation_packages._packet", return_value=(object(), canonical)),
                  patch("research.persistence.python_evaluation_packages.RuntimeCatalog.match_environment", return_value=True),
                  patch("research.persistence.python_evaluation_packages.ExecutionProfiles.resolve", return_value=existing),
                  patch("research.persistence.python_evaluation_packages.ExecutionProfiles.register") as register,
                  patch.object(service, "_read", side_effect=[None, view])):
                if existing is None:
                    with self.assertRaises(Problem) as rejected:
                        service.propose(self.scope, actor, self.plan, request)
                    self.assertEqual(rejected.exception.code, "PYTHON_PACKAGE_APPROVED_BASELINE_UNAVAILABLE")
                else:
                    self.assertIs(service.propose(self.scope, actor, self.plan, request), view)
                register.assert_not_called()

    def test_evaluator_never_reapproves_a_revoked_designated_baseline(self):
        plan_sha, contract_sha = "a" * 64, "b" * 64
        profile = Mock(profile="reference", revision=1, development_split_id=self.split)
        pin = {"profile": "reference", "revision": 1, "contract_sha256": contract_sha}
        profile.model_dump.return_value = {"profile": "reference", "revision": 1}
        request = SimpleNamespace(profile=profile, approved_baseline_contract_sha256=contract_sha,
                                  proposal=SimpleNamespace(metric="mae", k=None, runtime_request=None))
        draft = {"sealed": "exact draft"}
        env = SimpleNamespace(image_ref="approved-image", resources=SimpleNamespace(max_evaluation_bytes=100))
        row = (self.plan, plan_sha, fingerprint(draft), "reference", 1, contract_sha, draft, {}, 1)
        transport = Mock(scope=self.scope, expected_image_ref=env.image_ref)
        cursor = Mock()
        cursor.fetchone.return_value = (True,)
        transport._transaction.return_value = nullcontext(cursor)
        case_store = SimpleNamespace(copy_verified=lambda case, spool, **kw:
                                     spool.write(b'[{"sample_id":"one","target":1}]'))
        for approved in (None, pin):
            cursor.reset_mock()
            cursor.fetchone.return_value = (True,)
            with (patch("research.persistence.python_evaluation_packages._read_pending", return_value=(row,)),
                  patch("research.persistence.python_evaluation_packages._restore_request", return_value=request),
                  patch("research.persistence.python_evaluation_packages._packet", return_value=(env, draft)),
                  patch("research.persistence.python_evaluation_packages._case_descriptor", return_value=object()),
                  patch("research.persistence.python_evaluation_packages._check_numeric_development_feature"),
                  patch("research.evaluation.object_research_metrics.object_development_cohort_sha256",
                        return_value="c" * 64) as score,
                  patch("research.persistence.python_evaluation_packages.RuntimeCatalog.match_environment", return_value=True),
                  patch("research.persistence.python_evaluation_packages.ExecutionProfiles.read_registered", return_value=pin),
                  patch("research.persistence.python_evaluation_packages.ExecutionProfiles.resolve", return_value=approved),
                  patch("research.persistence.python_evaluation_packages.ExecutionProfiles.approve") as approve):
                self.assertEqual(work_python_evaluation_package(transport, case_store=case_store), approved is not None)
                score.assert_called_once()
                approve.assert_not_called()
            if approved is None:
                cursor.execute.assert_not_called()
            else:
                self.assertIn("ar.finish_python_evaluation_package", cursor.execute.call_args.args[0])

    def test_development_metadata_uses_evaluator_scope_not_migration_role(self):
        cursor = Mock()
        transport = Mock(scope=self.scope)
        transport._transaction.return_value = nullcontext(cursor)
        cursor.fetchone.return_value = (True,)
        cursor.fetchall.side_effect = [[(self.plan, self.split)], [({"bucket":"ar-benchmarks"}, 2)]]
        self.assertEqual(_read_pending(transport, 4), ((self.plan, {"bucket":"ar-benchmarks"}, 2),))
        transport._transaction.assert_called_once_with(evaluating=True)
        statement, parameters = cursor.execute.call_args.args
        self.assertIn("JOIN vault.split_objects", statement)
        self.assertIn("s.split='development' AND o.kind='qrels'", statement)
        self.assertEqual(parameters, (self.scope.workspace_id, self.scope.project_id, self.split))

    def test_sql_only_evaluator_reads_or_writes_independent_review(self):
        module = import_module("migrations.versions.0101_python_evaluation_package")
        with patch.object(module.op, "execute") as command:
            module.upgrade()
        sql = command.call_args.args[0]
        self.assertNotIn("vault.split_objects",sql)
        self.assertIn("pg_has_role(session_user,'ar_evaluator','MEMBER')",sql)
        self.assertIn("ar.approved_python_evaluation_package(uuid,uuid,uuid,text) TO ar_evaluator",sql)
        selector = sql.split("CREATE FUNCTION ar.approved_python_package_selector",1)[1]
        self.assertNotIn("case_object",selector)
        self.assertNotIn("feature_object",selector)
        self.assertIn("immutable_evaluator_package_review",sql)
