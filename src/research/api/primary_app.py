import logging
import os,re
from functools import partial
from research.development.objective_preview_grant import claim_preview_batch, consume_ui_preview
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from psycopg.conninfo import conninfo_to_dict
from psycopg import Connection
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from research.development.primary_profile import (
    REGULAR_NEW_PROJECTS_SINCE, REGULAR_WORKSPACE, private_directory, regular_feature_for_write, regular_knowledge_workspaces,
    valid_local_experiment_approval, valid_local_fixture_approval, valid_local_offline_investigation,
)
from research.development.python_commissioning import (
    active_commissioned_python_scopes, additional_import_scopes, discover_regular_python_projects,
)
from research.development.reference_feature_store import ReferenceFeatureStore
from research.kernel import Problem, Scope
from research.api import bootstrap
from research.api.settings import load_settings, repo_root
from research.api.object_storage import API_BUCKETS, ObjectReadDenied

WORKSPACE='91cce7eb-ed65-41c3-a476-c4cdc7396ce3'
COMMIT=ContextVar('allow_live_lab_commit',default=False)


@contextmanager
def commit_dataset_setup():
    # Only the commissioned reconciliation loop uses this. Its normal
    # repository checks still bind the recorded owner, plan and import.
    token = COMMIT.set(True)
    try:
        yield
    finally:
        COMMIT.reset(token)


WORKSPACES='/api/v1/workspaces'
WORKSPACE_ROOT=WORKSPACES+'/'+WORKSPACE
PROJECT_ROOT=WORKSPACE_ROOT+'/projects'
REGULAR_ROOT='/api/v1/workspaces/'+REGULAR_WORKSPACE+'/projects'
WORKSPACE_PROJECTS=re.compile(re.escape(WORKSPACES)+r'/[0-9a-fA-F-]{36}/projects')
PROJECT_PATH=re.compile(re.escape(WORKSPACES)+r'/(?P<workspace>[0-9a-f-]{36})/projects/(?P<project>[0-9a-f-]{36})(?P<suffix>/.*)?')
WORKSPACE_LIFECYCLE=re.compile(r'/api/v1/workspaces/[0-9a-f-]{36}/lifecycle')
PROJECT_LIFECYCLE=re.compile(r'/api/v1/workspaces/[0-9a-f-]{36}/projects/[0-9a-f-]{36}')
REGULAR_RESEARCH=re.compile(r'/research/intakes(?:/[0-9a-f-]{36}(?:/approve|/run/commands|/python-review(?:/revoke)?)?)?')
PROJECT_DETAIL=re.compile(re.escape(PROJECT_ROOT)+r'/[0-9a-f-]{36}')
PROJECT_SCOPED=re.compile(re.escape(PROJECT_ROOT)+r'/[0-9a-f-]{36}(/.*)')
APPROVE=re.compile(r'/research/intakes/[0-9a-f-]{36}/approve')
REFERENCE_WORKSPACE = re.compile(r'/research/intakes/[0-9a-f-]{36}/run/reference-workspaces/[0-9a-f]{64}')


def reference_staging_writer_for_request(method, project_path, configured_scope, commissioned, active_project,
                                         resolve_writer, denied=None):
    """Resolve current credentials only for an admitted exact-project operation."""
    if (method != "POST" or not project_path
            or REFERENCE_WORKSPACE.fullmatch(project_path['suffix'] or '') is None):
        return None
    workspace, project = project_path['workspace'], project_path['project']
    if configured_scope != f"{workspace}/{project}":
        return None
    if not commissioned(workspace, project):
        if denied is not None:
            denied("not_commissioned")
        return None
    if not active_project(workspace, project, knowledge_write=False):
        if denied is not None:
            denied("not_active")
        return None
    writer = resolve_writer()
    if writer is None and denied is not None:
        denied("writer_unavailable")
    return writer


