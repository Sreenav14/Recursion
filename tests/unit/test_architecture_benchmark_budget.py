"""Offline enforcement checks. No provider, guest, tool, or store is connected."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from unittest import TestCase
from uuid import uuid4

from research.evaluation.architecture_benchmark_budget import (
    Arm, EstimatedLunaPilotPricing, OfflinePilotBudgetLedger, PilotBudgetDenied, PilotLimits, PilotProtocol, PilotTask, ProviderCeiling,
)
from research.experiments.research_environment import MIB, ResearchResourceBudget


class PilotBudgetTest(TestCase):
    def setUp(self):
        self.workspace, self.project = uuid4(), uuid4()
        self.clock = [0]
        self.guest = ResearchResourceBudget(
            vcpus=2, memory_bytes=512*MIB, overlay_bytes=384*MIB, wall_seconds=60, command_seconds=30,
            cpu_seconds=27, address_space_bytes=256*MIB, open_files=64, processes=32, max_file_bytes=4*MIB,
            max_dataset_bytes=4*MIB, max_prediction_bytes=64*1024, max_artifact_bytes=2*MIB, max_artifacts=1,
            artifact_retention_seconds=3600, max_log_bytes=32*1024, max_evaluation_samples=100,
            max_candidates_per_sample=256, max_evaluation_bytes=2*MIB,
        )
        tasks = tuple(PilotTask(f"task-{i}", sha256(f"fixture-{i}".encode()).hexdigest(), i < 9,
                                self.guest if i < 9 else None) for i in range(12))
        self.pin = ProviderCeiling("a"*64, "b"*64, 1000, 400, 1250, 77)
        self.protocol = PilotProtocol(self.workspace, self.project, tasks, self.pin, "c"*64, "d"*64,
                                      frozenset({"search_knowledge", "get_baseline"}))
        self.ledger = self.new()

    def new(self, **protocol_changes):
        return OfflinePilotBudgetLedger(replace(self.protocol, **protocol_changes), clock=lambda: self.clock[0])

    def call(self, key="op", arm=Arm.DYNAMIC, task="task-0", **kwargs):
        return self.ledger.reserve_provider(task, arm, **({
            "operation": key, "identity": "specialist", "route_sha256": self.pin.route_sha256,
            "pricing_sha256": self.pin.pricing_sha256, "context": b"{}",
            "output_tokens": 200,
        } | kwargs))

    def tool(self, op, *, arm=Arm.DYNAMIC, task="task-0", **kwargs):
        return self.ledger.consume_tool(task, arm, **({
            "operation": op, "tool": "get_baseline", "input_sha256": "e"*64,
            "workspace_id": self.workspace, "project_id": self.project,
        } | kwargs))

    def experiment(self, op, *, task=0, arm=Arm.DYNAMIC, **kwargs):
        fixture = self.protocol.tasks[task]
        return self.ledger.reserve_experiment(fixture.task_id, arm, **({
            "operation": op, "fixture_sha256": fixture.fixture_sha256, "workspace_version_sha256": "f"*64,
            "guest": fixture.guest,
        } | kwargs))

    def test_conditional_approval_cannot_be_used_to_dispatch_live(self):
        with self.assertRaisesRegex(PilotBudgetDenied, "shared durable"):
            self.ledger.assert_live_dispatch()
        with self.assertRaises(ValueError):
            self.new(retention_evidence_sha256=None)
        with self.assertRaises(ValueError):
            self.new(tasks=self.protocol.tasks[:-1])
        with self.assertRaises(ValueError):
            PilotLimits(total_spend_micros=12_000_001)
        with self.assertRaises(ValueError):
            self.new(provider=replace(self.pin, max_input_tokens=24_000))

    def test_approved_estimate_is_buffered_and_settles_provider_measurement(self):
        from research.intelligence.usage import UsageRecord
        pin = EstimatedLunaPilotPricing(self.pin.route_sha256, self.pin.pricing_sha256)
        self.ledger = self.new(provider=pin)
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        permit = self.call(context=b"abcd")
        self.assertEqual((permit.reserved_tokens, permit.reserved_micros), (716, 458))
        self.ledger.settle_luna_usage("op", UsageRecord(
            "specialist", "reasoning", 100, 50, "provider",
            provider_request_id="dummy", reported_model="gpt-6-luna",
        ))
        self.assertEqual((self.ledger.totals()["tokens"], self.ledger.totals()["cost_micros"]), (150, 100))

    def test_missing_provider_usage_holds_reservation_and_halts(self):
        from research.intelligence.usage import UsageRecord
        pin = EstimatedLunaPilotPricing(self.pin.route_sha256, self.pin.pricing_sha256)
        self.ledger = self.new(provider=pin)
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        prior = self.call()
        self.ledger.settle_luna_usage("op", UsageRecord("specialist", "reasoning", 1, 1, "estimate"))
        self.assertEqual(self.ledger.totals()["tokens"], prior.reserved_tokens)
        self.assertEqual(self.ledger.totals()["cost_micros"], prior.reserved_micros)
        with self.assertRaisesRegex(PilotBudgetDenied, "paused"):
            self.call("next")

    def test_estimated_plan_still_refuses_large_requests_before_dispatch(self):
        pin = EstimatedLunaPilotPricing(self.pin.route_sha256, self.pin.pricing_sha256)
        self.ledger = self.new(provider=pin)
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        with self.assertRaisesRegex(PilotBudgetDenied, "limit reached"):
            self.call(context=b"z"*23_500, output_tokens=100)
        with self.assertRaisesRegex(PilotBudgetDenied, "shared durable"):
            self.ledger.assert_live_dispatch()

    def test_never_create_or_replace_an_unplanned_arm_run(self):
        for task in self.protocol.tasks:
            for arm in Arm:
                self.ledger.start_run(task.task_id, arm)
        self.assertEqual(self.ledger.totals()["runs"], 48)
        with self.assertRaisesRegex(PilotBudgetDenied, "restart"):
            self.ledger.start_run("task-0", Arm.DYNAMIC)
        with self.assertRaisesRegex(PilotBudgetDenied, "preregistered"):
            self.ledger.start_run("invented", Arm.DYNAMIC)

    def test_verified_worst_case_pricing_and_tokens_then_measured_settlement(self):
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        first = self.call()
        self.assertEqual((first.reserved_tokens, first.reserved_micros), (1200, 727))
        self.assertTrue(first.fresh)
        self.assertFalse(self.call().fresh)
        with self.assertRaisesRegex(PilotBudgetDenied, "different resources"):
            self.call(context=b"[]")
        with self.assertRaisesRegex(PilotBudgetDenied, "pinned provider"):
            self.call("route-change", route_sha256="0"*64)
        with self.assertRaisesRegex(PilotBudgetDenied, "bounded context"):
            self.call("too-big", context=b"z"*(24*1024+1))
        self.ledger.settle_provider("op", actual_tokens=445, actual_micros=400)
        self.assertEqual(self.ledger.totals()["calls"], 1)
        self.assertEqual(self.ledger.totals()["tokens"], 445)
        self.assertEqual(self.ledger.totals()["cost_micros"], 400)
        with self.assertRaisesRegex(PilotBudgetDenied, "already final"):
            self.ledger.settle_provider("op", actual_tokens=10, actual_micros=10)

    def test_unknown_charge_stays_reserved_and_pauses_all_arms(self):
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        self.ledger.start_run("task-0", Arm.FIXED_AGENTS)
        self.call()
        self.ledger.settle_provider("op", actual_tokens=750)
        self.assertEqual(self.ledger.totals()["tokens"], 1200)
        self.assertEqual(self.ledger.totals()["cost_micros"], 727)
        with self.assertRaisesRegex(PilotBudgetDenied, "unresolved provider"):
            self.call("other", arm=Arm.FIXED_AGENTS)

    def test_overage_is_reported_not_erased_and_disallows_next_call(self):
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        self.call()
        self.ledger.settle_provider("op", actual_tokens=1201, actual_micros=4)
        self.assertEqual(self.ledger.totals()["tokens"], 1201)
        with self.assertRaisesRegex(PilotBudgetDenied, "exceeded"):
            self.call("retry")

    def test_aggregate_reservations_are_atomic_and_reasoning_slots_are_shared(self):
        for arm in Arm:
            self.ledger.start_run("task-0", arm)
        def reserve(arm):
            try:
                return self.call(f"op-{arm.value}", arm=arm).fresh
            except PilotBudgetDenied:
                return False

        with ThreadPoolExecutor(max_workers=4) as pool:
            accepted = list(pool.map(reserve, list(Arm)))
        self.assertEqual(sum(accepted), 2)
        self.assertEqual(self.ledger.totals()["tokens"], 2*1200)
        self.assertEqual(self.ledger.totals()["cost_micros"], 2*727)

    def test_single_arm_no_tools_no_extra_calls_other_arms_have_matched_allowance(self):
        for arm in Arm:
            self.ledger.start_run("task-0", arm)
        self.call(arm=Arm.SINGLE)
        self.ledger.settle_provider("op", actual_tokens=10, actual_micros=10)
        with self.assertRaisesRegex(PilotBudgetDenied, "Call"):
            self.call("second", arm=Arm.SINGLE)
        with self.assertRaisesRegex(PilotBudgetDenied, "read-only tool"):
            self.tool("tool-a", arm=Arm.SINGLE)
        for arm in (Arm.TOOL_AGENT, Arm.FIXED_AGENTS, Arm.DYNAMIC):
            for idx in range(8):
                self.assertTrue(self.tool(f"{arm.value}-{idx}", arm=arm).fresh)
            self.assertFalse(self.tool(f"{arm.value}-0", arm=arm).fresh)
            with self.assertRaisesRegex(PilotBudgetDenied, "limit"):
                self.tool(f"{arm.value}-too-many", arm=arm)
        with self.assertRaisesRegex(PilotBudgetDenied, "scope-bound"):
            self.tool("wrong-project", project_id=uuid4())
        with self.assertRaisesRegex(PilotBudgetDenied, "scope-bound"):
            self.tool("not-allowlisted", tool="host-shell")
        with self.assertRaisesRegex(PilotBudgetDenied, "different resources"):
            self.tool("D-0", input_sha256="0"*64)
        self.assertEqual(self.ledger.totals()["tools"], 24)

    def test_per_run_and_global_token_money_and_time_ceilings_are_separate(self):
        self.ledger = self.new(limits=PilotLimits(total_tokens=1300, total_spend_micros=900))
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        self.ledger.start_run("task-0", Arm.TOOL_AGENT)
        self.call()
        with self.assertRaisesRegex(PilotBudgetDenied, "Call, token or verified spend"):
            self.call("second", arm=Arm.TOOL_AGENT)
        self.clock[0] = 900
        with self.assertRaisesRegex(PilotBudgetDenied, "arm-run deadline"):
            self.tool("late")
        self.clock[0] = 28800
        with self.assertRaisesRegex(PilotBudgetDenied, "pilot deadline"):
            self.ledger.start_run("task-1", Arm.DYNAMIC)

    def test_full_six_call_cap_and_shared_tool_limit(self):
        self.ledger = self.new(limits=PilotLimits(total_tools=1))
        self.ledger.start_run("task-0", Arm.TOOL_AGENT)
        self.ledger.start_run("task-1", Arm.FIXED_AGENTS)
        for index in range(6):
            operation = f"call-{index}"
            self.call(operation, arm=Arm.TOOL_AGENT)
            self.ledger.settle_provider(operation, actual_tokens=1, actual_micros=1)
        with self.assertRaisesRegex(PilotBudgetDenied, "Call"):
            self.call("seventh", arm=Arm.TOOL_AGENT)
        self.tool("first-tool", arm=Arm.TOOL_AGENT)
        with self.assertRaisesRegex(PilotBudgetDenied, "Tool request limit"):
            self.tool("over-shared-tool", task="task-1", arm=Arm.FIXED_AGENTS)

    def test_storage_ceiling_applies_even_after_verified_guest_exit(self):
        self.ledger = self.new(limits=PilotLimits(held_storage_bytes=2*MIB+64*1024))
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        self.experiment("first")
        self.ledger.finish_experiment("first", cleanup_confirmed=True)
        with self.assertRaisesRegex(PilotBudgetDenied, "storage reservation"):
            self.experiment("second")

    def test_exact_resource_tier_and_one_guest_global_with_retained_storage(self):
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        self.ledger.start_run("task-0", Arm.FIXED_AGENTS)
        self.ledger.start_run("task-9", Arm.DYNAMIC)
        with self.assertRaisesRegex(PilotBudgetDenied, "exact frozen"):
            self.experiment("synthesis", task=9)
        with self.assertRaisesRegex(PilotBudgetDenied, "exact frozen"):
            self.experiment("escalate", guest=replace(self.guest, wall_seconds=61))
        self.experiment("first")
        self.assertFalse(self.experiment("first").fresh)
        with self.assertRaisesRegex(PilotBudgetDenied, "different resources"):
            self.experiment("first", workspace_version_sha256="0"*64)
        with self.assertRaisesRegex(PilotBudgetDenied, "free native slot"):
            self.experiment("parallel", arm=Arm.FIXED_AGENTS)
        self.ledger.finish_experiment("first", cleanup_confirmed=True)
        self.experiment("second")
        self.ledger.finish_experiment("second", cleanup_confirmed=True)
        with self.assertRaisesRegex(PilotBudgetDenied, "attempt limit"):
            self.experiment("third")
        self.assertEqual(self.ledger.totals()["held_storage_bytes"], 2*(2*MIB+64*1024))

    def test_unconfirmed_native_cleanup_halts_without_release(self):
        self.ledger.start_run("task-0", Arm.DYNAMIC)
        self.experiment("experiment")
        self.ledger.finish_experiment("experiment", cleanup_confirmed=False)
        with self.assertRaisesRegex(PilotBudgetDenied, "cleanup was not verified"):
            self.tool("tool")
        self.assertEqual(self.ledger.totals()["held_storage_bytes"], 2*MIB+64*1024)

