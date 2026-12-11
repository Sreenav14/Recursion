"""Advance a fixed fixture lease and publish a receipt only after cleanup."""

import asyncio
import logging

from .sandbox import SandboxProvider


logger = logging.getLogger(__name__)


async def process_lease(store, provider: SandboxProvider, lease):
    if lease.recovering:
        await provider.destroy(lease.id)
        return store.finish(lease, error="worker_interrupted")

    receipt = None
    error = None
    operation = None
    try:
        if store.active(lease):
            operation = asyncio.create_task(provider.run_fixture(lease.id))
            while not operation.done() and store.active(lease):
                await asyncio.wait({operation}, timeout=0.5)
            if operation.done():
                result = operation.result()
                if result.exit_code == 0:
                    receipt = result.serialize()
                else:
                    error = "runtime_failure"
    except TimeoutError:
        error = "deadline_exceeded"
    except Exception:
        logger.warning("Trusted sandbox fixture %s failed", lease.id, exc_info=True)
        error = "runtime_failure"
    finally:
        if operation is not None and not operation.done():
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)
        # Destroy the entire guest even after a command timeout or cancellation.
        # Cleanup failure leaves the slot reserved for durable reconciliation.
        await provider.destroy(lease.id)
    return store.finish(lease, receipt=receipt, error=error or ("worker_interrupted" if receipt is None else None))