def reference_staging_startup_status(configured_scope, commissioned, active_project, resolve_writer):
    """One local operator diagnostic; probes only the explicit canonical scope."""
    if not configured_scope:
        return None

    status = {"selector_present": True, "active": False, "commissioned": False, "writer_available": False}
    try:
        workspace, project = configured_scope.split("/")
        scope = Scope.parse(workspace, project)
        if configured_scope != f"{scope.workspace_id}/{scope.project_id}":
            return status
    except (ValueError, TypeError):
        return status

    # These are independent operator signals, not a new admission path.
    for name, probe in (
        ("active", lambda: active_project(workspace, project, knowledge_write=False)),
        ("commissioned", lambda: commissioned(workspace, project)),
        ("writer_available", lambda: resolve_writer() is not None),
    ):
        try:
            status[name] = probe() is True
        except Exception:
            pass  # Intentionally do not log raw provider/configuration failures.
    return status
ADMITTED={
    ('POST','/sources'),('POST','/corpora'),('POST','/research/intakes'),('POST','/research/objective-interpretation'),('POST','/research/objective-interpretation/replay'),
    ('POST','/research/repositories'),('POST','/research/repository-uploads'),
}
def support_path(verb,suffix):
    return (verb,suffix) in ADMITTED or bool(
        (verb=='PUT' and re.fullmatch(r'/knowledge/index/[0-9a-f-]{36}',suffix)) or
        (verb=='POST' and re.fullmatch(r'/sources/[0-9a-f-]{36}/versions',suffix)) or
        (verb=='PATCH' and re.fullmatch(r'/research/intakes/[0-9a-f-]{36}',suffix)) or
        (verb=='POST' and re.fullmatch(r'/research/intakes/[0-9a-f-]{36}/run/(execution|commands|references)',suffix)) or
        (verb=='POST' and re.fullmatch(r'/research/intakes/[0-9a-f-]{36}/python-review(?:/revoke)?',suffix)) or
        (verb=='POST' and APPROVE.fullmatch(suffix)))

