"""Apply only an exact, owner-commissioned local runtime to a current review."""
from datetime import datetime

from ..experiments.runtime_catalog import RuntimeManifest
from ..kernel import Scope
from ..persistence.runtime_catalog import RuntimeCatalog
from .primary_profile import REGULAR_WORKSPACE


REVIEWER = "recursion_local_runtime_reviewer"
_DECIDE = "ar.approve_local_python_runtime(uuid,uuid,uuid,text,text)"


def review_local_python_runtime(scope, *, after, manifest, control_connect, review_connect, cached, exact_scope=None):
    """One bounded attempt; a registration alone never confers approval.

    Caller is the existing owner supervisor, not an API or agent. Separate DB
    credentials and the restricted SQL function are both required. An
    optional exact_scope is supervisor configuration, not approval; database
    policy must independently explicitly allow that same project.
    """
    if (type(scope) is not Scope or (str(scope.workspace_id) != REGULAR_WORKSPACE and scope != exact_scope)
            or not scope.project_id.int or type(after) is not datetime or after.utcoffset() is None
            or type(manifest) is not RuntimeManifest or not RuntimeCatalog._python_eligible(manifest)
            or manifest.dependencies or manifest.dependency_roots):
        raise PermissionError("Expected an owner-commissioned standard Python runtime")

    with review_connect() as conn, conn.transaction(), conn.cursor() as cursor:
        cursor.execute("""
            SELECT session_user::text, NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication
                                             OR rolbypassrls OR rolinherit),
                   NOT EXISTS (SELECT FROM pg_auth_members WHERE member=pg_roles.oid),
                   has_function_privilege(session_user, to_regprocedure(%s), 'EXECUTE')
            FROM pg_roles WHERE rolname=session_user
        """, (_DECIDE,))
        if cursor.fetchone() != (REVIEWER, True, True, True):
            raise PermissionError("Independent local runtime reviewer permissions are unavailable")

        with control_connect() as control, control.transaction(), control.cursor() as scope_cursor:
            scope_cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(scope.workspace_id),))
            scope_cursor.execute("""
                SELECT i.id,i.plan_sha256
                FROM ar.research_intakes i
                CROSS JOIN LATERAL ar.python_plan_review_view(i.workspace_id,i.project_id,i.id,i.plan_sha256) v
                WHERE (i.workspace_id,i.project_id)=(%s,%s)
                  AND i.plan->'python_evaluation_draft'='true'::jsonb
                  AND v.status='pending' AND v.requested_at>=%s
                  AND NOT EXISTS (SELECT FROM ar.research_intakes n
                      WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(i.workspace_id,i.project_id,i.id))
                  AND NOT EXISTS (SELECT FROM ar.research_runs r
                      WHERE (r.workspace_id,r.project_id,r.plan_id)=(i.workspace_id,i.project_id,i.id))
                ORDER BY v.requested_at DESC,i.id LIMIT 1
            """, (scope.workspace_id, scope.project_id, after))
            row = scope_cursor.fetchone()
            if row is None:
                return False
            # Do not replace an already approved manifest or introduce ambiguity
            # for the existing exact-image routing path.
            if RuntimeCatalog.approved(scope_cursor, scope, manifest.image_ref):
                return False
            if cached(manifest.image_ref) is not True:
                return False
            if RuntimeCatalog.register(scope_cursor, scope, manifest) is not True:
                return False

        # The independently authenticated session can see only the committed
        # registration. The SQL wrapper rechecks the owner request and source.
        cursor.execute("SELECT ar.approve_local_python_runtime(%s,%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, *row, manifest.digest))
        return cursor.fetchone() == (True,)
