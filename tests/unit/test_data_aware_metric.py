import unittest
from unittest.mock import patch

from research.persistence.python_evaluation_packages import (
    infer_development_metric,
    infer_plan_development_metric,
)


class DataAwareMetricTests(unittest.TestCase):
    def test_plain_prediction_needs_verified_scalar_and_no_competing_loss(self):
        objective = "Develop a CPU model for predicting material strength."
        self.assertIsNone(infer_development_metric(objective))
        self.assertEqual(infer_development_metric(objective, verified_scalar=True).metric, "mae")
        self.assertIsNone(infer_development_metric(objective + " Optimize MAPE.", verified_scalar=True))

    objective = "Forecast demand from historical observations. Compare MAE and RMSE."

    def test_scalar_data_resolves_two_compatible_losses(self):
        self.assertIsNone(infer_development_metric(self.objective))
        self.assertEqual(infer_development_metric(self.objective, verified_scalar=True).metric, "mae")
        self.assertEqual(
            infer_development_metric("Forecast demand using RMSE.", verified_scalar=True).metric, "rmse")

    def test_keeps_ambiguous_or_incompatible_intents_unresolved(self):
        for objective in (
            "Forecast demand. Compare MAE and RMSE; prioritize outliers.",
            "Forecast demand. Compare MAE and RMSE; primary metric to be decided.",
            "Forecast demand and compare MAE, RMSE, and NDCG@10.",
            "Classify documents and compare MAE and RMSE.",
            "Compare MAE and RMSE.",
        ):
            with self.subTest(objective=objective):
                self.assertIsNone(infer_development_metric(objective, verified_scalar=True))

    @patch("research.persistence.research_intake._trusted_scalar_reference")
    def test_requires_attestation_for_exact_selected_version(self, attest):
        cursor, scope = object(), object()
        selected = {"version_id": "exact"}
        attest.return_value = None
        self.assertEqual(infer_plan_development_metric(cursor, scope, self.objective, selected), (None, False))
        attest.assert_called_once_with(cursor, scope, selected, "mae")
        attest.return_value = object()
        metric, inferred = infer_plan_development_metric(cursor, scope, self.objective, selected)
        self.assertTrue(inferred)
        self.assertEqual(metric.metric, "mae")
        attest.reset_mock()
        self.assertEqual(infer_plan_development_metric(cursor, scope, self.objective, None), (None, False))
        attest.assert_not_called()
