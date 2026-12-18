"""Opt-in supervisor and operator commands for the local fixed sandbox fixture."""

import argparse
import asyncio
from contextlib import ExitStack, contextmanager
import ctypes
from datetime import datetime
import errno
import logging
import os
from pathlib import Path
import shutil
from time import monotonic
from uuid import UUID, uuid4

from research.experiments.microsandbox_local import MicrosandboxLocal
from research.experiments.sandbox_worker import process_lease
from research.persistence.sandbox_fixtures import SandboxFixtures


@contextmanager
def attempt_lock(home, attempt):
    import msvcrt

    locks = home.parent / "locks"
    locks.mkdir(exist_ok=True)
    # Never unlink a lock file that another worker could have opened already.
    with (locks / f"{attempt.hex}.lock").open("a+b") as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield


def resources_available(home, *, budget=None):
    # MEMORYSTATUSEX starts with two DWORDs followed by seven DWORDLONG values.
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD),
                    ("physical", ctypes.c_uint64), ("available", ctypes.c_uint64),
                    ("remaining", ctypes.c_uint64 * 5)]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    memory_floor, disk_floor = 768 * 1024**2, 1024**3
    if budget is not None:
        from research.experiments.research_environment import ResearchResourceBudget

        if type(budget) is not ResearchResourceBudget:
            return False
        memory_floor += budget.memory_bytes
        disk_floor += budget.overlay_bytes
    return bool(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
                and status.available >= memory_floor and shutil.disk_usage(home).free >= disk_floor)


class SlotBusy(Exception):
    pass


