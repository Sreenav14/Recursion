"""Run an already admitted object-backed research workspace in Microsandbox."""

import asyncio
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import logging
import os
from tempfile import TemporaryFile
from time import monotonic_ns, perf_counter_ns
from uuid import UUID

from ..api.object_storage import ObjectRef
from ..kernel import Scope, fingerprint
from .research_environment import RESOURCE_PROFILE, ResearchEnvironment
from .research_guest_io import (
    ARTIFACT_PATH, CONTROL_ROOT, FEATURE_PATH, PREDICTIONS_PATH,
    prepare_guest_transfer, seal_guest_outputs, spool_sealed_guest_output,
)
from .research_objects import FileReceipt, retain_sealed_file, stage_verified_file, verify_dataset_object
from .workspace import ExperimentalWorkspace

_SOURCE = CONTROL_ROOT + "/source"
_DATA = FEATURE_PATH + "/features"
_RUN = r"""
import ctypes
import os
import pathlib
import runpy
import sys
if os.geteuid() == 0 or ctypes.CDLL(None, use_errno=True).prctl(38, 1, 0, 0, 0) != 0:
    raise PermissionError("The candidate requires a restricted guest identity")
root, entry, data, predictions, artifact = sys.argv[1:]
source = pathlib.Path(entry)
os.environ.clear()
os.chdir(pathlib.Path(predictions).parent)
sys.dont_write_bytecode = True
sys.path[:0] = [root, str(source.parent)]
sys.argv = [entry, data, predictions, artifact]
runpy.run_path(entry, run_name="__main__")
"""

_READY_SOURCE = r"""
import json,os,pathlib,sys
root=pathlib.Path(sys.argv[1])
if os.geteuid()!=0: raise PermissionError("Expected guest transfer owner")
for relative in json.loads(sys.argv[2]):
    path=root.joinpath(relative)
    if root not in path.resolve().parents: raise ValueError("Invalid workspace file")
    if not path.is_file() or path.is_symlink() or path.stat().st_uid!=0: raise ValueError("Invalid guest source")
    path.chmod(0o444)
    parent=path.parent
    while parent!=root:
        parent.chmod(0o755)
        parent=parent.parent
root.chmod(0o755)
data=pathlib.Path(sys.argv[3])
if not data.is_file() or data.is_symlink() or data.stat().st_uid!=0: raise ValueError("Invalid guest feature object")
data.chmod(0o444)
"""


@dataclass(frozen=True, slots=True)
class ObjectGuestResult:
    workspace_version_sha256: str
    environment_sha256: str
    input_sha256: str
    prediction_ref: ObjectRef
    model_ref: ObjectRef | None
    command_wall_ns: int
    console_size_bytes: int
    console_sha256: str
    sdk_stats: dict


async def _bounded_io(fn, *args, **kwargs):
    """Do not let an interrupted thread continue using a closed private spool."""
    task = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


@contextmanager
def _runner_stage(stage, failed=None):
    # Call sites pass only fixed labels. Never format the underlying exception:
    # provider messages may contain paths, tokens, stdout, or dataset content.
    try:
        yield
    except (Exception, asyncio.CancelledError):
        if failed is not None and not failed:
            failed.append(stage)
        logging.getLogger(__name__).warning("Object guest stage interrupted: %s", stage)
        raise


async def _capture(guest, *, command_args, budget):
    from microsandbox.types import Rlimit, RlimitResource

    limits = [Rlimit.cpu(budget.cpu_seconds), Rlimit.nofile(budget.open_files),
              Rlimit(RlimitResource.NPROC,budget.processes,budget.processes),
              Rlimit(RlimitResource.AS,budget.address_space_bytes,budget.address_space_bytes),
              Rlimit(RlimitResource.FSIZE,budget.max_file_bytes,budget.max_file_bytes),
              Rlimit(RlimitResource.CORE,0,0)]
    logs=sha256()
    size=0
    deadline = asyncio.timeout(budget.command_seconds + 1)
    try:
        async with deadline:
            stream=await guest.exec_stream("/usr/local/bin/python3",command_args,
                                          timeout=budget.command_seconds,user="nobody",rlimits=limits,env={})
            async for event in stream:
                if event.event_type == "failed":
                    logging.getLogger(__name__).warning("Guest command rejected: stream_failed")
                    raise RuntimeError("Guest command stream failed")
                if event.event_type == "exited" and event.code is not None:
                    if event.code != 0:
                        logging.getLogger(__name__).warning("Guest command rejected: nonzero_exit code=%s",
                            event.code if type(event.code) is int and -255 <= event.code <= 255 else "unknown")
                        raise ValueError("Object research guest exited unsuccessfully")
                    return size,logs.hexdigest()
                if event.event_type in ("stdout","stderr") and event.data:
                    size+=len(event.data)
                    if size>budget.max_log_bytes:
                        logging.getLogger(__name__).warning("Guest command rejected: console_byte_limit")
                        raise ValueError("Guest console exceeded its independent byte cap")
                    # Persist only a deterministic tagged digest; never publish or score logs.
                    logs.update(event.event_type.encode("ascii") + len(event.data).to_bytes(8,"big") + event.data)
    except TimeoutError:
        if deadline.expired():
            logging.getLogger(__name__).warning("Guest command rejected: command_deadline")
        raise
    logging.getLogger(__name__).warning("Guest command rejected: missing_exit_status")
    raise RuntimeError("Guest command was missing its exit status")


