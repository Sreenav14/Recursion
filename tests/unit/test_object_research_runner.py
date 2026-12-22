"""The opt-in native diagnostic does not alter the receipt or guest calls."""

import asyncio
import json
import os
import sys
from dataclasses import asdict
from io import BytesIO
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from research.api.object_storage import ObjectRef
from research.experiments import object_research_runner as runner
from research.experiments.research_environment import MIB, ObjectDatasetHandle, ResearchEnvironment, ResearchResourceBudget
from research.kernel import Scope


class ObjectRunnerTimingTests(IsolatedAsyncioTestCase):
    async def test_opt_in_timing_is_ordered_and_does_not_change_result_bytes(self):
        scope = Scope.parse(uuid4(), uuid4())
        w, p = scope.workspace_id, scope.project_id
        dataset = ObjectDatasetHandle(w, p, uuid4(), uuid4(), "a" * 64, "b" * 64, 5000,
                                      "application/json", "development_features")
        budget = ResearchResourceBudget(1, 256*MIB, 128*MIB, 35, 8, 4, 128*MIB, 64, 32, MIB, MIB,
                                        128*1024, 0, 0, 0, 4096, 250, 1400, MIB)
        environment = ResearchEnvironment(w, p, "docker.io/library/python@sha256:" + "1" * 64,
                                          budget, datasets=(dataset,))
        private_tag = "private-fixture-not-in-timing"
        ref = ObjectRef("ar-artifacts", private_tag, "version", "a" * 64, 5000)
        kwargs = dict(scope=scope, attempt=uuid4(), manifest={}, version_sha256="c" * 64,
                      environment=environment, dataset_ref=ref, approved=lambda: True,
                      active=lambda: True, host_ready=lambda _: True)

        async def sample(enabled, error=None, stage="guest_command"):
            guest = Mock()
            guest.fs = Mock(mkdir=AsyncMock(), write=AsyncMock(), write_stream=AsyncMock())
            guest.exec = AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout_bytes=0, stderr_bytes=0))
            guest.metrics = AsyncMock(return_value=SimpleNamespace(vcpu_time_ns=17))
            provider = Mock(python_image_ready=AsyncMock(return_value=True), _create=AsyncMock(return_value=guest),
                            destroy=AsyncMock(side_effect=error if stage == "guest_cleanup" else None))
            workspace = SimpleNamespace(entrypoint="main.py", files=[
                SimpleNamespace(kind="source", path="main.py", content=private_tag)])
            store = Mock()
            with (patch.dict(os.environ, {"RECURSION_LOCAL_NATIVE_TIMING": "1" if enabled else "0"}),
                  patch.object(runner.ExperimentalWorkspace, "verify_manifest", return_value=workspace),
                  patch.object(runner, "verify_dataset_object"),
                  patch.object(runner, "prepare_guest_transfer", new_callable=AsyncMock,
                               side_effect=error if stage == "input_staging" else None),
                  patch.object(runner, "stage_verified_file", new_callable=AsyncMock),
                  patch.object(runner, "_capture", new_callable=AsyncMock, return_value=(0, "d" * 64), side_effect=error if stage == "guest_command" else None),
                  patch.object(runner, "seal_guest_outputs", new_callable=AsyncMock, return_value=["predictions.json"], side_effect=error if stage == "output_sealing" else None),
                  patch.object(runner, "spool_sealed_guest_output", new_callable=AsyncMock,
                               return_value=(runner.FileReceipt("a" * 64, 5000), BytesIO())),
                  patch.object(runner, "retain_sealed_file", return_value=ref),
                  patch.object(runner, "monotonic_ns", side_effect=[100, 125]),
                  patch.object(runner, "perf_counter_ns", side_effect=range(0, 120, 10)) as timing_clock):
                if error is not None:
                    with self.assertLogs(runner.__name__, "WARNING") as records:
                        with self.assertRaises(type(error)) as caught:
                            await runner.run_object_research(provider, store, **kwargs)
                    self.assertIs(caught.exception, error)
                    expected = [f"Object guest stage interrupted: {stage}"]
                    if enabled:
                        expected.append("Native timing incomplete ns: stage=guest_command copy=10 launch=10 stage=10 destroy=10")
                    else:
                        timing_clock.assert_not_called()
                    self.assertEqual([r.getMessage() for r in records.records], expected)
                    provider.destroy.assert_awaited_once_with(kwargs["attempt"])
                    return
                context = self.assertLogs(runner.__name__, "WARNING") if enabled else self.assertNoLogs(runner.__name__)
                with context as records:
                    result = await runner.run_object_research(provider, store, **kwargs)
            if enabled:
                self.assertEqual(len(records.records), 1)
                self.assertEqual(records.records[0].getMessage(),
                                 "Native timing ns: copy=10 launch=10 stage=10 command=25 spool=10 destroy=10 publish=10")
                self.assertNotIn(private_tag, records.records[0].getMessage())
            else:
                timing_clock.assert_not_called()
            return (json.dumps(asdict(result), sort_keys=True).encode(), provider.mock_calls, guest.mock_calls)

        self.assertEqual(await sample(False), await sample(True))
        await sample(False, ValueError(private_tag))
        await sample(True, ValueError(private_tag))
        for stage, error_type in (("input_staging", OSError), ("output_sealing", ValueError),
                                  ("guest_cleanup", RuntimeError)):
            with self.subTest(stage=stage):
                await sample(False, error_type(private_tag), stage)

    async def test_command_failure_reason_is_fixed_and_never_includes_guest_content(self):
        secret = b"private-fixture-not-for-logs"
        budget = SimpleNamespace(cpu_seconds=2, open_files=16, processes=4, address_space_bytes=MIB,
                                 max_file_bytes=MIB, command_seconds=4, max_log_bytes=8)
        cases = [
            ([SimpleNamespace(event_type="failed", data=secret)], RuntimeError, "stream_failed"),
            ([SimpleNamespace(event_type="exited", code=99, data=secret)], ValueError, "nonzero_exit code=99"),
            ([SimpleNamespace(event_type="exited", code=-9, data=secret)], ValueError, "nonzero_exit code=-9"),
            ([SimpleNamespace(event_type="exited", code="private", data=secret)], ValueError, "nonzero_exit code=unknown"),
            ([SimpleNamespace(event_type="stderr", data=secret)], ValueError, "console_byte_limit"),
            ([], RuntimeError, "missing_exit_status"),
            ([], TimeoutError, "command_deadline"),
        ]
        with patch.dict(sys.modules, {"microsandbox.types": SimpleNamespace(Rlimit=Mock(), RlimitResource=Mock())}):
            for events, error, reason in cases:
                with self.subTest(reason=reason):
                    async def stream():
                        if reason == "command_deadline":
                            await asyncio.sleep(5)
                        for event in events:
                            yield event
                    cmd_budget = SimpleNamespace(**vars(budget))
                    if reason == "command_deadline":
                        cmd_budget.command_seconds = -1  # expire the host timer immediately
                    guest = SimpleNamespace(exec_stream=AsyncMock(return_value=stream()))
                    with self.assertLogs(runner.__name__, "WARNING") as records, self.assertRaises(error):
                        await runner._capture(guest, command_args=[], budget=cmd_budget)
                    self.assertEqual([r.getMessage() for r in records.records], ["Guest command rejected: " + reason])