@contextmanager
def native_slot(home, number):
    import msvcrt

    locks = home.parent / "locks"
    locks.mkdir(exist_ok=True)
    with (locks / f"native-slot-{number}.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise SlotBusy from None
            raise
        yield


def claim_native_slot(home, slots, *, exclusive=False):
    """A restricted comparison needs all physical slots; fixtures need one."""
    if exclusive:
        stack = ExitStack()
        try:
            for index in range(4):
                stack.enter_context(native_slot(home, index))
        except SlotBusy:
            stack.close()
            return None
        except BaseException:
            stack.close()
            raise
        return stack
    for index in range(slots):
        stack = ExitStack()
        try:
            stack.enter_context(native_slot(home, index))
        except SlotBusy:
            stack.close()
            continue
        return stack
    return None


class NativeReadiness:
    """Publish transitions immediately; renew an unchanged positive after 5s."""

    def __init__(self, store, *, now=monotonic):
        self.store = store
        self.now = now
        self.last = None
        self.last_write = float("-inf")
        self.last_attempt = (None, float("-inf"))

    async def publish(self, ready):
        now = self.now()
        if ready == self.last and (not ready or now - self.last_write < 5):
            return True
        attempted, attempted_at = self.last_attempt
        if self.last is None and ready == attempted and now - attempted_at < 5:
            return False
        self.last_attempt = (ready, now)
        # On uncertain writes, preserve no in-memory claim of readiness.
        prior = self.last
        self.last = None
        try:
            written = await asyncio.to_thread(self.store.record_readiness, evaluating=False, ready=ready)
        except Exception:
            logging.warning("Restricted native readiness could not be recorded")
            return False
        if written is not True:
            # A missing migration/offline backend must not produce a claim.
            return False
        self.last = ready
        self.last_write = now
        if prior != ready:
            logging.info("Restricted native readiness: %s", "ready" if ready else "not ready")
        return True


def windows_hypervisor_accessible():
    """Bounded, read-only capability gate; never creates a WHP partition."""
    if os.name != "nt":
        return False
    try:
        query = ctypes.WinDLL("WinHvPlatform.dll").WHvGetCapability
        query.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
        query.restype = ctypes.c_long
        capability, written = ctypes.c_uint64(), ctypes.c_uint32()
        result = query(0, ctypes.byref(capability), ctypes.sizeof(capability), ctypes.byref(written))
        return result == 0 and written.value >= 4 and capability.value & 0xFFFFFFFF == 1
    except (AttributeError, OSError):
        return False


async def run_workspace_check_cleanup_once(transport, provider, owner):
    """Only destroy a fenced abandoned diagnostic guest; do not launch or retry work."""
    if not hasattr(type(transport), "claim_workspace_check_cleanup"):
        return False
    from research.experiments.workspace_guest_checks import workspace_check_attempt

    cleanup = await asyncio.to_thread(transport.claim_workspace_check_cleanup, owner)
    if cleanup is None:
        return False
    if type(cleanup) is not dict or set(cleanup) != {"id", "fence"}:
        raise PermissionError("Unexpected workspace cleanup claim")
    job, fence = UUID(cleanup["id"]), cleanup["fence"]
    if type(fence) is not int or fence < 1 or not job.int:
        raise ValueError("Invalid workspace cleanup fence")
    if await asyncio.to_thread(transport.workspace_check_cleanup_active, job, owner, fence) is not True:
        return True
    destroyed = False
    try:
        await provider.destroy(workspace_check_attempt(transport.scope, job))
        destroyed = True
    except Exception:
        logging.warning("Abandoned workspace guest teardown could not be verified for %s", job)
    await asyncio.to_thread(transport.finish_workspace_check_cleanup, job, owner, fence, destroyed=destroyed)
    return True


async def run_workspace_check_once(transport, provider, home, owner, *, image_ref, readiness=None, object_readiness=None):
    """Consume one queued diagnostics check while the caller holds native slots."""
    from research.experiments.restricted_worker import LEASE_SECONDS
    from research.experiments.workspace_guest_checks import work_workspace_check_claim

    if not callable(getattr(provider, "_approved_image", None)):
        # The existing catalog path uses PullPolicy.NEVER, unlike the older
        # manually configured fallback. Workspace checks must not pull.
        return False
    if not image_ref or await provider.object_python_image_ready(transport.scope, image_ref) is not True:
        return False
    claim = await asyncio.to_thread(transport.claim_workspace_check, owner, image_ref=image_ref,
                                    lease_seconds=LEASE_SECONDS)
    if claim is None:
        return False
    for reporter in (readiness, object_readiness):
        if reporter is not None and not await reporter.publish(False):
            await asyncio.to_thread(transport.finish_workspace_check, UUID(claim["id"]), owner, claim["fence"],
                                    error="runtime_readiness_unconfirmed")
            return True
    await work_workspace_check_claim(transport, provider, owner=owner, claim=claim, image_ref=image_ref,
                                     host_ready=lambda budget: resources_available(home, budget=budget))
    return True


async def run_restricted_once(store, provider, home, owner, runtime_idle, *, readiness=None, numeric=None,
                              objects=None, object_store=None, object_readiness=None, object_image_ref=None,
                              object_only=False, workspace_checks=None):
    from research.experiments.restricted_candidate import RestrictedCandidateApproval
    from research.experiments.restricted_worker import LEASE_SECONDS, process_restricted_claim

    if object_only and (store is not objects or object_store is None or object_readiness is None
                        or object_image_ref is None or readiness is not None or numeric is not None):
        raise ValueError("Python-only dispatch requires a scoped object transport and an approved image")
    # Supervisor holds all native slots. Cleanup-only claims may run even when a stale
    # guest makes the ordinary idle check fail; no guest starts or gets retried here.
    if hasattr(type(store), "claim_execution_cleanup"):
        cleanup = await asyncio.to_thread(store.claim_execution_cleanup, owner)
        if cleanup is not None:
            for reporter in (readiness, object_readiness):
                if reporter is not None:
                    await reporter.publish(False)
            approval = RestrictedCandidateApproval(
                store.scope, UUID(cleanup["plan_id"]), UUID(cleanup["comparison_id"]),
                "", "", (), "", "", "", cleanup.get("execution_profile", "integer-decision-v1"),
            )
            job = UUID(cleanup["id"])
            fence = cleanup["fence"]
            verified = True
            for lane in ("baseline", "candidate"):
                if not await asyncio.to_thread(store.execution_cleanup_active, job, owner, fence):
                    return True
                try:
                    await provider.destroy(approval.attempt_id(lane))
                except Exception:
                    verified = False
                    logging.warning("Abandoned comparison teardown still unverified for %s", job)
            await asyncio.to_thread(store.finish_execution_cleanup, job, owner, fence, destroyed=verified)
            return True

    if workspace_checks is not None:
        if workspace_checks.scope != store.scope:
            raise PermissionError("Workspace check scope differs from the native worker")
        if await run_workspace_check_cleanup_once(workspace_checks, provider, owner):
            for reporter in (readiness, object_readiness):
                if reporter is not None:
                    await reporter.publish(False)
            return True

    if hasattr(type(store), "native_busy") and await asyncio.to_thread(store.native_busy):
        for reporter in (readiness, object_readiness):
            if reporter is not None:
                await reporter.publish(False)
        return False

    # Do not claim while a trial, another supervisor, or a stale guest is present.
    if not resources_available(home) or not await runtime_idle():
        if object_readiness is not None:
            await object_readiness.publish(False)
        if readiness is not None:
            await readiness.publish(False)
        return False
    if readiness is not None and not await readiness.publish(True):
        return False
    transport, operation_factory = store, None
    claim = None if object_only else await asyncio.to_thread(store.claim_execution, owner, lease_seconds=LEASE_SECONDS)
    if claim is None and numeric is not None:
        claim = await asyncio.to_thread(numeric.claim_execution, owner, lease_seconds=LEASE_SECONDS)
        if claim is not None:
            transport = numeric
    v2_ready = False
    if object_readiness is not None:
        if claim is None:
            # Object readiness is distinct from v1 and does not grant any storage access.
            storage_ok = await asyncio.to_thread(object_store.service_ready)
            image_ref = object_image_ref or os.environ.get("RECURSION_RESTRICTED_PYTHON_IMAGE")
            if object_image_ref is not None:
                image_ok = await provider.object_python_image_ready(objects.scope, object_image_ref)
            else:
                image_ok = bool(image_ref and await provider.python_image_ready(image_ref))
            ready = storage_ok and image_ok
            v2_ready = await object_readiness.publish(ready) and ready
        else:
            await object_readiness.publish(False)
    if claim is None and workspace_checks is not None and v2_ready:
        # The same bounded queue runs workspace-only checks before the measured
        # lane. No protected inputs are available to a development check.
        if await run_workspace_check_once(workspace_checks, provider, home, owner,
                                          image_ref=object_image_ref or os.environ.get("RECURSION_RESTRICTED_PYTHON_IMAGE"),
                                          readiness=readiness, object_readiness=object_readiness):
            return True
    if claim is None and objects is not None and object_store is not None and v2_ready:
        claim = await asyncio.to_thread(objects.claim_execution, owner, lease_seconds=LEASE_SECONDS)
        if claim is not None:
            transport = objects
    if claim is None:
        if workspace_checks is not None and not v2_ready:
            return await run_workspace_check_once(workspace_checks, provider, home, owner,
                                                  image_ref=object_image_ref or os.environ.get("RECURSION_RESTRICTED_PYTHON_IMAGE"),
                                                  readiness=readiness, object_readiness=object_readiness)
        return False
    if readiness is not None and not await readiness.publish(False):
        # A claim by itself has not booted anything. Do not start until the
        # shared view can show that this worker is occupied.
        finish = transport.handoff_results if transport is objects else transport.finish_execution
        await asyncio.to_thread(finish, UUID(claim["id"]), owner, claim["fence"],
                                error="runtime_readiness_unconfirmed")
        return False
    if transport is objects:
        from workers.execution.object_research import work_object_execution

        if not await object_readiness.publish(False):
            await asyncio.to_thread(objects.handoff_results, UUID(claim["id"]), owner, claim["fence"],
                                    error="runtime_readiness_unconfirmed")
            return False
        from research.persistence.research_object_retention import ObjectRetentionMetadata

        await work_object_execution(objects, provider, object_store, owner=owner, claim=claim,
                                    retention=ObjectRetentionMetadata(objects._connect, objects.scope),
                                    host_ready=lambda budget: resources_available(home, budget=budget))
        return True
    approval = RestrictedCandidateApproval(
        scope=store.scope,
        plan_id=UUID(claim["plan_id"]),
        evaluation_id=UUID(claim["comparison_id"]),
        baseline_version=claim["baseline_version"],
        candidate_version=claim["candidate_version"],
        feature_names=tuple(claim.get("feature_names", ())),
        input_sha256=claim["input_sha256"],
        runtime_version=claim["runtime_version"],
        image_digest=claim["image_digest"],
        execution_profile=claim.get("execution_profile", "integer-decision-v1"),
    )
    if transport is numeric:
        from research.experiments.research_environment import ResearchEnvironment
        from research.experiments.restricted_candidate import RestrictedCandidateReceipts
        from research.experiments.restricted_worker import ResourceUnavailable

        async def operation_factory(is_active):
            environment = ResearchEnvironment.verify_provenance(
                claim["environment"], expected_sha256=claim["environment_sha256"],
                workspace_id=store.scope.workspace_id, project_id=store.scope.project_id,
            )
            receipts = {}
            for lane in ("baseline", "candidate"):
                if not await asyncio.to_thread(is_active):
                    raise PermissionError("Numeric comparison lease is no longer active")
                if not resources_available(home):
                    raise ResourceUnavailable
                receipt = await provider.run_research_workspace(
                    approval.attempt_id(lane), manifest=claim[lane], expected_version=claim[f"{lane}_version"],
                    environment=environment, approved_profile=claim[f"{lane}_profile"], input_bytes=claim["public_input"],
                    dataset_id=UUID(claim["dataset_id"]), version_id=UUID(claim["dataset_version_id"]),
                    schema_sha256=claim["input_schema_sha256"],
                )
                if receipt.exit_code or receipt.stderr.text:
                    raise ValueError("Numeric guest did not finish cleanly")
                receipts[lane] = receipt
            return RestrictedCandidateReceipts(**receipts)

    await process_restricted_claim(
        transport, provider, owner=owner, job_id=UUID(claim["id"]), fence=claim["fence"],
        deadline=datetime.fromisoformat(claim["deadline"]), approval=approval,
        baseline=claim["baseline"], candidate=claim["candidate"], rows=claim.get("rows"), operation_factory=operation_factory,
        resources_available=lambda: resources_available(home),
        recovering=claim.get("recovering", False),
        python_image_ref=os.getenv("RECURSION_RESTRICTED_PYTHON_IMAGE"),
    )
    return True


async def supervise(store, provider, home, slots, *, restricted=None, runtime_idle=None, numeric=None,
                    objects=None, object_store=None, workspace_checks=None):
    if workspace_checks is not None and restricted is None:
        raise ValueError("Workspace checks require scoped native discovery")
    if restricted is not None and runtime_idle is None:
        raise ValueError("Restricted execution requires a runtime idle check")
    owner = f"recursion-native-{uuid4()}"

    async def execute(lease):
        try:
            with attempt_lock(home, lease.id):
                await process_lease(store, provider, lease)
        except Exception:
            logging.exception("Sandbox attempt %s did not settle; its lease remains recoverable", lease.id)

    active = set()
    readiness = NativeReadiness(restricted) if restricted is not None else None
    object_readiness = None
    if objects is not None:
        from types import SimpleNamespace

        from research.experiments.microsandbox_local import _VERSION
        from research.experiments.python_workspace import validate_python_image

        image_digest = validate_python_image(os.environ["RECURSION_RESTRICTED_PYTHON_IMAGE"])
        object_readiness = NativeReadiness(SimpleNamespace(record_readiness=lambda **kwargs:
            objects.record_object_readiness(runtime_version=_VERSION, image_digest=image_digest, **kwargs)))
    try:
        async with asyncio.TaskGroup() as tasks:
            while True:
                if restricted is not None and not active:
                    token = claim_native_slot(home, slots, exclusive=True)
                    if token is not None:
                        with token:
                            if await run_restricted_once(restricted, provider, home, owner, runtime_idle,
                                readiness=readiness, numeric=numeric, objects=objects, object_store=object_store,
                                object_readiness=object_readiness, workspace_checks=workspace_checks):
                                continue
                    else:
                        await readiness.publish(False)
                        if object_readiness is not None:
                            await object_readiness.publish(False)
                if len(active) < slots:
                    token = claim_native_slot(home, slots)
                    if token is not None:
                        try:
                            lease = store.claim(slots, resources_available=resources_available(home))
                            if lease is not None:
                                if readiness is not None:
                                    await readiness.publish(False)
                                if object_readiness is not None:
                                    await object_readiness.publish(False)
                                task = tasks.create_task(execute(lease))
                                active.add(task)
                                task.add_done_callback(active.discard)
                                task.add_done_callback(lambda _, slot=token: slot.close())
                                token = None
                        finally:
                            if token is not None:
                                token.close()
                await asyncio.sleep(1)
    finally:
        if object_readiness is not None:
            await object_readiness.publish(False)
        if readiness is not None:
            await readiness.publish(False)


def main():
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--retain-fixture-artifact", action="store_true")
    serve.add_argument("--restricted-workspace", type=UUID)
    serve.add_argument("--restricted-project", type=UUID)
    enqueue = commands.add_parser("enqueue")
    for argument in ("workspace", "project", "plan", "attempt"):
        enqueue.add_argument(argument, type=UUID)
    commands.add_parser("cancel").add_argument("attempt", type=UUID)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("The provisional local sandbox is native Windows only")
    def local_connect(setting):
        dsn = os.environ.get(setting)
        if not dsn:
            parser.error(f"Configure {setting} explicitly before starting the worker")
        settings = conninfo_to_dict(dsn)
        if (set(settings) - {"host", "port", "dbname", "user", "password", "sslmode"}
                or (settings.get("host"), settings.get("port"), settings.get("dbname")) != ("127.0.0.1", "15432", "recursion")
                or not settings.get("user")):
            parser.error("Use an explicit local development connection to 127.0.0.1:15432/recursion")
        return lambda: psycopg.connect(dsn, hostaddr="127.0.0.1", connect_timeout=3,
                                       options="-c statement_timeout=3000")

    store = SandboxFixtures(local_connect("RECURSION_LOCAL_SANDBOX_DSN"))
    if args.command == "enqueue":
        store.enqueue(args.workspace, args.project, args.plan, args.attempt)
    elif args.command == "cancel":
        print("Cancellation requested" if store.cancel(args.attempt) else "No active attempt")
    else:
        home = Path(__file__).resolve().parents[2] / ".local" / "microsandbox-0.8.4-trial" / "home"
        home.mkdir(parents=True, exist_ok=True)
        os.environ["MSB_HOME"] = str(home)
        slots = int(os.getenv("RECURSION_LOCAL_SANDBOX_SLOTS", "1"))
        if not 1 <= slots <= 4:
            parser.error("RECURSION_LOCAL_SANDBOX_SLOTS must be between 1 and 4")
        artifact_store = None
        if args.retain_fixture_artifact:
            from research.api.bootstrap import build_s3_client
            from research.api.object_storage import MinioObjectStorage
            from research.api.settings import load_settings, merge_environment

            settings = load_settings(merge_environment())
            storage = settings.storage
            if (settings.compose_project != "recursion-dev" or storage.port != 19000 or
                    not storage.ranking_access_key or not storage.ranking_secret_key or
                    storage.ranking_access_key == storage.root_access_key):
                parser.error("Use the scoped recursion-dev artifact credentials and canonical MinIO port")
            artifact_store = MinioObjectStorage(build_s3_client(
                "http://127.0.0.1:19000", storage.ranking_access_key, storage.ranking_secret_key,
                read_timeout=3, max_attempts=1,
            ))
        restricted = None
        runtime_idle = None
        if (args.restricted_workspace is None) != (args.restricted_project is None):
            parser.error("Restricted execution needs an explicit workspace and project")
        if args.restricted_workspace is not None:
            from microsandbox import Sandbox

            from research.kernel import Scope
            from research.persistence.restricted_transport import RestrictedTransport

            restricted = RestrictedTransport(
                local_connect("RECURSION_RESTRICTED_EXECUTION_DSN"),
                Scope.parse(args.restricted_workspace, args.restricted_project),
            )

            capability = (False, float("-inf"))

            async def runtime_idle():
                nonlocal capability
                try:
                    now = monotonic()
                    if now - capability[1] >= 5:
                        capability = (windows_hypervisor_accessible(), now)
                    if not capability[0]:
                        return False
                    return not (await asyncio.wait_for(Sandbox.list(), timeout=5)).sandboxes
                except Exception:
                    # A runtime that cannot establish idle status must not claim.
                    return False

        image_ref = os.getenv("RECURSION_RESTRICTED_PYTHON_IMAGE") if restricted is not None else None
        numeric = None
        if restricted is not None and image_ref and os.getenv("RECURSION_ENABLE_NUMERIC_RESEARCH") == "1":
            from research.persistence.numeric_execution import NumericTransport

            numeric = NumericTransport(local_connect("RECURSION_RESTRICTED_EXECUTION_DSN"), restricted.scope)
        objects = object_store = None
        if os.getenv("RECURSION_ENABLE_OBJECT_RESEARCH") == "1":
            from urllib.parse import urlsplit

            from research.api.bootstrap import build_s3_client
            from research.api.object_storage import MinioObjectStorage
            from research.persistence.object_result_transport import ObjectResultTransport

            if restricted is None or not image_ref:
                parser.error("Object research requires explicit restricted scope and a pinned Python image")
            object_endpoint = os.getenv("RECURSION_OBJECT_RUNNER_S3_ENDPOINT", "")
            origin = urlsplit(object_endpoint)
            if (not origin.hostname or origin.username is not None or origin.password is not None
                    or origin.path not in ("", "/") or origin.query or origin.fragment
                    or (origin.scheme != "https" and not (origin.scheme == "http" and origin.hostname == "127.0.0.1"
                                                           and origin.port is not None))):
                parser.error("Object research requires HTTPS or explicit loopback storage")
            access = os.getenv("RECURSION_OBJECT_RUNNER_S3_ACCESS_KEY")
            secret = os.getenv("RECURSION_OBJECT_RUNNER_S3_SECRET_KEY")
            root_keys = {os.getenv("MINIO_ROOT_USER"), os.getenv("RECURSION_MINIO_ROOT_USER"),
                         os.getenv("RECURSION_MINIO_ROOT_ACCESS_KEY")}
            if not access or not secret or access in root_keys:
                parser.error("Configure a non-root, scoped object runner principal")
            object_store = MinioObjectStorage(build_s3_client(object_endpoint, access, secret,
                                                               read_timeout=4, max_attempts=1))
            objects = ObjectResultTransport(local_connect("RECURSION_RESTRICTED_EXECUTION_DSN"), restricted.scope)
        asyncio.run(supervise(store, MicrosandboxLocal(artifact_store, python_image_ref=image_ref), home, slots,
                              restricted=restricted, runtime_idle=runtime_idle, numeric=numeric,
                              objects=objects, object_store=object_store))


if __name__ == "__main__":
    main()
