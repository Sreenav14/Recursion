"""Shared holdout consumption registry (in-memory boundary).

Mirrors vault.holdout_consumptions (migration 0007): a holdout digest may
be consumed at most once per workspace — the table enforces it with
UNIQUE (workspace_id, holdout_sha256). A registry is a thin view over an
injected store, so two service instances sharing one store cannot consume
the same holdout twice (the failure mode of the per-instance boolean this
replaces). The PostgreSQL table is the durable store behind the same
interface; wiring it is a live integration gate, not faked here.
"""

import re
import threading
from uuid import UUID

from .benchmark import BenchmarkInputs

_DIGEST_SHAPE = re.compile(r"^[0-9a-f]{64}$")


def canonical_digest(digest: str) -> str:
    """The one canonical form of a holdout digest: lowercase hex SHA-256."""
    if not isinstance(digest, str):
        raise ValueError("holdout digest must be a SHA-256 hex string")
    canonical = digest.strip().lower()
    if not _DIGEST_SHAPE.match(canonical):
        raise ValueError("holdout digest must be a SHA-256 hex digest")
    return canonical


def _key(workspace_id: UUID, digest: str) -> tuple[UUID, str]:
    if not isinstance(workspace_id, UUID):
        raise ValueError("workspace_id must be a UUID")
    return (workspace_id, canonical_digest(digest))


class HoldoutStore:
    """The consumed set: one entry per (workspace_id, holdout_sha256)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._consumed: set[tuple[UUID, str]] = set()

    def add_if_absent(self, workspace_id: UUID, digest: str) -> bool:
        key = _key(workspace_id, digest)
        with self._lock:
            if key in self._consumed:
                return False
            self._consumed.add(key)
            return True

    def contains(self, workspace_id: UUID, digest: str) -> bool:
        key = _key(workspace_id, digest)
        with self._lock:
            return key in self._consumed


class HoldoutRegistry:
    """Consumed-once access to a shared HoldoutStore."""

    def __init__(self, store: HoldoutStore | None = None) -> None:
        self._store = store if store is not None else HoldoutStore()

    def consume(self, workspace_id: UUID, digest: str) -> bool:
        """Record the consumption; True exactly once per (workspace, digest)."""
        return self._store.add_if_absent(workspace_id, digest)

    def consumed(self, workspace_id: UUID, digest: str) -> bool:
        return self._store.contains(workspace_id, digest)


class InMemoryHoldouts:
    """Keep confirmation inputs behind a scoped evaluator-facing store."""

    def __init__(self, registry: HoldoutRegistry):
        self._registry = registry
        self._splits: dict[tuple[UUID, UUID, UUID], BenchmarkInputs] = {}

    def register(self, workspace_id: UUID, project_id: UUID, split_id: UUID,
                 inputs: BenchmarkInputs) -> None:
        self._splits[workspace_id, project_id, split_id] = inputs

    def open_once(self, workspace_id: UUID, project_id: UUID, split_id: UUID) -> BenchmarkInputs | None:
        inputs = self._splits[workspace_id, project_id, split_id]
        if not self._registry.consume(workspace_id, inputs.exposure_digest):
            return None
        return inputs
