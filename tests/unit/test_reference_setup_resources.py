from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.kernel import Scope
from research.persistence.research_intake import _suggest_reference_setup_resources


class ReferenceSetupResourcesTests(TestCase):
    def test_pins_exact_scoped_feature_bytes_and_separate_prediction_bound(self):
        scope = Scope.parse(uuid4(), uuid4())
        dataset, version = uuid4(), uuid4()
        selected = {"dataset_id": str(dataset), "version_id": str(version), "manifest_sha256": "a"*64}
        digest = "b"*64
        receipt = {"bucket": "ar-sources",
                   "key": f"research-features/{scope.workspace_id}/{scope.project_id}/{dataset}/{version}/{digest}",
                   "version_id": "pinned-version", "sha256": digest, "schema_sha256": "c"*64,
                   "media_type": "application/json", "size_bytes": 75_869}
        cursor = Mock()
        with patch("research.persistence.python_evaluation_packages._pinned_development_split",
                   return_value=(uuid4(), "d"*64)):
            cursor.fetchone.side_effect = [(215,), (True,), (receipt,)]
            budget = _suggest_reference_setup_resources(cursor, scope, selected)
            self.assertEqual(cursor.execute.call_args.args[1],
                             (scope.workspace_id, scope.project_id, dataset, version, "a"*64))
            self.assertEqual((budget.max_dataset_bytes, budget.max_evaluation_samples), (75_869, 215))
            self.assertEqual((budget.max_prediction_bytes, budget.max_evaluation_bytes), (6882, 65536))
            self.assertEqual(budget.max_file_bytes, 75_869)
            for invalid in (None, receipt | {"size_bytes": 262145}, receipt | {"key": "other-scope"}):
                cursor.fetchone.side_effect = [(215,), (True,), (invalid,)]
                self.assertIsNone(_suggest_reference_setup_resources(cursor, scope, selected))

    def test_missing_scalar_proposal_refresh_requires_pending_and_no_start_consent(self):
        from types import SimpleNamespace
        from research.persistence.research_intake import PostgresResearchIntake

        scope = Scope.parse(uuid4(), uuid4())
        approved = SimpleNamespace(wall_seconds=40)
        dataset = Mock()
        plan = SimpleNamespace(inferred_python_draft=True, python_scalar_reference=None,
            python_execution_resources=None, development_dataset=dataset, budget_authorization=None,
            prior_evidence=None, linked_campaign_id=None, objective_review_pending=False,
            python_reference_baseline=None, python_generated_reference=None,
            objective_understanding=SimpleNamespace(clarification_answers=[]), work_limits=SimpleNamespace(max_elapsed_seconds=60),
            objective="Compare against a simple training-only baseline using MAE.", constraints=[],
            id=uuid4(), plan_sha256="a"*64)
        with (patch.object(PostgresResearchIntake, "_unstarted_plan", return_value=True) as unstarted,
              patch("research.persistence.python_plan_review.read_authorization", return_value=None) as grant,
              patch("research.persistence.python_plan_review.read_review", return_value=SimpleNamespace(status="pending")) as review,
              patch("research.persistence.python_evaluation_packages.infer_plan_development_metric",
                    return_value=(SimpleNamespace(metric="mae", k=None), False)),
              patch("research.persistence.research_intake._trusted_scalar_reference", return_value=object()) as recipe,
              patch("research.persistence.research_intake._suggest_reference_setup_resources", return_value=approved)):
            propose = PostgresResearchIntake._refresh_resource_proposal
            self.assertIs(propose(Mock(), scope, plan), approved)
            recipe.return_value = None
            self.assertIsNone(propose(Mock(), scope, plan))
            recipe.return_value = object()
            review.return_value.status = "approved"
            self.assertIsNone(propose(Mock(), scope, plan))
            review.return_value.status = "pending"
            grant.return_value = (None, None, None, "authorized")
            self.assertIsNone(propose(Mock(), scope, plan))
            grant.return_value = None
            unstarted.return_value = False
            self.assertIsNone(propose(Mock(), scope, plan))
