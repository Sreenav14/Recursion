"""In-memory ResearchTaskStore with the same claim semantics as the Postgres adapter.

This is the local, testable store for M3: it mirrors migrations/versions/0005
(task statuses pending/running/succeeded, immutable accepted specs and completed
results) without needing a database. PostgresResearchTasks remains the durable
implementation; its live behaviour is an integration gate.
"""

import threading
from uuid import UUID

from .contracts import ResearchScope, SpecialistFinding, TaskSpec
from .store import TaskUnavailable


class InMemoryResearchTasks:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._plans: dict[tuple, list[TaskSpec]] = {}
        # (scope key, task id) -> [status, finding]; status mirrors ar.tasks.
        self._states: dict[tuple, list] = {}

    @staticmethod
    def _run_key(scope: ResearchScope, run_id: UUID) -> tuple:
        return (scope.workspace_id, scope.project_id, scope.campaign_id, run_id)

    @staticmethod
    def _task_key(task: TaskSpec) -> tuple:
        scope = task.scope
        return (scope.workspace_id, scope.project_id, scope.campaign_id, task.id)

    def load_tasks(self, scope: ResearchScope, run_id: UUID) -> list[TaskSpec]:
        with self._lock:
            return list(self._plans.get(self._run_key(scope, run_id), []))

    def register_tasks(self, scope: ResearchScope, run_id: UUID, tasks: list[TaskSpec]) -> None:
        if len(tasks) > 3 or any(task.scope != scope for task in tasks):
            raise ValueError("invalid specialist plan scope or size")
        if not tasks:
            return
        with self._lock:
            key = self._run_key(scope, run_id)
            existing = self._plans.get(key)
            if existing is not None:
                if existing != tasks:
                    raise ValueError("research run already has a different accepted plan")
                return
            self._plans[key] = list(tasks)
            for task in tasks:
                self._states[self._task_key(task)] = ["pending", None]

    def claim_task(self, task: TaskSpec) -> SpecialistFinding | None:
        with self._lock:
            state = self._states.get(self._task_key(task))
            registered = self._registered(task)
            if state is None or registered is None or registered != task:
                raise TaskUnavailable("specialist task is not registered for this run")
            status, finding = state
            if status == "pending":
                state[0] = "running"
                return None
            if status == "succeeded":
                return finding
            raise TaskUnavailable("specialist task cannot be claimed or needs reconciliation")

    def complete_task(self, task: TaskSpec, finding: SpecialistFinding) -> None:
        with self._lock:
            state = self._states.get(self._task_key(task))
            if state is None or state[0] != "running" or self._registered(task) != task:
                raise TaskUnavailable("specialist task no longer has a running claim")
            state[0] = "succeeded"
            state[1] = finding

    def reconcile_task(self, task: TaskSpec, *, retry: bool) -> None:
        """Explicitly resolve an interrupted (still running) claim.

        retry=True returns the task to pending so it can be claimed again;
        retry=False marks it failed, after which claims stay blocked.
        """
        with self._lock:
            state = self._states.get(self._task_key(task))
            if state is None or state[0] != "running" or self._registered(task) != task:
                raise TaskUnavailable("only an interrupted running task can be reconciled")
            state[0] = "pending" if retry else "failed"

    def _registered(self, task: TaskSpec) -> TaskSpec | None:
        for plan in self._plans.values():
            for saved in plan:
                if saved.id == task.id and saved.scope == task.scope:
                    return saved
        return None
