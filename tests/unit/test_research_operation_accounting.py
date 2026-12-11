import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from research.intelligence.gateway_errors import ProviderRateLimit, QuotaExhausted, UnknownQuotaLimit
from research.intelligence.postgres_quota import lock_request_token_windows
from research.intelligence.usage import UsageRecord
from research.kernel import Scope
from research.persistence.research_calls import DraftResearchStopped, PostgresResearchCalls, _rate_limit_due


class ResearchOperationAccountingTests(unittest.TestCase):
    def test_expired_linked_research_never_dispatches_or_reserves_a_provider_call(self):
        cursor, gateway, ledger, transport = MagicMock(), MagicMock(), MagicMock(), MagicMock()
        gateway.operation_digest.return_value = "a" * 64
        cursor.fetchone.side_effect = [None, None, None, ("draft", 0, "running", "active", 1, 2, True)]
        calls = PostgresResearchCalls(None, Scope(workspace_id=uuid4(), project_id=uuid4()), uuid4(),
                                      SimpleNamespace(gateway=gateway, ledger=ledger), control_version=1)

        @contextmanager
        def transaction():
            yield cursor

        def invoke(route, request, *, scope, operation_key, admit_operation):
            card = SimpleNamespace(route=lambda _: SimpleNamespace(charge_class="verified_zero"))
            admit_operation(SimpleNamespace(provider="test"), card, datetime(2026, 12, 4, tzinfo=timezone.utc), 100, 0)
            return transport(request)

        calls._jobs._transaction = transaction
        gateway.invoke.side_effect = invoke
        with self.assertRaisesRegex(DraftResearchStopped, "wall_time_limit"):
            calls.invoke("free", "plan", object(), object())
        transport.assert_not_called()
        self.assertTrue(all("SELECT" in call.args[0] for call in cursor.execute.call_args_list))

    def test_persisted_429_wait_then_retries_under_distinct_attempt_key(self):
        cursor, gateway, ledger = MagicMock(), MagicMock(), MagicMock()
        digest = "a" * 64
        due = datetime(2026, 12, 2, tzinfo=timezone.utc)
        gateway.operation_digest.return_value = digest
        gateway.invoke.side_effect = UnknownQuotaLimit("fixture")
        calls = PostgresResearchCalls(None, Scope(workspace_id=uuid4(), project_id=uuid4()), uuid4(),
                                      SimpleNamespace(gateway=gateway, ledger=ledger))

        @contextmanager
        def transaction():
            yield cursor

        calls._jobs._transaction = transaction
        receipt = (1, "released", digest, "provider_rate_limit", due)
        cursor.fetchone.side_effect = [None, (*receipt, True)]
        with self.assertRaisesRegex(DraftResearchStopped, "quota_exhausted") as waiting:
            calls.invoke("free", "plan", object(), object())
        self.assertEqual(waiting.exception.retry_at, due)
        gateway.invoke.assert_not_called()
        cursor.fetchone.side_effect = [None, (*receipt, False), None]
        with self.assertRaisesRegex(DraftResearchStopped, "quota_unconfigured"):
            calls.invoke("free", "plan", object(), object())
        self.assertEqual(gateway.invoke.call_args.kwargs["operation_key"], "plan#attempt-2")
        gateway.invoke.reset_mock()
        cursor.fetchone.side_effect = [None, (3, *receipt[1:], False)]
        with self.assertRaisesRegex(DraftResearchStopped, "provider_retry_exhausted"):
            calls.invoke("free", "plan", object(), object())
        gateway.invoke.assert_not_called()

    def test_retry_after_is_preserved_and_fallback_delay_is_bounded(self):
        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        provider = ProviderRateLimit(retry_after_seconds=77)
        self.assertEqual(_rate_limit_due(provider, 1, now, "plan"), now + timedelta(seconds=77))
        fallback = _rate_limit_due(ProviderRateLimit(), 2, now, "plan")
        self.assertGreaterEqual(fallback, now + timedelta(seconds=30))
        self.assertLess(fallback, now + timedelta(seconds=35))

    def test_429_settlement_consumes_request_and_releases_reserved_tokens(self):
        cursor = MagicMock(rowcount=1)
        request_window, token_window = uuid4(), uuid4()
        cursor.fetchall.return_value = [("requests", request_window, 1), ("tokens", token_window, 300)]
        due = datetime(2026, 12, 2, tzinfo=timezone.utc)
        calls = PostgresResearchCalls(None, Scope(workspace_id=uuid4(), project_id=uuid4()), uuid4(), None)
        calls._settle_provider(cursor, (uuid4(), "account", "route"), "plan", (), {}, "estimated", 0,
                               True, False, None, rate_limit=True, retry_at=due)
        queries = cursor.execute.call_args_list
        self.assertEqual(queries[1].args[1], (1, 1, request_window, 1))
        self.assertEqual(queries[3].args[1], (300, 0, token_window, 300))
        status, _, _, result_key, failure, retry_at, *_ = queries[5].args[1]
        self.assertEqual((status, result_key, retry_at), ("released", None, due))
        self.assertIn("provider_rate_limit", failure)

    def test_second_dimension_denial_happens_before_updating_either_window(self):
        cursor = MagicMock()
        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        end = now + timedelta(hours=1)
        cursor.fetchall.side_effect = [[], [(uuid4(), 5, 0, 0, end, None, now)],
                                       [(uuid4(), 50, 0, 0, end, None, now)]]
        with self.assertRaises(QuotaExhausted) as rejected:
            lock_request_token_windows(cursor, "shared", 100)
        self.assertEqual((rejected.exception.dimension, rejected.exception.next_eligible_at), ("tokens", end))
        self.assertEqual([call.args[1] for call in cursor.execute.call_args_list[1:]],
                         [("shared", "requests"), ("shared", "tokens")])
        self.assertTrue(all("SELECT" in call.args[0] for call in cursor.execute.call_args_list))

    def test_concurrent_limit_keeps_expired_uncertain_windows_reserved(self):
        cursor = MagicMock()
        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        end = now + timedelta(hours=1)
        request, token, slot = (uuid4() for _ in range(3))
        cursor.fetchall.side_effect = [[("concurrency",), ("requests_minute",)],
                                       [(request, 5, 0, 0, end, None, now)],
                                       [(token, 500, 0, 0, end, None, now)],
                                       [(slot, 2, 0, 0, end, None, now)]]
        cursor.fetchone.return_value = (True,)
        with self.assertRaises(QuotaExhausted) as rejected:
            lock_request_token_windows(cursor, "shared", 100)
        self.assertEqual(rejected.exception.dimension, "concurrency")
        self.assertIsNone(rejected.exception.next_eligible_at)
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
