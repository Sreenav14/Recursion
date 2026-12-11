"""Workspace-only diagnostics in a scoped, networkless native guest."""

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from uuid import UUID, uuid5

from ..kernel import Scope, fingerprint
from .research_environment import RESOURCE_PROFILE, ResearchEnvironment
from .workspace import ExperimentalWorkspace
from .workspace_ide import CandidateWorkspaceIDE, GuestCheckPlan, GuestCheckRequest


_COMMAND = "/usr/local/bin/python3"
_MAX_PACKET = 64 * 1024
_LAUNCHER = r"""
import ctypes, importlib.util, io, json, os, pathlib, sys, tempfile, unittest
if os.geteuid() == 0 or ctypes.CDLL(None, use_errno=True).prctl(38, 1, 0, 0, 0) != 0:
    raise PermissionError("Expected a restricted guest identity")
data = sys.stdin.buffer.read(65537)
if len(data) > 65536:
    raise ValueError("Oversized workspace packet")
packet = json.loads(data)
os.environ.clear()
os.umask(0o077)
root = pathlib.Path(tempfile.mkdtemp(prefix="recursion-devcheck-", dir="/tmp"))
for name, content in packet["files"]:
    parts = name.split("/")
    if not all(p and p not in (".", "..") and not p.startswith(".") for p in parts):
        raise ValueError("Invalid relative source name")
    path = root.joinpath(*parts)
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as output:
        output.write(content.encode("utf-8"))
if packet["operation"] == "python_syntax":
    for name in packet["paths"]:
        try:
            compile((root/name).read_bytes(), name, "exec", dont_inherit=True)
        except SyntaxError:
            raise SystemExit(1)
    raise SystemExit(0)
if packet["operation"] != "python_development_tests":
    raise ValueError("Unexpected check operation")
sys.stdin = sys.__stdin__ = io.StringIO("")
sys.path.extend((str(root), str((root/packet["entrypoint"]).parent)))
os.chdir(root)
suite = unittest.TestSuite()
for index, name in enumerate(packet["paths"]):
    spec = importlib.util.spec_from_file_location(f"_candidate_test_{index}", root/name)
    if spec is None or spec.loader is None:
        raise ImportError("Could not load selected test file")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
if not suite.countTestCases():
    raise SystemExit(5)
class Discard:
    def write(self, text):
        pass
    def flush(self):
        pass
result = unittest.TextTestRunner(stream=Discard(), verbosity=0).run(suite)
raise SystemExit(0 if result.wasSuccessful() and result.testsRun > len(result.skipped) else 1)
"""


class WorkspaceGuestCleanupIncomplete(RuntimeError):
    """Do not settle a check while its guest teardown is unverified."""


@dataclass(frozen=True, slots=True)
class WorkspaceGuestCheckReceipt:
    version_sha256: str
    environment_sha256: str
    image_digest: str
    operation: str
    paths: tuple[str, ...]
    status: str
    exit_code: int
    console_size_bytes: int
    console_sha256: str
    command_sha256: str


async def _capture(guest, *, packet, budget):
    from microsandbox.types import Rlimit, RlimitResource

    # Do not grant extra in-guest processes for syntax or stdlib unittest.
    limits = [Rlimit.cpu(budget.cpu_seconds), Rlimit.nofile(budget.open_files),
              Rlimit(RlimitResource.NPROC, 1, 1), Rlimit(RlimitResource.AS, budget.address_space_bytes,
                                                      budget.address_space_bytes),
              Rlimit(RlimitResource.FSIZE, budget.max_file_bytes, budget.max_file_bytes),
              Rlimit(RlimitResource.CORE, 0, 0)]
    cap = min(4096, getattr(budget, "max_log_bytes", getattr(budget, "max_capture_bytes", 0)))
    loghash, size = sha256(), 0
    async with asyncio.timeout(budget.command_seconds + 1):
        stream = await guest.exec_stream(
            _COMMAND, ["-I", "-B", "-S", "-c", _LAUNCHER], timeout=budget.command_seconds,
            user="nobody", env={}, rlimits=limits, stdin=packet,
        )
        async for event in stream:
            if event.event_type == "failed":
                raise RuntimeError("Workspace guest stream failed")
            if event.event_type == "exited" and type(event.code) is int:
                return event.code, size, loghash.hexdigest()
            if event.event_type in ("stdout", "stderr") and event.data:
                size += len(event.data)
                if size > cap:
                    raise ValueError("Workspace guest exceeded its console limit")
                loghash.update(event.event_type.encode() + len(event.data).to_bytes(8, "big") + event.data)
    raise RuntimeError("Workspace guest did not return an exit status")


