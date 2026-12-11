"""Native adapter for the pinned local runtime."""

import asyncio
from hashlib import file_digest
import json
from importlib.metadata import version
from tempfile import TemporaryFile
from time import monotonic_ns
from uuid import UUID

from .python_workspace import (
    PYTHON_ARGV, PYTHON_EXECUTABLE, build_python_workspace_packet, python_workspace_provenance,
    validate_python_image,
)
from .sandbox import ExecutionReceipt, MAX_CAPTURE_BYTES, MAX_RETAINED_ARTIFACT_BYTES, Output, RetainedArtifact, fixture_artifact_key
from .research_environment import ExecutionBudget
from .research_python import check_approved_research_launch, research_python_packet
from .restricted_decision import compile_guest_decision, decision_packet, decision_provenance, restricted_workspace_source


_VERSION = "0.8.4"
_IMAGE_DIGEST = "sha256:85f2b723e106c34644cd5851d7e81ee87da98ac54672b29947c052a45d31dc2f"


async def cached_python_image_ready(sdk, image_ref: str) -> bool:
    """Read the pinned SDK cache. Never use Image.pull or replace a missing ref."""
    digest = validate_python_image(image_ref)
    try:
        async with asyncio.timeout(3):
            local = await sdk.Image.get(image_ref)
    except (sdk.ImageNotFoundError, TimeoutError):
        return False
    return (local.manifest_digest == digest and local.os == "linux"
            and local.architecture in ("amd64", "x86_64"))


