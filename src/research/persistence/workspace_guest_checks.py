"""Role-split transport for exact workspace-only native diagnostics."""

from contextlib import contextmanager
from hashlib import sha256
import json

from psycopg.types.json import Jsonb

from ..experiments.research_environment import RESOURCE_PROFILE, ResearchEnvironment
from ..experiments.workspace_ide import GuestCheckPlan


class WorkspaceGuestChecks:
    """No direct table access. Bind with evaluator, consume only with execution."""

    def __init__(self, connect, scope):
        self._connect, self.scope = connect, scope
        self._ids = (scope.workspace_id, scope.project_id)

    @contextmanager
    def _transaction(self, role):
        command = {
            "execution": "SET LOCAL ROLE ar_execution",
            "evaluator": "SET LOCAL ROLE ar_evaluator",
        }[role]
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute(command)
            cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(self._ids[0]),))
            yield cursor

    @staticmethod
    def _available(cursor, signature):
        cursor.execute("SELECT to_regprocedure(%s) IS NOT NULL", (signature,))
        return cursor.fetchone() == (True,)

    def enqueue(self, plan_id, *, runtime_sha256, check: GuestCheckPlan, environment: ResearchEnvironment):
        """The independent evaluator must authorize this exact workspace check."""
        if (type(check) is not GuestCheckPlan or type(environment) is not ResearchEnvironment
                or environment.profile != RESOURCE_PROFILE or environment.datasets or check.input_policy != "workspace_only"
                or (check.workspace_id, check.project_id) != self._ids
                or (environment.workspace_id, environment.project_id) != self._ids
                or check.environment_sha256 != environment.environment_sha256
                or check.resources != environment.resources or check.image_digest != environment.image_digest):
            raise PermissionError("Expected independently approved dataset-free workspace check pins")
        canonical = environment.provenance()
        expected = canonical.pop("environment_sha256")
        payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if sha256(payload).hexdigest() != expected:
            raise ValueError("Workspace environment provenance is not canonical")
        with self._transaction("evaluator") as cursor:
            if not self._available(cursor, "ar.enqueue_workspace_guest_check(uuid,uuid,uuid,text,text,text,bytea,jsonb)"):
                return None
            cursor.execute("SELECT ar.enqueue_workspace_guest_check(%s,%s,%s,%s,%s,%s,%s,%s)",
                           (*self._ids, plan_id, runtime_sha256, check.version_sha256, check.operation,
                            payload, Jsonb(list(check.paths))))
            return cursor.fetchone()[0]

    @staticmethod
    def read(cursor, scope, plan):
        """Read bounded diagnostic status in the application's authorized transaction."""
        if not WorkspaceGuestChecks._available(cursor, "ar.read_workspace_guest_checks(uuid,uuid,uuid)"):
            return []
        cursor.execute("SELECT ar.read_workspace_guest_checks(%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan))
        return [row[0] for row in cursor.fetchall()]

    def claim_workspace_check(self, owner, *, image_ref, lease_seconds=120):
        with self._transaction("execution") as cursor:
            if not self._available(cursor, "ar.claim_workspace_guest_check(uuid,uuid,text,integer,text)"):
                return None
            cursor.execute("SELECT ar.claim_workspace_guest_check(%s,%s,%s,%s,%s)",
                           (*self._ids, owner, lease_seconds, image_ref))
            return cursor.fetchone()[0]

    def workspace_check_active(self, job, owner, fence):
        with self._transaction("execution") as cursor:
            cursor.execute("SELECT ar.active_workspace_guest_check(%s,%s,%s,%s,%s)",
                           (*self._ids, job, owner, fence))
            return cursor.fetchone()[0]

    def finish_workspace_check(self, job, owner, fence, *, receipt=None, error=None):
        if (receipt is None) == (error is None):
            raise ValueError("Settle with exactly one diagnostic receipt or stable error")
        with self._transaction("execution") as cursor:
            cursor.execute("SELECT ar.finish_workspace_guest_check(%s,%s,%s,%s,%s,%s,%s)",
                           (*self._ids, job, owner, fence, Jsonb(receipt) if receipt is not None else None, error))
            return cursor.fetchone()[0]

    def claim_workspace_check_cleanup(self, owner):
        with self._transaction("execution") as cursor:
            if not self._available(cursor, "ar.claim_workspace_guest_cleanup(uuid,uuid,text)"):
                return None
            cursor.execute("SELECT ar.claim_workspace_guest_cleanup(%s,%s,%s)", (*self._ids, owner))
            return cursor.fetchone()[0]

    def workspace_check_cleanup_active(self, job, owner, fence):
        with self._transaction("execution") as cursor:
            cursor.execute("SELECT ar.active_workspace_guest_cleanup(%s,%s,%s,%s,%s)",
                           (*self._ids, job, owner, fence))
            return cursor.fetchone()[0]

    def finish_workspace_check_cleanup(self, job, owner, fence, *, destroyed):
        if type(destroyed) is not bool:
            raise ValueError("Expected an explicit cleanup verification state")
        with self._transaction("execution") as cursor:
            cursor.execute("SELECT ar.finish_workspace_guest_cleanup(%s,%s,%s,%s,%s,%s)",
                           (*self._ids, job, owner, fence, destroyed))
            return cursor.fetchone()[0]
