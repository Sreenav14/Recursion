"""Offline runner admission and teardown tests; no provider or guest boot."""

import asyncio
from dataclasses import replace
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from pathlib import Path
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from research.experiments.research_environment import DatasetHandle, MIB, ResearchEnvironment, ResearchResourceBudget
from research.experiments.workspace import ExperimentalWorkspace
from research.experiments.workspace_guest_checks import run_workspace_guest_check, workspace_check_attempt
from workers.execution.sandbox_fixtures import run_workspace_check_once
from research.experiments.workspace_ide import CandidateWorkspaceIDE, GuestCheckRequest
from research.kernel import Scope


class WorkspaceGuestChecksTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.environment = ResearchEnvironment(self.scope.workspace_id, self.scope.project_id,
                                               "registry.example.org/python@sha256:" + "a" * 64)
        self.manifest = ExperimentalWorkspace.model_validate({
            "entrypoint": "src/main.py", "files": [
                {"path": "src/main.py", "kind": "source", "content": "def demo():\n    return 0"},
                {"path": "tests/test_demo.py", "kind": "test", "content": "public-test-marker"},
                {"path": "data.json", "kind": "development_data", "content": "never-forward-marker"},
            ], "metric": "Public", "baseline": "Stub", "acceptance_criterion": "Review",
            "representative_inputs": "Synthetic values",
        }).manifest()
        self.ide = CandidateWorkspaceIDE(self.manifest, expected_version=self.manifest["version_sha256"],
                                         workspace_id=self.scope.workspace_id, project_id=self.scope.project_id)
        self.approved = Mock(return_value=True)
        self.active = Mock(return_value=True)
        self.host_ready = Mock(return_value=True)
        self.provider = AsyncMock()
        self.provider.object_python_image_ready.return_value = True
        self.attempt = uuid4()

    def plan(self, operation="python_development_tests", environment=None):
        environment = environment or self.environment
        return self.ide.guest_plan(GuestCheckRequest(version_sha256=self.manifest["version_sha256"], operation=operation),
                                   environment=environment, approved_environment_sha256=environment.environment_sha256)

    async def run_check(self, **kwargs):
        return await run_workspace_guest_check(self.provider, **(dict(
            scope=self.scope, attempt=self.attempt, manifest=self.manifest, plan=self.plan(), environment=self.environment,
            approved=self.approved, active=self.active, host_ready=self.host_ready,
        ) | kwargs))

    async def test_public_test_packet_and_teardown_before_diagnostic(self):
        with patch("research.experiments.workspace_guest_checks._capture", new=AsyncMock(return_value=(1, 8, "b"*64))) as capture:
            receipt = await self.run_check()
        packet = json.loads(capture.await_args.kwargs["packet"])
        self.assertEqual({file[0] for file in packet["files"]}, {"src/main.py", "tests/test_demo.py"})
        self.assertNotIn("never-forward-marker", str(packet))
        self.assertEqual(packet["paths"], ["tests/test_demo.py"])
        self.assertEqual(receipt.status, "failed")
        self.assertEqual(receipt.console_sha256, "b"*64)
        self.provider.destroy.assert_awaited_once_with(self.attempt)

    async def test_no_tests_collected_is_not_success(self):
        with patch("research.experiments.workspace_guest_checks._capture", new=AsyncMock(return_value=(5, 0, "b"*64))):
            self.assertEqual((await self.run_check()).status, "no_tests_collected")

    async def test_preboot_rejects_stale_approval_plan_dataset_or_cache(self):
        self.approved.return_value = False
        with self.assertRaises(PermissionError):
            await self.run_check()
        self.approved.return_value = True
        self.provider.object_python_image_ready.return_value = False
        with self.assertRaisesRegex(RuntimeError, "cached image"):
            await self.run_check()
        with self.assertRaises(PermissionError):
            await self.run_check(plan=replace(self.plan(), image_digest="sha256:"+"b"*64))
        dataset = DatasetHandle(self.scope.workspace_id, self.scope.project_id, uuid4(), uuid4(),
                                "b"*64, "c"*64, 2, "text/csv", "development_features")
        environment = replace(self.environment, datasets=(dataset,))
        with self.assertRaises(PermissionError):
            await self.run_check(plan=self.plan(environment=environment), environment=environment)
        self.provider.create_object_guest.assert_not_awaited()

    async def test_lease_revocation_cancels_check_and_destroys_guest(self):
        async def interrupted(*_args, **_kwargs):
            self.active.return_value = False
            await asyncio.Future()

        with patch("research.experiments.workspace_guest_checks._capture", side_effect=interrupted):
            with self.assertRaisesRegex(PermissionError, "no longer active"):
                await asyncio.wait_for(self.run_check(), timeout=2)
        self.provider.destroy.assert_awaited_once_with(self.attempt)

    async def test_cleanup_failure_prevents_receipt(self):
        self.provider.destroy.side_effect = RuntimeError("cleanup_failed")
        with patch("research.experiments.workspace_guest_checks._capture", new=AsyncMock(return_value=(0, 0, "b"*64))):
            with self.assertRaisesRegex(RuntimeError, "cleanup_failed"):
                await self.run_check()


    def native_claim(self):
        bounds = ResearchResourceBudget(
            vcpus=1, memory_bytes=256*MIB, overlay_bytes=128*MIB, wall_seconds=20, command_seconds=10,
            cpu_seconds=2, address_space_bytes=128*MIB, open_files=64, processes=1, max_file_bytes=64*1024,
            max_dataset_bytes=4096, max_prediction_bytes=4096, max_artifact_bytes=0, max_artifacts=0,
            artifact_retention_seconds=0, max_log_bytes=4096, max_evaluation_samples=4,
            max_candidates_per_sample=4, max_evaluation_bytes=4096,
        )
        environment = replace(self.environment, resources=bounds)
        plan = self.plan(environment=environment)
        return {
            "id": str(uuid4()), "fence": 4, "deadline": (datetime.now(timezone.utc)+timedelta(seconds=65)).isoformat(),
            "manifest": self.manifest, "version_sha256": plan.version_sha256, "operation": plan.operation,
            "paths": list(plan.paths), "environment": environment.provenance(),
            "environment_sha256": environment.environment_sha256,
        }

    async def test_native_dispatch_obtains_scoped_claim_revokes_readiness_and_settles(self):
        transport, readiness = Mock(), AsyncMock()
        transport.scope = self.scope
        transport.workspace_check_active.return_value = True
        readiness.publish.return_value = True
        claim = transport.claim_workspace_check.return_value = self.native_claim()
        self.provider._approved_image = lambda *_: True

        async def capture(*args, **kwargs):
            readiness.publish.assert_awaited_once_with(False)
            return 0, 0, "b" * 64

        with (patch("workers.execution.sandbox_fixtures.resources_available", return_value=True),
              patch("research.experiments.workspace_guest_checks._capture", side_effect=capture)):
            handled = await run_workspace_check_once(transport, self.provider, Path("unused"), "native-owner",
                                                     image_ref=self.environment.image_ref, readiness=readiness)
        self.assertTrue(handled)
        receipt = transport.finish_workspace_check.call_args.kwargs["receipt"]
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(transport.finish_workspace_check.call_args.args[1:], ("native-owner", 4))
        attempt = workspace_check_attempt(self.scope, transport.finish_workspace_check.call_args.args[0])
        self.provider.destroy.assert_awaited_once_with(attempt)

    async def test_native_dispatch_does_not_claim_on_unapproved_legacy_provider(self):
        transport = Mock()
        self.provider._approved_image = None
        self.assertFalse(await run_workspace_check_once(transport, self.provider, Path("unused"), "native-owner",
                                                        image_ref=self.environment.image_ref))
        transport.claim_workspace_check.assert_not_called()
        self.provider.create_object_guest.assert_not_awaited()