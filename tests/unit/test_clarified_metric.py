from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.kernel import Scope
from research.kernel.research_contracts import ClarificationAnswer
from research.persistence.python_evaluation_packages import (
    PythonEvaluationPackages, infer_development_metric, infer_plan_development_metric,
)


def answer(value):
    return {"question": "Would you like Recall@20?", "answer": value}


class ClarifiedMetricTests(TestCase):
    def test_only_user_answer_contributes_to_design(self):
        objective = "Compare rankers"
        self.assertIsNone(infer_development_metric(objective, clarification_answers=[answer("Yes")]))
        for item in (answer("NDCG@10"), ClarificationAnswer(**answer("NDCG@10"))):
            metric, inferred = infer_plan_development_metric(
                None, None, objective, None, clarification_answers=[item])
            self.assertEqual((metric.metric, metric.k, inferred), ("ndcg_at_k", 10, False))
        result = infer_development_metric("Optimize NDCG", clarification_answers=[answer("K=12")])
        self.assertEqual((result.metric, result.k), ("ndcg_at_k", 12))

    def test_conflicts_do_not_trigger_default_or_attestation(self):
        with patch("research.persistence.research_intake._trusted_scalar_reference") as attest:
            for objective, clarification in (
                ("Forecast sales using MAE", "Use RMSE"),
                ("Measure Recall@5", "NDCG@5"),
                ("Measure NDCG@5", "NDCG@10"),
                ("Measure NDCG@5", "K=1000"),
                ("Forecast sales", "Do not use MAE"),
                ("Compare ranking", "Recall@101"),
                ("Compare ranking", "Recall"),
            ):
                with self.subTest(objective=objective, clarification=clarification):
                    result = infer_plan_development_metric(None, None, objective, {"version_id": "exact"},
                                                           clarification_answers=[answer(clarification)])
                    self.assertEqual(result, (None, False))
            attest.assert_not_called()

    def test_saved_clarification_informs_discovery_without_granting_execution(self):
        cursor = Mock()
        service = PythonEvaluationPackages(lambda *args: nullcontext((cursor, uuid4())))
        cursor.fetchone.side_effect = [
            (True,), None, ("Predict a numeric value", None, [answer("RMSE")]),
            (False,),  # Baseline catalog is unavailable.
            (False,),  # Runtime catalog is unavailable.
        ]
        result = service.discover(Scope.parse(uuid4(), uuid4()), object(), uuid4())
        self.assertIn("objective_understanding,clarification_answers", cursor.execute.call_args_list[2].args[0])
        self.assertEqual(result.suggested_metric, "rmse")
        self.assertEqual(result.automatic_setup_blocker, "select_development_dataset")
        self.assertTrue(result.requirements.requires_exact_approved_baseline)
        self.assertTrue(result.requirements.requires_exact_approved_runtime)
        self.assertEqual(result.runtime_catalog, "missing")

    def test_scalar_reference_uses_same_answer_and_rejects_ranking(self):
        from research.development import python_baseline_setup as setup

        scope = Scope.parse(setup.REGULAR_WORKSPACE, uuid4())
        cursor, connection = Mock(), Mock()
        connection.cursor.return_value = nullcontext(cursor)
        connection.transaction.side_effect = lambda: nullcontext()
        recipe = {
            "format": "supervised-scalar-development-v1", "method": "constant-training-mean-v1",
            "metric": "rmse", "training_count": 2, "development_count": 1,
            "feature_sha256": "b"*64, "training_sha256": "c"*64,
            "workspace_version_sha256": "d"*64, "manifest_sha256": "e"*64,
        }
        with patch.object(setup, "ResearchResourceBudget") as resources:
            resources.return_value.max_artifacts = 0
            for clarification in ("RMSE", "NDCG@10", "MAE"):
                cursor.fetchone.side_effect = [(True,), (
                    uuid4(), "a"*64, "Predict a numeric value", {"version_id": str(uuid4())},
                    {}, recipe, [answer(clarification)], None, None, None, None, None, None,
                )]
                result = setup.pending_python_reference(lambda: nullcontext(connection), scope)
                if clarification == "RMSE":
                    self.assertEqual(result.proposal.metric, "rmse")
                else:
                    self.assertIsNone(result)

    def test_unrelated_constraints_do_not_exclude_named_metric(self):
        objective = "Predict numeric values and compare independent MAE."
        confirmed = [answer("Preserve development cases and MAE; do not tune baseline or threshold."),
                     answer("Minimize development MAE; a tie does not qualify. Do not access holdout.")]
        self.assertEqual(infer_development_metric(objective, clarification_answers=confirmed).metric, "mae")
        for rejection in ("Do not use MAE.", "Avoid measuring mean absolute error.",
                          "MAE must not be used.", "No MAE.", "Use RMSE instead."):
            with self.subTest(rejection=rejection):
                self.assertIsNone(infer_development_metric(objective,
                                   clarification_answers=[*confirmed, answer(rejection)]))
