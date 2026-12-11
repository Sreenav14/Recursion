"""Fail-closed metered route admission; no provider calls or rate installation."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, sentinel

from research.intelligence.gateway_errors import PricingError
from research.intelligence.provider_approval import require_metered_objective_rate


class PaidRouteGuardTest(TestCase):
    def test_exact_rate_row_must_exist_with_a_bounded_integer_input_allowance(self):
        route = SimpleNamespace(provider=sentinel.account, model=sentinel.model, feature=sentinel.feature,
                                expires_at=sentinel.expiry, data_policy_ref=sentinel.policy,
                                capability_evidence_ref=sentinel.capability, route_id=sentinel.route)
        rate = SimpleNamespace(input_micros_per_1k_tokens=sentinel.input_rate,
                               output_micros_per_1k_tokens=sentinel.output_rate, evidence_ref=sentinel.evidence)

        for row in (None, (sentinel.approval, None), (sentinel.approval, True), (sentinel.approval, "8"),
                    (sentinel.approval, 0), (sentinel.approval, 200001), (sentinel.approval, 9.0)):
            with self.subTest(row=row):
                cursor = Mock()
                cursor.fetchone.return_value = row
                with self.assertRaises(PricingError):
                    require_metered_objective_rate(cursor, route, rate, sentinel.version)
                sql, pins = cursor.execute.call_args.args
                self.assertIn("max_input_tokens", sql)
                self.assertIn("provider_route_suspensions", sql)
                self.assertEqual(pins, (sentinel.account, sentinel.model, sentinel.feature, sentinel.version,
                                        sentinel.input_rate, sentinel.output_rate, sentinel.expiry, sentinel.evidence,
                                        sentinel.policy, sentinel.capability, sentinel.route))
                self.assertEqual(cursor.execute.call_count, 2)

        cursor = Mock()
        cursor.fetchone.return_value = (sentinel.approval, 8000)
        self.assertEqual(require_metered_objective_rate(cursor, route, rate, sentinel.version),
                         (sentinel.approval, 8000))

