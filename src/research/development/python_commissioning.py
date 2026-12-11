"""Exact project scope for approved Python research workers (never a workspace-wide grant)."""

import json
from uuid import UUID

from ..evaluation.registered_decision_contract import LAB_WORKSPACE_ID
from ..kernel import Scope
from .primary_profile import DATABASE, REGULAR_WORKSPACE


def _require_regular_primary_dsn(dsn):
    from psycopg.conninfo import conninfo_to_dict

    parsed = conninfo_to_dict(dsn or "")
    port = parsed.get("port", "")
    if (parsed.get("host") != "127.0.0.1" or parsed.get("hostaddr") not in (None, "127.0.0.1")
            or parsed.get("dbname") != DATABASE or not port.isdecimal() or not 1 <= int(port) <= 65535
            or int(port) in (15432, 25432) or parsed.get("service")):
        raise PermissionError("Regular Python enrollment requires the explicitly commissioned primary database")

def commissioned_python_scope(env, *, dsn=None):
    """Return the single configured scope, or refuse an unsafe configuration."""
    if env.get("RECURSION_ENABLE_PHASE1_PYTHON") != "1":
        return None
    workspace = env.get("RECURSION_PHASE1_WORKSPACE_ID", LAB_WORKSPACE_ID)
    project = env.get("RECURSION_PHASE1_PROJECT_ID")
    if not project:
        return None
    if workspace not in (LAB_WORKSPACE_ID, REGULAR_WORKSPACE):
        raise PermissionError("Python enrollment requires an authorized workspace")
    target_project = UUID(project)
    if not target_project.int or str(target_project) != project:
        raise ValueError("Python enrollment requires a canonical project UUID")
    if workspace == REGULAR_WORKSPACE:
        if env.get("RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON") != "1":
            raise PermissionError("Regular Python enrollment requires the explicitly commissioned primary database")
        _require_regular_primary_dsn(dsn)
    return Scope(workspace_id=UUID(workspace), project_id=target_project)



def commissioned_python_scopes(env, *, dsn=None):
    """Decode only service configuration; a plan or candidate cannot enroll a project."""
    if env.get("RECURSION_ENABLE_PHASE1_PYTHON") != "1":
        return frozenset()
    entries = env.get("RECURSION_REGULAR_PYTHON_PROJECTS", "[]")
    if not isinstance(entries, str) or len(entries) > 2048:
        raise ValueError("Invalid bounded Python project enrollment")
    projects = json.loads(entries)
    if type(projects) is not list or len(projects) > 32 or not all(type(p) is str for p in projects):
        raise ValueError("Expected a bounded list of independently enrolled Python projects")
    if len(set(projects)) != len(projects) or any(not project for project in projects):
        raise ValueError("Python project enrollment must be exact and unique")
    result = {commissioned_python_scope(
        {**env, "RECURSION_PHASE1_WORKSPACE_ID": REGULAR_WORKSPACE, "RECURSION_PHASE1_PROJECT_ID": project},
        dsn=dsn,
    ) for project in projects}
    legacy = commissioned_python_scope(env, dsn=dsn)
    if legacy is not None:
        result.add(legacy)
    return frozenset(result)



def import_scope_key(scope):
    if str(scope.workspace_id) == REGULAR_WORKSPACE:
        return str(scope.project_id)
    return f"{scope.workspace_id}/{scope.project_id}"


def additional_import_scopes(connect, env, *, dsn):
    """Discover active projects only in workspaces selected by the local operator."""
    from ..persistence.research_worker_scopes import active_project_scopes
    from .primary_profile import REGULAR_NEW_PROJECTS_SINCE

    _require_regular_primary_dsn(dsn)
    if env.get("RECURSION_ENABLE_NUMERIC_IMPORT") != "1":
        return
    for value in dict.fromkeys(env.get("RECURSION_NUMERIC_IMPORT_WORKSPACES", "").split(",")):
        if not value.strip():
            continue
        workspace = UUID(value.strip())
        if str(workspace) == REGULAR_WORKSPACE:
            continue
        for scope in active_project_scopes(connect, workspace, created_since=REGULAR_NEW_PROJECTS_SINCE):
            if type(scope) is not Scope or scope.workspace_id != workspace or not scope.project_id.int:
                raise PermissionError("Importer discovery returned an unexpected project")
            yield scope


def discover_regular_python_projects(connect, env, *, dsn, import_only=False):
    """Discover provisionable projects on the explicitly selected primary database.

    Discovery grants nothing. The existing operator storage bootstrap must issue
    and publish exact project-role credentials before this process treats an
    active project as commissioned.
    """
    if import_only:
        # Import-only capability does not enroll a project for execution.
        if env.get("RECURSION_ENABLE_NUMERIC_IMPORT") != "1":
            return
    elif (env.get("RECURSION_ENABLE_PHASE1_PYTHON") != "1"
          or env.get("RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON") != "1"):
        return
    from ..persistence.research_worker_scopes import active_project_scopes
    from .primary_profile import REGULAR_NEW_PROJECTS_SINCE

    _require_regular_primary_dsn(dsn)
    workspace = UUID(REGULAR_WORKSPACE)
    for scope in active_project_scopes(connect, workspace, created_since=REGULAR_NEW_PROJECTS_SINCE):
        if type(scope) is not Scope or scope.workspace_id != workspace or not scope.project_id.int:
            raise PermissionError("Python project discovery returned an unauthorized scope")
        yield scope


def plan_regular_python_enrollment(connect, env, *, dsn):
    """Return at most the remaining configured provisioning slots, never credentials or approvals."""
    configured = commissioned_python_scopes(env, dsn=dsn)
    regular = {scope for scope in configured if str(scope.workspace_id) == REGULAR_WORKSPACE}
    remaining = max(0, 32 - len(regular))
    if not remaining:
        return ()
    from itertools import islice

    return tuple(islice((scope for scope in discover_regular_python_projects(connect, env, dsn=dsn)
                         if scope not in regular), remaining))


def active_commissioned_python_scopes(connect, env, *, dsn):
    """Revalidate commissioned regular projects without trusting project discovery itself."""
    from .python_storage_live import public_hot_python_projects

    latest = public_hot_python_projects(env)
    if latest is None:
        configured = commissioned_python_scopes(env, dsn=dsn)
    else:
        if not latest:
            return frozenset()
        # Public generation is only storage availability metadata; active
        # project discovery and independent package checks remain mandatory.
        hot = {**env, "RECURSION_ENABLE_PHASE1_PYTHON": "1",
               "RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON": "1",
               "RECURSION_REGULAR_PYTHON_PROJECTS": json.dumps(latest)}
        configured = commissioned_python_scopes(hot, dsn=dsn)
    labs = {scope for scope in configured if str(scope.workspace_id) == LAB_WORKSPACE_ID}
    regular = {scope for scope in configured if str(scope.workspace_id) == REGULAR_WORKSPACE}
    if not regular:
        return frozenset(labs)
    active = {scope for scope in discover_regular_python_projects(connect, env, dsn=dsn) if scope in regular}
    return frozenset(labs | active)

