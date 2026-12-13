import asyncio,os,sys
from uuid import UUID
import psycopg
from psycopg.conninfo import conninfo_to_dict
from research.persistence.worker_health import worker_stop_event
from research.development.scoped_lab_execution import serve_lab_execution,serve_lab_evaluation
w=UUID(os.environ['LAB_WORKSPACE'])
if str(w)!='91cce7eb-ed65-41c3-a476-c4cdc7396ce3': raise PermissionError('Wrong lab workspace')
def connector(key,role=None):
    dsn=os.environ[key]; target=conninfo_to_dict(dsn)
    if target.get('host')!='127.0.0.1' or target.get('dbname')!='recursion_rehearsal_071_087' or target.get('port') in ('15432','25432'):
        raise PermissionError('Unexpected isolated worker DSN')
    def connect():
        c=psycopg.connect(dsn,connect_timeout=4,autocommit=True)
        if role:c.execute('SET ROLE ar_control')
        return c
    return connect
stop=worker_stop_event()
discovery=connector('LAB_DISCOVERY_DSN','ar_control')
from research.development.scoped_lab_python import commissioned_python_options, shared_python_options
if sys.argv[1:]==['execution']:
    conn=connector('LAB_EXECUTION_DSN')
    opts=shared_python_options(discover_connect=discovery,connect=conn,evaluating=False,environ=os.environ,dsn=os.environ['LAB_EXECUTION_DSN']) or commissioned_python_options(workspace_id=w,connect=conn,evaluating=False,environ=os.environ)
    asyncio.run(serve_lab_execution(workspace_id=w,discover_connect=discovery,execution_connect=conn,stop=stop,**opts))
elif sys.argv[1:]==['evaluation']:
    conn=connector('LAB_EVALUATION_DSN')
    opts=shared_python_options(discover_connect=discovery,connect=conn,evaluating=True,environ=os.environ,dsn=os.environ['LAB_EVALUATION_DSN']) or commissioned_python_options(workspace_id=w,connect=conn,evaluating=True,environ=os.environ)
    from research.api.settings import repo_root
    from research.development.primary_profile import private_directory
    from research.development.pilot_replay_store import OwnerPilotReplayStore, _dpapi
    from research.development.reviewed_python_binding import evaluator_binding_loader
    from research.development.reusable_python_policy import reusable_evaluator_loader

    from hashlib import sha256
    from research.development.scoped_lab_python import manifest_store_resolver
    from research.persistence.execution_manifest_publisher import build_candidate_manifest_publisher

    publisher = build_candidate_manifest_publisher(evaluator_connect=conn,
        resolve_manifest_store=manifest_store_resolver(os.environ, role='manifest-writer'))

    specs = (
        ('reusable-python-policies.dpapi', lambda raw: reusable_evaluator_loader(
            raw, workspace_diagnostics=os.environ.get('RECURSION_ENABLE_WORKSPACE_GUEST_CHECKS') == '1',
            publish_manifest=publisher,
        ), 300_000),
        ('reviewed-python-bindings.dpapi', evaluator_binding_loader, 1_100_000),
    )
    protected = private_directory(repo_root())
    cached = {}
    hot = 'RECURSION_PYTHON_HOT_STORAGE_FILE' in os.environ

    def load_callbacks():
        callbacks = []
        for name, loader, maximum in specs:
            path = protected / name
            try:
                size = OwnerPilotReplayStore._file(path).st_size
            except FileNotFoundError:
                cached.pop(name, None)
                continue
            if not 0 < size <= maximum:
                raise RuntimeError('Invalid protected Python evaluator policy')
            sealed = path.read_bytes()
            if not 0 < len(sealed) <= maximum:
                raise RuntimeError('Invalid bounded protected Python evaluator policy')
            digest = sha256(sealed).digest()
            if name not in cached or cached[name][0] != digest:
                # A malformed/revoked generation must not fall back to an older policy.
                callback = loader(_dpapi(sealed, decrypt=True).decode('utf-8'))
                cached[name] = (digest, callback)
            if cached[name][1] is not None:
                callbacks.append(cached[name][1])
        return callbacks

    enabled = opts.get('object_image_for_scope') is not None
    callbacks = load_callbacks() if enabled and not hot else ()

    from research.persistence.python_evaluation_packages import work_python_evaluation_package, work_reusable_python_package

    durable_bind = reusable_evaluator_loader("", include_durable=True,
        workspace_diagnostics=os.environ.get('RECURSION_ENABLE_WORKSPACE_GUEST_CHECKS') == '1',
        publish_manifest=publisher)

    def bind_policies(transport, scope):
        _, cases = opts['object_stores_for_scope'](scope)
        work_python_evaluation_package(transport, case_store=cases)
        work_reusable_python_package(transport)
        owner_callbacks = load_callbacks() if hot else callbacks
        for callback in owner_callbacks:
            callback(transport, scope)
        if 'reusable-python-policies.dpapi' not in cached or cached['reusable-python-policies.dpapi'][1] is None:
            durable_bind(transport, scope)

    import_development = None
    if os.environ.get('RECURSION_ENABLE_NUMERIC_IMPORT') == '1':
        from research.development.scoped_lab_python import development_import_tick
        import_development = development_import_tick(
            discover_connect=discovery, importer_connect=connector('RECURSION_PRIVATE_IMPORT_DSN'),
            dsn=os.environ['LAB_DISCOVERY_DSN'], environ=dict(os.environ))
    serve_lab_evaluation(workspace_id=w,discover_connect=discovery,evaluation_connect=conn,stop=stop,
                         bind_python_reviews=bind_policies if enabled else None,
                         fixture_workspaces=tuple(UUID(v) for v in os.environ.get('LAB_FIXTURE_WORKSPACES', '').split(',') if v),
                         import_development=import_development,**opts)
else: raise RuntimeError('Unknown worker role')
