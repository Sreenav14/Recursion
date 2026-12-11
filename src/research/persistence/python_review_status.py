"""Read or record bounded evaluator diagnostics without granting any authority."""
from ..kernel import Scope


def read_status(cursor, scope: Scope, plan_id, plan_sha256):
    cursor.execute("SELECT to_regprocedure('ar.read_python_review_status(uuid,uuid,uuid,text)') IS NOT NULL")
    if cursor.fetchone() != (True,):
        return None
    cursor.execute("SELECT ar.read_python_review_status(%s,%s,%s,%s)",
                   (scope.workspace_id, scope.project_id, plan_id, plan_sha256))
    row = cursor.fetchone()
    return row[0] if row else None


def note_status(transport, plan_id, plan_sha256, reason):
    with transport._transaction(evaluating=True) as cursor:
        cursor.execute("SELECT to_regprocedure('ar.note_python_review_status(uuid,uuid,uuid,text,text)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            return False
        cursor.execute("SELECT ar.note_python_review_status(%s,%s,%s,%s,%s)",
                       (transport.scope.workspace_id, transport.scope.project_id, plan_id, plan_sha256, reason))
        return cursor.fetchone() == (True,)