async def run_workspace_guest_check(provider, *, scope: Scope, attempt: UUID, manifest: dict,
                                    plan: GuestCheckPlan, environment: ResearchEnvironment,
                                    approved, active, host_ready):
    """Run an already independently authorized workspace-only development check.

    Callbacks must verify the exact operation, version, environment and scoped
    lease. A receipt is an untrusted-development diagnostic, not an eval result.
    Caller owns admission, crash reconciliation and fenced receipt publication.
    """
    if (type(scope) is not Scope or type(attempt) is not UUID or not attempt.int
            or type(plan) is not GuestCheckPlan or type(environment) is not ResearchEnvironment
            or environment.datasets or plan.input_policy != "workspace_only"
            or not all(callable(callback) for callback in (approved, active, host_ready))):
        raise PermissionError("An exact authorized workspace-only guest envelope is required")
    if (plan.workspace_id, plan.project_id) != (scope.workspace_id, scope.project_id):
        raise PermissionError("Workspace guest plan is out of scope")
    ide = CandidateWorkspaceIDE(manifest, expected_version=plan.version_sha256,
                                workspace_id=scope.workspace_id, project_id=scope.project_id)
    expected = ide.guest_plan(GuestCheckRequest(version_sha256=plan.version_sha256, operation=plan.operation,
        paths=plan.paths), environment=environment, approved_environment_sha256=plan.environment_sha256)
    if expected != plan:
        raise PermissionError("Workspace guest operation or resource pins changed")
    workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=plan.version_sha256)
    selected = set(plan.paths)
    files = [
        (file.path, file.content) for file in sorted(workspace.files, key=lambda f: f.path)
        if file.path in selected or (plan.operation == "python_development_tests"
                                     and file.kind == "source" and file.path.endswith(".py"))
    ]
    if any(len(content.encode("utf-8")) > plan.resources.max_file_bytes for _, content in files):
        raise ValueError("Workspace file exceeds the approved guest file limit")
    packet = json.dumps({"operation": plan.operation, "paths": plan.paths, "entrypoint": workspace.entrypoint,
                         "files": files}, ensure_ascii=False, separators=(",", ":")).encode()
    if len(packet) > _MAX_PACKET:
        raise ValueError("Workspace guest packet exceeds its hard staging limit")

    async def require_active():
        if await asyncio.to_thread(active) is not True or await asyncio.to_thread(approved) is not True:
            raise PermissionError("Workspace guest lease or authorization is no longer active")

    await require_active()
    if (await asyncio.to_thread(host_ready, plan.resources) is not True
            or await provider.object_python_image_ready(scope, environment.image_ref) is not True):
        raise RuntimeError("Workspace guest resources or approved cached image are unavailable")
    await require_active()
    try:
        async with asyncio.timeout(plan.resources.wall_seconds):
            guest = await provider.create_object_guest(attempt, scope=scope, image_ref=environment.image_ref,
                                                       budget=plan.resources)
            await require_active()
            runner = asyncio.create_task(_capture(guest, packet=packet, budget=plan.resources))
            try:
                while not runner.done():
                    await asyncio.wait({runner}, timeout=0.5)
                    await require_active()
                code, size, console = runner.result()
            finally:
                if not runner.done():
                    runner.cancel()
                await asyncio.gather(runner, return_exceptions=True)
    finally:
        try:
            await provider.destroy(attempt)
        except Exception as exc:
            raise WorkspaceGuestCleanupIncomplete("Workspace guest cleanup_failed") from exc
    await require_active()
    status = ("passed" if code == 0 else
              "no_tests_collected" if plan.operation == "python_development_tests" and code == 5 else "failed")
    return WorkspaceGuestCheckReceipt(plan.version_sha256, plan.environment_sha256, plan.image_digest,
                                      plan.operation, plan.paths, status, code, size, console,
                                      fingerprint([_COMMAND, _LAUNCHER, sha256(packet).hexdigest()]))


def workspace_check_attempt(scope, job_id):
    return uuid5(job_id, f"workspace-guest-check:{scope.workspace_id}:{scope.project_id}")


async def work_workspace_check_claim(transport, provider, *, owner, claim, image_ref, host_ready):
    """Bridge a trusted workspace-only queue claim to the fixed guest runner.

    Transport must atomically fence active checks and result publication. An
    expired or abandoned check is not auto-retried here. Cleanup-only leases
    must use the exact deterministic attempt ID and never create a guest.
    """
    fields = {"id", "fence", "deadline", "manifest", "version_sha256", "environment",
              "environment_sha256", "operation", "paths"}
    if type(claim) is not dict or set(claim) != fields:
        raise PermissionError("Expected only workspace-development claim fields")
    scope = transport.scope
    job_id, fence = UUID(claim["id"]), claim["fence"]
    deadline = datetime.fromisoformat(claim["deadline"])
    if type(fence) is not int or fence < 1 or deadline.tzinfo is None or not job_id.int:
        raise ValueError("Invalid workspace check lease")
    attempt = workspace_check_attempt(scope, job_id)

    def active():
        return (datetime.now(timezone.utc) < deadline
                and transport.workspace_check_active(job_id, owner, fence) is True)

    try:
        environment = ResearchEnvironment.verify_provenance(claim["environment"],
            expected_sha256=claim["environment_sha256"], workspace_id=scope.workspace_id,
            project_id=scope.project_id, expected_profile=RESOURCE_PROFILE)
        if environment.image_ref != image_ref:
            raise PermissionError("Workspace check does not match the selected cached image")
        ide = CandidateWorkspaceIDE(claim["manifest"], expected_version=claim["version_sha256"],
                                    workspace_id=scope.workspace_id, project_id=scope.project_id)
        plan = ide.guest_plan(GuestCheckRequest(version_sha256=claim["version_sha256"],
            operation=claim["operation"], paths=tuple(claim["paths"])), environment=environment,
            approved_environment_sha256=claim["environment_sha256"])
        result = await run_workspace_guest_check(provider, scope=scope, attempt=attempt, manifest=claim["manifest"],
            plan=plan, environment=environment, active=active, approved=lambda: True, host_ready=host_ready)
    except WorkspaceGuestCleanupIncomplete:
        raise
    except PermissionError:
        error = "workspace_check_interrupted"
    except TimeoutError:
        error = "workspace_check_timed_out"
    except (TypeError, ValueError):
        error = "workspace_check_invalid"
    except Exception:
        error = "workspace_check_runtime_failed"
    else:
        return await asyncio.to_thread(transport.finish_workspace_check, job_id, owner, fence, receipt=asdict(result))
    return await asyncio.to_thread(transport.finish_workspace_check, job_id, owner, fence, error=error)