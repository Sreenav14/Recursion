"""Persistence contract for replay-safe specialist execution."""

from typing import Protocol
from uuid import UUID

from .contracts import ResearchScope, SpecialistFinding, TaskSpec


class TaskUnavailable(RuntimeError):
    """The task needs reconciliation or the campaign cannot dispatch it."""


class ResearchTaskStore(Protocol):
    def load_tasks(self, scope: ResearchScope, run_id: UUID) -> list[TaskSpec]: ...

    def register_tasks(self, scope: ResearchScope, run_id: UUID, tasks: list[TaskSpec]) -> None: ...

    def claim_task(self, task: TaskSpec) -> SpecialistFinding | None: ...

    def complete_task(self, task: TaskSpec, finding: SpecialistFinding) -> None: ...