def create():
    env={k:v for k,v in os.environ.items() if k.startswith('RECURSION_') or k=='OPENAI_API_KEY'}
    fresh_knowledge = regular_knowledge_workspaces(env)
    fresh_knowledge_ids = frozenset(map(str, fresh_knowledge))
    target=conninfo_to_dict(env['RECURSION_API_REPORT_CATALOG_DSN'])
    if target.get('host')!='127.0.0.1' or target.get('dbname')!='recursion_rehearsal_071_087' or target.get('port') in ('15432','25432') or env.get('RECURSION_API_S3_ENDPOINT')!='http://127.0.0.1:19000':
        raise RuntimeError('Unexpected lab resource scope')
    class LabConnection(Connection):
        def transaction(self,savepoint_name=None,force_rollback=False):
            return super().transaction(savepoint_name=savepoint_name,force_rollback=force_rollback or not COMMIT.get())
    def connector(dsn,**kw):
        if conninfo_to_dict(dsn)!=target: raise PermissionError('Unexpected catalog login')
        def connect():
            conn=LabConnection.connect(dsn,autocommit=True,connect_timeout=4)
            try:
                if conn.execute('SELECT current_database(),rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication FROM pg_roles WHERE rolname=session_user').fetchone()!=('recursion_rehearsal_071_087',False):
                    raise PermissionError('DB scope or login privilege changed')
            except BaseException:
                conn.close()
                raise
            return conn
        return connect
    def commissioned(workspace, project):
        dsn = env['RECURSION_API_REPORT_CATALOG_DSN']
        control = bootstrap.build_role_connector(connector(dsn), "control")
        return Scope.parse(workspace, project) in active_commissioned_python_scopes(control, env, dsn=dsn)
    def dataset_setup_scopes(control):
        dsn = env['RECURSION_API_REPORT_CATALOG_DSN']
        yield from discover_regular_python_projects(control, env, dsn=dsn, import_only=True)
        yield from additional_import_scopes(control, env, dsn=dsn)

    old_connector=bootstrap.build_scoped_connector; old_s3=bootstrap.build_s3_client
    from research.development.reference_staging import build_reference_download_reader, build_reference_staging_writer

    reference_scope = env.get("RECURSION_REFERENCE_STAGING_PROJECT_SCOPE")
    @wraps(old_s3)
    def storage(*a,**k):
        client=old_s3(*a,**k)
        def protect(params,model,**kw):
            if model.name=='GetBucketVersioning' and params.get('Bucket') in API_BUCKETS: return
            key=str(params.get('Key',''))
            source_path = re.fullmatch(r'project-knowledge-v1/([0-9a-f-]{36})/[0-9a-f-]{36}/[0-9a-f]{64}', key)
            regular_source = (params.get('Bucket') == 'ar-sources' and source_path is not None
                              and source_path[1] in fresh_knowledge_ids)
            if (model.name not in {'HeadObject','GetObject','PutObject'} or params.get('Bucket') not in API_BUCKETS
                or not (regular_source or key.startswith(WORKSPACE+'/'))
                or any(s in key.lower() for s in ('holdout','confirmation','protected'))):
                if model.name == 'GetObject':
                    raise ObjectReadDenied('This storage profile does not permit downloading this object.')
                raise PermissionError('Object operation outside lab phase')
        client.meta.events.register('before-parameter-build.s3.*',protect)
        return client
    bootstrap.build_scoped_connector=connector; bootstrap.build_s3_client=storage
    try:
        application=bootstrap.build_configured_application(load_settings(env,use_dotenv=False),env=env,
            reference_feature_store=ReferenceFeatureStore(env, old_s3),
            dataset_setup_transaction=commit_dataset_setup, dataset_setup_scope_resolver=dataset_setup_scopes)
    finally:
        bootstrap.build_scoped_connector=old_connector; bootstrap.build_s3_client=old_s3
    preview_grant = private_directory(repo_root()) / "objective-preview-approval.json"
    application.state.claim_local_objective_preview = partial(claim_preview_batch, preview_grant)
    application.state.consume_local_objective_preview = partial(consume_ui_preview, preview_grant.parent)
    def active_project(workspace_id, project_id, *, knowledge_write):
        with connector(env['RECURSION_API_REPORT_CATALOG_DSN'])() as conn, conn.transaction():
            conn.execute('SET LOCAL ROLE ar_control')
            conn.execute("SELECT set_config('app.workspace_id', %s, true)",(workspace_id,))
            return conn.execute(
                "SELECT EXISTS (SELECT FROM ar.projects p JOIN ar.workspaces w ON w.id=p.workspace_id "
                "WHERE p.workspace_id=%s AND p.id::text=%s AND w.status='active' AND p.status='active' "
                "AND (NOT %s OR p.created_at >= %s::timestamptz))",
                (workspace_id,project_id,knowledge_write,REGULAR_NEW_PROJECTS_SINCE),
            ).fetchone() == (True,)

    staging_logger = logging.getLogger("uvicorn.error")
    staging_status = reference_staging_startup_status(
        reference_scope, commissioned, active_project, lambda: build_reference_staging_writer(env, old_s3),
    )
    if staging_status is not None:
        staging_logger.info("Reference staging startup selector_present=%s active=%s commissioned=%s writer_available=%s",
                            staging_status["selector_present"], staging_status["active"],
                            staging_status["commissioned"], staging_status["writer_available"])

    application.state.reference_workspace_staging = lambda scope, request: (
        getattr(request.state, "reference_staging_writer", None)
        if COMMIT.get() and reference_scope == f"{scope.workspace_id}/{scope.project_id}" else None
    )
    application.state.reference_storage_allowed = lambda scope: (
        str(scope.workspace_id) == WORKSPACE or
        (scope.workspace_id in fresh_knowledge and active_project(str(scope.workspace_id), str(scope.project_id), knowledge_write=True))
    )

    def reference_download_reader(scope):
        workspace, project = str(scope.workspace_id), str(scope.project_id)
        if (reference_scope != f"{workspace}/{project}" or not commissioned(workspace, project)
                or not active_project(workspace, project, knowledge_write=False)):
            return None
        return build_reference_download_reader(env, scope, old_s3)

    application.state.reference_download_reader = reference_download_reader

    def offline_plan(workspace_id, project_id, plan_id):
        with connector(env['RECURSION_API_REPORT_CATALOG_DSN'])() as conn, conn.transaction():
            conn.execute('SET LOCAL ROLE ar_control')
            conn.execute("SELECT set_config('app.workspace_id', %s, true)", (workspace_id,))
            row = conn.execute(
                "SELECT plan FROM ar.research_intakes WHERE workspace_id=%s AND project_id=%s AND id=%s "
                "AND snapshot_id IS NULL", (workspace_id, project_id, plan_id),
            ).fetchone()
            return row[0] if row is not None else None

    @application.middleware('http')
    async def authorize_writes(request,call_next):
        verb=request.method; path=request.url.path
        # The application enforces membership and write roles for project creation.
        commit=(verb=='POST' and (path==WORKSPACES or WORKSPACE_PROJECTS.fullmatch(path) is not None))
        commit=commit or (verb=='PATCH' and PROJECT_DETAIL.fullmatch(path) is not None)
        scoped=PROJECT_SCOPED.fullmatch(path)
        suffix=scoped[1] if scoped else ''
        commit=commit or bool(scoped and support_path(verb,suffix))
        regular=PROJECT_PATH.fullmatch(path)
        if verb == "POST" and regular and REFERENCE_WORKSPACE.fullmatch(regular['suffix'] or ''):
            writer = await run_in_threadpool(
                reference_staging_writer_for_request, verb, regular, reference_scope, commissioned, active_project,
                lambda: build_reference_staging_writer(env, old_s3),
                lambda reason: staging_logger.info("Reference staging denied: %s", reason),
            )
            if writer is None:
                problem = Problem(403, "REFERENCE_STAGING_UNAVAILABLE", "Reference staging unavailable",
                                  "Generated references may be saved only in the approved active project.")
                return JSONResponse(problem.to_dict(getattr(request.state, "request_id", None)),
                                    status_code=problem.status)
            request.state.reference_staging_writer = writer
            commit=True
        if regular and regular['workspace'] == WORKSPACE:
            regular=None
        if regular and verb in {'POST','PATCH','PUT'}:
            sub=regular['suffix'] or ''
            knowledge_write = (regular['workspace'] in fresh_knowledge_ids and regular_feature_for_write(verb, sub) == 'knowledge')
            if regular_feature_for_write(verb, sub) == 'numeric_import':
                # The queue transaction verifies write membership and live importer readiness for this project.
                commit=True
            elif knowledge_write or (verb in {'POST','PATCH'} and (
                (sub and REGULAR_RESEARCH.fullmatch(sub)) or (verb=='POST' and sub in {'/research/objective-interpretation','/research/objective-interpretation/local-test','/research/objective-interpretation/replay'}) or (not sub and verb=='PATCH')
            )):
                if await run_in_threadpool(active_project,regular['workspace'],regular['project'],knowledge_write=knowledge_write):
                    commit=True
                    suffix=sub
                elif sub:
                    return JSONResponse({'title':'Existing project is read-only','detail':'Create a new project in this workspace to start new research without changing existing runs.','status':403,'code':'PROJECT_HISTORY_READ_ONLY'},403)
        if verb=='PATCH' and (WORKSPACE_LIFECYCLE.fullmatch(path) or PROJECT_LIFECYCLE.fullmatch(path)):
            try: lifecycle=await request.json()
            except ValueError: lifecycle=None
            if type(lifecycle) is dict and (
                (WORKSPACE_LIFECYCLE.fullmatch(path) and set(lifecycle)=={'action'} and lifecycle['action'] in ('remove','restore'))
                or (PROJECT_LIFECYCLE.fullmatch(path) and set(lifecycle)=={'status'} and lifecycle['status'] in ('archived','active'))
            ):
                commit=True
        if commit and verb=='POST' and APPROVE.fullmatch(suffix):
            try:
                body=await request.json()
            except ValueError:
                body=None  # The approval route handles malformed bodies.
            # The UI relies on ResearchApproval's offline default.
            if regular and isinstance(body, dict) and body.get('save_public_references') is True:
                if (regular['workspace'] not in fresh_knowledge_ids or not
                        await run_in_threadpool(active_project,regular['workspace'],regular['project'],knowledge_write=True)):
                    return JSONResponse({'title':'Document storage unavailable','detail':'This project cannot save public references.',
                                         'code':'WORKSPACE_KNOWLEDGE_UNAVAILABLE','status':403},403)
            if isinstance(body, dict) and body.get('model_execution', 'offline') == 'offline':
                scope = PROJECT_PATH.fullmatch(path)
                plan = await run_in_threadpool(offline_plan, scope['workspace'], scope['project'], suffix.split('/')[-2])
                if isinstance(plan, dict) and plan.get("fixture") is not None:
                    if not await run_in_threadpool(valid_local_fixture_approval, body, plan):
                        return JSONResponse({"title": "Bundled experiment unavailable",
                                             "detail": "Review a current bundled experiment without model or external access.",
                                             "status": 422, "code": "BUNDLED_FIXTURE_APPROVAL_REQUIRED"}, 422)
                elif not valid_local_offline_investigation(body, plan):
                    return JSONResponse({'title':'Offline investigation required','detail':'Offline approval requires a saved investigation-only plan without model use or external reference reads.','status':422,'code':'OFFLINE_INVESTIGATION_REQUIRED'},422)
            elif isinstance(body, dict) and body.get('automatic_restricted_execution') is True:
                if regular:
                    if not await run_in_threadpool(commissioned, regular['workspace'], regular['project']):
                        return JSONResponse({'title':'Automatic execution is not enabled','detail':'Automatic experiments require a commissioned project.','status':403,'code':'WORKSPACE_EXECUTION_UNAVAILABLE'},403)
                if not valid_local_experiment_approval(body):
                    return JSONResponse({'title':'Bounded experiment approval required','detail':'Automatic experiments require the configured local model route, 2 to 6 model calls, at most 24,000 tokens and one follow-up, and no external reference reads.','status':422,'code':'LAB_BUDGET_REQUIRED'},422)
        if not commit and verb not in {'GET','HEAD','OPTIONS'} and not (verb=='POST' and path=='/_local/session'):
            feature = regular_feature_for_write(verb, regular['suffix'] or '') if regular else None
            if feature == 'knowledge':
                return JSONResponse({'title':'Document ingestion is not enabled',
                    'detail':'This workspace does not have an authorized document storage and search configuration.',
                    'status':403,'code':'WORKSPACE_KNOWLEDGE_UNAVAILABLE'},403)
            if feature == 'numeric_import':
                return JSONResponse({'title':'Numeric upload is unavailable',
                    'detail':'The trusted numeric dataset importer is not commissioned.',
                    'status':409,'code':'NUMERIC_IMPORT_UNAVAILABLE'},409)
            if feature == 'sandbox':
                return JSONResponse({'title':'Sandbox execution is not enabled',
                    'detail':'This workspace does not have an authorized sandbox and independent evaluator configuration.',
                    'status':403,'code':'WORKSPACE_EXECUTION_UNAVAILABLE'},403)
            if path in {WORKSPACE_ROOT, WORKSPACES} or path.startswith((WORKSPACE_ROOT+'/', REGULAR_ROOT+'/')):
                return JSONResponse({'title':'Action not available in this lab','detail':'This action is not enabled in Isolated Research Lab. No changes were made.','status':403,'code':'LAB_ACTION_DISABLED'},403)
            return JSONResponse({'title':'Outside enabled test scope','detail':'Writes are permitted only for enabled workflows in Isolated Research Lab.','status':403,'code':'LAB_SCOPE_DENIED'},403)
        token=COMMIT.set(commit)
        try: return await call_next(request)
        finally: COMMIT.reset(token)
    return application
