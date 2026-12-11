"""Discover active project scopes within a workspace assigned by the operator."""

from ..kernel import Scope


def active_project_scopes(connect, workspace_id, *, page_size=32, created_since=None):
    if not 1 <= page_size <= 100:
        raise ValueError("Project discovery page size must be between 1 and 100")
    after = None
    while True:
        with connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(workspace_id),))
            cursor.execute("""
                SELECT p.id FROM ar.projects p
                JOIN ar.workspaces w ON w.id = p.workspace_id AND w.status = 'active'
                WHERE p.workspace_id = %s AND p.status = 'active'
                    AND (%s::timestamptz IS NULL OR p.created_at >= %s::timestamptz)
                    AND (%s::uuid IS NULL OR p.id > %s)
                ORDER BY p.id LIMIT %s
            """, (workspace_id, created_since, created_since, after, after, page_size))
            page = cursor.fetchall()
        for (project_id,) in page:
            yield Scope(workspace_id=workspace_id, project_id=project_id)
        if len(page) < page_size:
            return
        after = page[-1][0]