class MicrosandboxLocal:
    def __init__(self, artifact_store=None, *, python_image_ref: str | None = None, approved_image=None):
        if version("microsandbox") != _VERSION or version("microsandbox-core") != _VERSION:
            raise RuntimeError("Use the pinned local sandbox environment")
        import microsandbox

        self._sdk = microsandbox
        self._artifact_store = artifact_store
        self._python_image_ref = python_image_ref
        if approved_image is not None and not callable(approved_image):
            raise TypeError("Expected an exact scoped image approval callback")
        self._approved_image = approved_image
        if approved_image is not None:
            # The Python facade chooses a configured provider lazily. Never
            # let an opt-in native registry probe resolve to a remote target.
            from microsandbox import _microsandbox
            self._configured_provider_kind = _microsandbox.configured_provider_kind
            if self._configured_provider_kind() != "local":
                raise RuntimeError("Registry-backed Microsandbox execution requires the native local SDK provider")
        if python_image_ref is not None:
            validate_python_image(python_image_ref)

    @staticmethod
    def _name(attempt_id: UUID):
        return f"recursion-fixture-{attempt_id.hex}"

    async def _create(self, attempt_id: UUID, *, image_ref: str = f"docker.io/library/alpine@{_IMAGE_DIGEST}",
                      budget: ExecutionBudget | None = None, cached_only=False):
        memory, overlay, vcpus = 256, 128, 1
        if budget is not None:
            mib = 1024**2
            if min(budget.memory_bytes, budget.overlay_bytes) < mib or budget.memory_bytes % mib or budget.overlay_bytes % mib:
                raise ValueError("Native guest memory and storage caps must be whole MiB")
            memory, overlay = budget.memory_bytes // mib, budget.overlay_bytes // mib
            vcpus = budget.vcpus
        pull_policy = {"pull_policy": self._sdk.PullPolicy.NEVER} if cached_only else {}
        create = self._sdk.Sandbox.local().create if cached_only else self._sdk.Sandbox.create
        return await create(
            self._name(attempt_id),
            image=self._sdk.Image.oci(image_ref, upper_size_mib=overlay),
            cpus=vcpus, max_cpus=vcpus, memory=memory, max_memory=memory, nested_virt=False,
            network=self._sdk.Network.none(), ephemeral=True, max_duration=45 if budget is None else budget.wall_seconds,
            **pull_policy,
        )

    async def run_fixture(self, attempt_id: UUID) -> ExecutionReceipt:
        async with asyncio.timeout(40):
            guest = await self._create(attempt_id)
            code, stdout, stderr = await self._capture(guest, "/bin/sh", ["-ec", (
                "umask 077; printf 'trusted fixture\\n' > /tmp/output.txt; "
                "printf 'fixture stdout\\n'; printf 'fixture stderr\\n' >&2"
            )])
            if code != 0:
                raise RuntimeError("Trusted fixture failed")
            artifact_code, artifact, _ = await self._capture(
                guest, "/bin/busybox", ["head", "-c", str(MAX_CAPTURE_BYTES + 1), "/tmp/output.txt"],
            )
            if artifact_code != 0:
                raise RuntimeError("Trusted fixture artifact could not be read")
            retained = None
            if self._artifact_store is not None:
                retained = await self._retain_fixture_artifact(guest, attempt_id)
            metrics = await guest.metrics()
            return ExecutionReceipt(
                _VERSION, _IMAGE_DIGEST, code, stdout, stderr, artifact, metrics.vcpu_time_ns,
                metrics.memory_bytes, metrics.upper_used_bytes, retained,
            )

    async def run_restricted_decision(self, attempt_id: UUID, *, source: str, feature_names: tuple[str, ...],
                                      rows: list[dict[str, int]], workspace_version: str | None = None) -> ExecutionReceipt:
        """Stage a closed QA candidate. The application does not dispatch this profile yet."""
        program = compile_guest_decision(source, feature_names)
        packet = decision_packet(feature_names, rows)
        proof = decision_provenance(source, program, packet)
        if workspace_version is not None:
            proof["workspace_version_sha256"] = workspace_version
        provenance = Output.capture(json.dumps(proof, sort_keys=True).encode())
        try:
            async with asyncio.timeout(40):
                guest = await self._create(attempt_id)
                code, stdout, stderr = await self._capture(guest, "/bin/busybox", ["awk", program], stdin=packet)
                return ExecutionReceipt(_VERSION, _IMAGE_DIGEST, code, stdout, stderr, provenance, None, None, None)
        finally:
            await self.destroy(attempt_id)

    async def run_restricted_workspace(self, attempt_id: UUID, *, manifest: dict, expected_version: str,
                                       feature_names: tuple[str, ...], rows: list[dict[str, int]]) -> ExecutionReceipt:
        source = restricted_workspace_source(manifest, expected_version=expected_version)
        return await self.run_restricted_decision(attempt_id, source=source, feature_names=feature_names,
                                                  rows=rows, workspace_version=expected_version)

    async def python_image_ready(self, image_ref: str) -> bool:
        if self._python_image_ref is None or self._python_image_ref != image_ref:
            return False
        return await cached_python_image_ready(self._sdk, image_ref)

    async def object_python_image_ready(self, scope, image_ref: str) -> bool:
        """Require the project catalog when installed; never fall back after denial."""
        approval = getattr(self, "_approved_image", None)
        if approval is None:
            return await self.python_image_ready(image_ref)
        from ..kernel import Scope

        if type(scope) is not Scope or self._configured_provider_kind() != "local":
            return False
        validate_python_image(image_ref)
        if await asyncio.to_thread(approval, scope, image_ref) is not True:
            return False
        if self._configured_provider_kind() != "local":
            return False
        return await cached_python_image_ready(self._sdk, image_ref)

    async def create_object_guest(self, attempt_id, *, scope, image_ref, budget):
        """Recheck catalog and the cache immediately before a catalog-backed boot."""
        registry_mode = getattr(self, "_approved_image", None) is not None
        if registry_mode:
            if not await self.object_python_image_ready(scope, image_ref):
                raise PermissionError("Scoped cached image approval no longer applies")
            return await self._create(attempt_id, image_ref=image_ref, budget=budget, cached_only=True)
        return await self._create(attempt_id, image_ref=image_ref, budget=budget)

    async def run_python_workspace(self, attempt_id: UUID, *, manifest: dict, expected_version: str,
                                   image_ref: str, input_bytes: bytes) -> ExecutionReceipt:
        """Execute approved bounded Python only inside the native microVM."""
        image_digest = validate_python_image(image_ref)
        if self._python_image_ref != image_ref:
            raise PermissionError("Controlled Python image is not operator-approved")
        packet = build_python_workspace_packet(manifest, expected_version=expected_version, input_bytes=input_bytes)
        proof = python_workspace_provenance(manifest, expected_version=expected_version, input_bytes=input_bytes)
        return await self._run_python_packet(attempt_id, image_ref, image_digest, packet, proof)

    async def run_research_workspace(self, attempt_id: UUID, *, manifest, expected_version, environment,
                                     approved_profile, input_bytes, dataset_id, version_id, schema_sha256):
        contract = check_approved_research_launch(
            approved_profile, manifest=manifest, environment=environment, runtime_version=_VERSION,
        )
        packet, proof = research_python_packet(
            manifest, expected_version=expected_version, environment=environment,
            approved_environment_sha256=approved_profile["environment_sha256"], input_bytes=input_bytes,
            dataset_id=dataset_id, version_id=version_id, schema_sha256=schema_sha256,
        )
        proof["contract_sha256"] = contract
        return await self._run_python_packet(attempt_id, environment.image_ref, environment.image_digest,
                                             packet, proof, budget=environment.resources)

    async def _run_python_packet(self, attempt_id, image_ref, image_digest, packet, proof, *, budget=None):
        if not await self.python_image_ready(image_ref):
            raise RuntimeError("Approved controlled Python image is not ready in the Microsandbox cache")
        options = {"budget": budget} if budget is not None else {}
        try:
            async with asyncio.timeout(budget.wall_seconds if budget is not None else 40):
                guest = await self._create(attempt_id, image_ref=image_ref, **options)
                start = monotonic_ns()
                code, stdout, stderr = await self._capture(
                    guest, PYTHON_EXECUTABLE, list(PYTHON_ARGV), stdin=packet, clean_env=True, **options,
                )
                elapsed = monotonic_ns() - start
                telemetry = None
                if budget is not None:
                    proof = proof | {"command_wall_ns": elapsed}
                    try:
                        async with asyncio.timeout(1):
                            telemetry = await guest.metrics()
                    except Exception:
                        telemetry = None
                provenance = Output.capture(json.dumps(proof, sort_keys=True).encode())
                measurements = tuple(
                    value if type(value := getattr(telemetry, name, None)) is int and value > 0 else None
                    for name in ("vcpu_time_ns", "memory_bytes", "upper_used_bytes")
                )
                return ExecutionReceipt(_VERSION, image_digest, code, stdout, stderr, provenance, *measurements)
        finally:
            await self.destroy(attempt_id)

    async def _retain_fixture_artifact(self, guest, attempt_id):
        fixture_size = 256 * 1024
        stream = TemporaryFile()
        try:
            code, _, stderr = await self._capture(
                guest, "/bin/busybox", ["head", "-c", str(fixture_size), "/dev/zero"], artifact_stream=stream,
            )
            size = stream.tell()
            if code != 0 or stderr.size_bytes or size != fixture_size:
                raise RuntimeError("Large trusted fixture artifact was incomplete")
            stream.seek(0)
            digest = file_digest(stream, "sha256").hexdigest()
        except BaseException:
            stream.close()
            raise

        def upload():
            with stream:
                version_id = self._artifact_store.put_stream(
                    "ar-artifacts", fixture_artifact_key(attempt_id, digest), stream, size_bytes=size, sha256=digest,
                )
                return RetainedArtifact(version_id, digest, size)

        task = asyncio.create_task(asyncio.to_thread(upload))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # The upload owns the file until its bounded client calls return.
            # Cancellation prevents the worker from publishing the object reference.
            task.add_done_callback(lambda future: future.exception() if not future.cancelled() else None)
            raise

    async def _capture(self, guest, command, arguments, *, artifact_stream=None, stdin=None, clean_env=False, budget=None):
        from microsandbox.types import Rlimit, RlimitResource

        budget = budget or ExecutionBudget()
        limits = [Rlimit.cpu(budget.cpu_seconds), Rlimit.nofile(budget.open_files),
                  Rlimit(RlimitResource.NPROC, budget.processes, budget.processes),
                  Rlimit(RlimitResource.AS, budget.address_space_bytes, budget.address_space_bytes),
                  Rlimit(RlimitResource.FSIZE, budget.max_file_bytes, budget.max_file_bytes),
                  Rlimit(RlimitResource.CORE, 0, 0)]
        streams = {"stdout": bytearray(), "stderr": bytearray()}
        try:
            async with asyncio.timeout(budget.command_seconds + 1):
                environment = {"env": {}} if clean_env else {}
                handle = await guest.exec_stream(
                    command, arguments, timeout=budget.command_seconds, user="nobody", rlimits=limits, stdin=stdin, **environment,
                )
                async for event in handle:
                    if event.event_type == "exited" and event.code is not None:
                        return event.code, Output.capture(bytes(streams["stdout"])), Output.capture(bytes(streams["stderr"]))
                    if event.event_type == "failed":
                        raise RuntimeError("Sandbox command stream failed")
                    if event.event_type in streams and event.data is not None:
                        if event.event_type == "stdout" and artifact_stream is not None:
                            if artifact_stream.tell() + len(event.data) > MAX_RETAINED_ARTIFACT_BYTES:
                                raise ValueError("Fixture artifact exceeded its approved size")
                            artifact_stream.write(event.data)
                            continue
                        stream = streams[event.event_type]
                        if len(stream) + len(event.data) > budget.max_capture_bytes:
                            # The lease owner destroys the guest before settling the failed attempt.
                            raise ValueError("Fixture output exceeded its approved size")
                        stream.extend(event.data)
        except self._sdk.ExecTimeoutError as error:
            raise TimeoutError("The fixture command timed out") from error
        raise RuntimeError("Sandbox command stream ended without an exit status")

    async def destroy(self, attempt_id: UUID):
        name = self._name(attempt_id)
        async with asyncio.timeout(12):
            try:
                guest = await self._sdk.Sandbox.get(name)
                await guest.destroy(force=True, timeout=5)
            except self._sdk.SandboxNotFoundError:
                pass
            try:
                await self._sdk.Sandbox.get(name)
            except self._sdk.SandboxNotFoundError:
                return
            raise RuntimeError("Sandbox remains registered after destruction")
