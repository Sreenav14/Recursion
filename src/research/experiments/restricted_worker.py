"""Run a fenced restricted comparison without releasing unverified guest state."""

import asyncio
from datetime import datetime, timezone
import logging

from .restricted_candidate import RestrictedCandidateApproval, dispatch_restricted_candidate


logger = logging.getLogger(__name__)
LEASE_SECONDS = 600
POLL_SECONDS = 0.5


class ResourceUnavailable(RuntimeError):
    pass


class RestrictedCleanupIncomplete(RuntimeError):
    pass


class _GuardedProvider:
    def __init__(self, provider, resources_available):
        self._provider = provider
        self._resources_available = resources_available

    async def run_restricted_workspace(self, *args, **kwargs):
        if not self._resources_available():
            raise ResourceUnavailable
        return await self._provider.run_restricted_workspace(*args, **kwargs)

    async def run_python_workspace(self, *args, **kwargs):
        if not self._resources_available():
            raise ResourceUnavailable
        return await self._provider.run_python_workspace(*args, **kwargs)


def _failure_code(error):
    """Retain a stable diagnosis, never SDK messages, command text or host paths."""
    if isinstance(error, ResourceUnavailable):
        return "resources_unavailable"
    if isinstance(error, TimeoutError):
        return "deadline_exceeded"
    current = error
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        # The SDK embeds OSError 5 in some native WHP error strings.
        if getattr(current, "winerror", None) == 5 or "os error 5" in str(current).lower():
            return "windows_access_denied"
        current = current.__cause__ or current.__context__
    if isinstance(error, ValueError):
        return "comparison_rejected"
    return "runtime_failure"


async def process_restricted_claim(
    store, provider, *, owner, job_id, fence, deadline, approval: RestrictedCandidateApproval,
    baseline, candidate, rows, resources_available, recovering=False, python_image_ref=None, operation_factory=None,
    finish_result=None,
):
    """Consume one claimed transport job, with guest teardown before settlement.

    The transport API atomically checks scope, cancellation, and fencing at
    settlement; owner, claim metadata and feature-only inputs are trusted DB
    outputs, not request payloads.
    """
    def is_active(_approval=approval):
        return (datetime.now(timezone.utc) < deadline and
                store.execution_active(job_id, owner, fence))

    operation = None
    receipts = None
    error = None
    interrupted = None
    try:
        if recovering:
            error = "worker_interrupted"
        elif not is_active():
            error = "deadline_exceeded" if datetime.now(timezone.utc) >= deadline else "worker_interrupted"
        else:
            guarded = _GuardedProvider(provider, resources_available)
            operation = asyncio.create_task(operation_factory(is_active) if operation_factory else dispatch_restricted_candidate(
                approval=approval, baseline=baseline, candidate=candidate, rows=rows,
                provider=guarded, is_active=is_active, python_image_ref=python_image_ref,
            ))
            while not operation.done():
                await asyncio.wait({operation}, timeout=POLL_SECONDS)
                if not operation.done() and not await asyncio.to_thread(is_active):
                    break
            if operation.done() and is_active():
                result = operation.result()
                receipts = (result if finish_result is not None else
                            {"baseline": result.baseline.serialize(), "candidate": result.candidate.serialize()})
            if receipts is None:
                error = "deadline_exceeded" if datetime.now(timezone.utc) >= deadline else "worker_interrupted"
    except asyncio.CancelledError as exc:
        interrupted = exc
    except Exception as exc:
        error = _failure_code(exc)
        logger.warning("Restricted execution %s did not yield a receipt: %s", job_id, error)
    finally:
        if operation is not None:
            if not operation.done():
                operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)
        cleanup_failed = False
        for lane in ("baseline", "candidate"):
            try:
                await provider.destroy(approval.attempt_id(lane))
            except Exception:
                cleanup_failed = True
                logger.error("Restricted execution %s cleanup was not verified for %s", job_id, lane)
        if cleanup_failed:
            # Do not release the job as complete or record a score.
            raise RestrictedCleanupIncomplete("Restricted guest teardown could not be verified") from None
    if interrupted is not None:
        raise interrupted
    if finish_result is not None:
        return finish_result(receipts, error)
    return store.finish_execution(job_id, owner, fence, receipts=receipts, error=error)
