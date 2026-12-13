from unittest import TestCase

from research.persistence.python_evaluation_packages import (
    PythonEvaluationPackageDiscovery,
    PythonObjectiveEvaluationRequirements,
)


class PythonSetupChecksTests(TestCase):
    def checks(self, **kwargs):
        discovery = PythonEvaluationPackageDiscovery.model_validate({"status": "missing_assets"} | kwargs)
        rows = discovery.setup_checks()
        self.assertEqual([row["key"] for row in rows], ["dataset", "feature", "metric", "runtime", "baseline"])
        self.assertTrue(all(set(row) == {"key", "state", "detail"} and row["detail"] for row in rows))
        self.assertNotIn("setup_checks", discovery.model_dump())
        return {row["key"]: row for row in rows}

    def test_unchecked_resources_are_not_reported_as_ready_or_missing(self):
        self.assertEqual({row["state"] for row in self.checks(status="unavailable").values()}, {"waiting"})
        for state in ("not_selected", "not_ready"):
            checks = self.checks(development_dataset=state, requirements={"score_design": "needs_review"})
            self.assertEqual(checks["dataset"]["state"], "blocked")
            self.assertEqual(checks["feature"]["state"], "waiting")
            self.assertEqual(checks["metric"]["state"], "blocked")
        for receipt in ("unavailable", "missing"):
            checks = self.checks(development_dataset="ready", feature_receipt=receipt)
            self.assertEqual(checks["dataset"]["state"], "ready")
            self.assertEqual(checks["feature"]["state"], "blocked")

    def test_proposal_and_catalog_presence_never_imply_evaluator_approval(self):
        requirements = PythonObjectiveEvaluationRequirements(score_design="inferred", metric="ndcg_at_k", cutoff=10)
        incomplete = self.checks(requirements=requirements.model_copy(update={"cutoff": None}))
        self.assertEqual(incomplete["metric"]["state"], "blocked")
        for blocker, blocked in (
            ("approved_runtime_required", "runtime"), ("runtime_catalog_needs_review", "runtime"),
            ("approved_baseline_required", "baseline"), ("exact_profile_compatibility_unverified", None),
        ):
            checks = self.checks(requirements=requirements, development_dataset="ready", feature_receipt="ready",
                                 automatic_setup_blocker=blocker)
            self.assertIn("NDCG@10", checks["metric"]["detail"])
            self.assertEqual([k for k, row in checks.items() if row["state"] == "ready"],
                             ["dataset", "feature", "metric"])
            for key in ("runtime", "baseline"):
                self.assertEqual(checks[key]["state"], "blocked" if key == blocked else "waiting")

    def test_request_alone_does_not_establish_compatibility(self):
        checks = self.checks(status="package_requested", development_dataset="ready", feature_receipt="ready")
        for key in ("metric", "runtime", "baseline"):
            self.assertEqual(checks[key]["state"], "waiting")

    def test_catalog_presence_leaves_exact_compatibility_pending(self):
        checks = self.checks(runtime_catalog="available", baseline_catalog="available")
        for key in ("runtime", "baseline"):
            self.assertEqual(checks[key]["state"], "waiting")
            self.assertIn("approved", checks[key]["detail"])