async def run_object_research(provider, store, *, scope: Scope, attempt: UUID, manifest,
                              version_sha256, environment: ResearchEnvironment, dataset_ref: ObjectRef,
                              approved, active, host_ready, reserve_output=None, record_output=None):
    """Execute one lane only after the runner-role resolver and lease checks.

    `approved` revalidates the independently registered immutable plan and
    profile; `active` and `host_ready` must be authoritative worker checks.
    A returned object is not a durable result until fenced publication.
    """
    if type(attempt) is not UUID or not attempt.int or type(scope) is not Scope:
        raise ValueError("Expected a scoped execution attempt")
    if (type(environment) is not ResearchEnvironment or environment.profile != RESOURCE_PROFILE
            or (scope.workspace_id,scope.project_id)!=(environment.workspace_id,environment.project_id)
            or not callable(approved) or not callable(active) or not callable(host_ready)):
        raise PermissionError("An independently approved runner envelope is required")
    if (reserve_output is None) != (record_output is None):
        raise PermissionError("Retention pre-write and exact-version receipts are both required")
    budget=environment.resources
    # This initial loader supports dependency-free or image-pinned Python and
    # one feature object / one artifact. Wider object fanout stays fail-closed.
    if len(environment.datasets)!=1 or budget.max_artifacts>1:
        raise ValueError("This approved loader needs one feature object and at most one model artifact")
    workspace=ExperimentalWorkspace.verify_manifest(manifest,expected_version=version_sha256)
    files=[file for file in workspace.files if file.kind!="test"]
    if any(file.kind!="source" or not file.path.endswith(".py") for file in files):
        raise ValueError("The loader accepts only pinned Python source files")
    data=environment.datasets[0]
    verify_dataset_object(environment,data,dataset_ref)
    timings = {} if os.getenv("RECURSION_LOCAL_NATIVE_TIMING") == "1" else None

    failed = [] if timings is not None else None

    def log_partial_timing(error_type, _error, _traceback):
        if error_type is None or timings is None:
            return
        try:
            logging.getLogger(__name__).warning(
                "Native timing incomplete ns: stage=%s %s",
                failed[0] if failed else "preflight_or_gate",
                " ".join(f"{phase}={duration}" for phase, duration in timings.items()),
            )
        except Exception:
            # Opt-in diagnostics must not replace the original failure.
            pass

    def begin():
        return perf_counter_ns() if timings is not None else 0

    def finish(phase, started):
        if timings is not None:
            timings[phase] = perf_counter_ns() - started

    async def gate():
        if not await asyncio.to_thread(active) or not await asyncio.to_thread(approved):
            raise PermissionError("The object research lease or approval no longer applies")

    with ExitStack() as diagnostics:
        if timings is not None:
            diagnostics.push(log_partial_timing)
        await gate()
        async def image_ready():
            scoped_probe = getattr(type(provider), "object_python_image_ready", None)
            if scoped_probe is not None:
                return await scoped_probe(provider, scope, environment.image_ref)
            return await provider.python_image_ready(environment.image_ref)

        if not await asyncio.to_thread(host_ready,budget) or not await image_ready():
            raise RuntimeError("Approved native resource headroom or pinned image unavailable")
        with ExitStack() as spools:
            source=spools.enter_context(TemporaryFile())
            async with asyncio.timeout(budget.wall_seconds):
                started = begin()
                with _runner_stage("input_copy", failed):
                    await _bounded_io(store.copy_verified,dataset_ref,source,max_bytes=budget.max_dataset_bytes)
                finish("copy", started)
                await gate()
                if not await asyncio.to_thread(host_ready,budget):
                    raise RuntimeError("Native resource headroom changed before launch")
                try:
                    started = begin()
                    with _runner_stage("guest_launch", failed):
                        scoped_launch = getattr(type(provider), "create_object_guest", None)
                        if scoped_launch is not None:
                            guest = await scoped_launch(provider, attempt, scope=scope, image_ref=environment.image_ref,
                                                        budget=budget)
                        else:
                            guest=await provider._create(attempt,image_ref=environment.image_ref,budget=budget)
                    finish("launch", started)
                    started = begin()
                    with _runner_stage("input_staging", failed):
                        await prepare_guest_transfer(guest)
                        await guest.fs.mkdir(_SOURCE)
                        directories=set()
                        for file in sorted(files,key=lambda item:item.path):
                            segments=file.path.split("/")[:-1]
                            for level in range(1,len(segments)+1):
                                subpath="/".join(segments[:level])
                                if subpath not in directories:
                                    await guest.fs.mkdir(_SOURCE+"/"+subpath)
                                    directories.add(subpath)
                            await guest.fs.write(_SOURCE+"/"+file.path,file.content.encode("utf-8"))
                        await stage_verified_file(await guest.fs.write_stream(_DATA),source,
                            expected=FileReceipt(dataset_ref.sha256,dataset_ref.size_bytes),max_bytes=budget.max_dataset_bytes)
                        prepared=await guest.exec("/usr/local/bin/python3",
                            ["-I","-B","-c",_READY_SOURCE,_SOURCE,json.dumps([f.path for f in files]),_DATA],user="root",timeout=4)
                        if prepared.exit_code or prepared.stderr_bytes or prepared.stdout_bytes:
                            raise RuntimeError("Guest source isolation setup failed")
                    finish("stage", started)
                    await gate()
                    start=monotonic_ns()
                    with _runner_stage("guest_command", failed):
                        size,log_digest=await _capture(guest,command_args=["-I","-B","-c",_RUN,
                            _SOURCE,_SOURCE+"/"+workspace.entrypoint,_DATA,PREDICTIONS_PATH,ARTIFACT_PATH],budget=budget)
                    elapsed=monotonic_ns()-start
                    if timings is not None:
                        timings["command"] = elapsed
                    started = begin()
                    with _runner_stage("output_sealing", failed):
                        outputs={}
                        for name in await seal_guest_outputs(guest,budget):
                            receipt,spool=await spool_sealed_guest_output(guest,name,budget)
                            outputs[name]=receipt,spools.enter_context(spool)
                    finish("spool", started)
                    try:
                        async with asyncio.timeout(1):
                            metrics=await guest.metrics()
                        telemetry={name:value for name in ("vcpu_time_ns","memory_bytes","upper_used_bytes")
                                   if type(value:=getattr(metrics,name,None)) is int and value>0}
                    except Exception:
                        telemetry={}
                finally:
                    started = begin()
                    with _runner_stage("guest_cleanup", failed):
                        await provider.destroy(attempt)
                    finish("destroy", started)
                started = begin()
                with _runner_stage("output_retention", failed):
                    refs={}
                    for name,(receipt,spool) in outputs.items():
                        await gate()
                        channel = "predictions" if name == "predictions.json" else "models"
                        if reserve_output is not None and await _bounded_io(
                                reserve_output, attempt=attempt, channel=channel, receipt=receipt) is not True:
                            raise PermissionError("No active storage reservation for this result")
                        # Shield the put plus version recording together. Otherwise cancellation
                        # after a successful put could lose the only exact version identifier.
                        def publish():
                            ref = retain_sealed_file(store, spool, scope=scope, attempt=attempt,
                                                     channel="predictions" if channel=="predictions" else "model",
                                                     receipt=receipt)
                            if record_output is not None and record_output(
                                    attempt=attempt, channel=channel, ref=ref) is not True:
                                raise PermissionError("The exact stored version could not be pinned")
                            return ref
                        refs[name] = await _bounded_io(publish)
                finish("publish", started)
                await gate()
    if timings is not None:
        logging.getLogger(__name__).warning(
            "Native timing ns: copy=%d launch=%d stage=%d command=%d spool=%d destroy=%d publish=%d",
            *(timings[phase] for phase in ("copy", "launch", "stage", "command", "spool", "destroy", "publish")),
        )
    return ObjectGuestResult(version_sha256,environment.environment_sha256,
        fingerprint({"schema":"object-research-input-v1","datasets":[data.canonical()]}),
        refs["predictions.json"],refs.get("model.bin"),elapsed,size,log_digest,telemetry)

