import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import uuid4

from research.intelligence.gateway_errors import QuotaExhausted
from research.intelligence.postgres_quota import lock_request_token_windows
from research.intelligence.usage import UsageRecord
from research.kernel import Scope
from research.persistence.research_calls import PostgresResearchCalls


class ResearchOperationAccountingTests(unittest.TestCase):
    def test_second_dimension_denial_happens_before_updating_either_window(self):
        cursor = MagicMock()
        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        end = now + timedelta(hours=1)
        cursor.fetchall.side_effect = [[(uuid4(), 5, 0, 0, end, None, now)],
                                       [(uuid4(), 50, 0, 0, end, None, now)]]
        with self.assertRaises(QuotaExhausted) as rejected:
            lock_request_token_windows(cursor, "shared", 100)
        self.assertEqual((rejected.exception.dimension, rejected.exception.next_eligible_at), ("tokens", end))
        self.assertEqual([call.args[1] for call in cursor.execute.call_args_list],
                         [("shared", "requests"), ("shared", "tokens")])
        self.assertTrue(all("SELECT" in call.args[0] for call in cursor.execute.call_args_list))

    def test_settlement_records_actual_overage_and_persistent_suspension_for_exact_receipt(self):
        cursor = MagicMock()
        cursor.rowcount = 1
        request_window, token_window = uuid4(), uuid4()
        cursor.fetchall.return_value = [("requests", request_window, 1), ("tokens", token_window, 3)]
        calls = PostgresResearchCalls(None, Scope(workspace_id=uuid4(), project_id=uuid4()), uuid4(), None)
        usage = [UsageRecord("plan", "approved", 3, 4, "provider", provider_charge_micros=8)]
        calls._settle_provider(cursor, (uuid4(), "account", "route"), "operation", usage, {},
                               "confirmed_billed", 8, False, False, None)
        queries = cursor.execute.call_args_list
        self.assertEqual(queries[1].args[1], (1, 1, request_window, 1))
        self.assertEqual(queries[3].args[1], (3, 7, token_window, 3))
        self.assertEqual(queries[-1].args[1], ("account", "route"))
        self.assertIn("ar.provider_route_suspensions", queries[-1].args[0])
