"""Build the existing selected-primary API and worker environments for research dev up."""

import json
import os
import re
import subprocess as s
import sys
from uuid import UUID

import psycopg
from psycopg.conninfo import make_conninfo

from .pilot_replay_store import OwnerPilotReplayStore, _dpapi
from .primary_profile import (
    BASELINE_REVISION, CONTAINER, DATABASE, FEATURE_REVISION, LOCAL_RUNTIME_REVISION,
    NUMERIC_REVISION, REGULAR_NEW_PROJECTS_SINCE, REGULAR_WORKSPACE, REVISION, SJ_KNOWLEDGE_WORKSPACE,
    _docker, private_directory,
)

_HOST_ENV = {
    'PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'PATHEXT', 'APPDATA',
    'LOCALAPPDATA', 'COMSPEC', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'SYSTEMDRIVE',
    'HOMEDRIVE', 'HOMEPATH', 'USERNAME',
}


def load_primary_credentials(home, required):
    path = home / 'primary-credentials.dpapi'
    try:
        size = OwnerPilotReplayStore._file(path).st_size
    except FileNotFoundError:
        raise RuntimeError(
            'The selected primary requires its existing credentials in '
            '.local/dev-rehearsal-071-087/primary-credentials.dpapi.'
        ) from None
    if not 0 < size <= 8192:
        raise PermissionError('Invalid selected primary credential envelope.')
    try:
        packet = json.loads(_dpapi(path.read_bytes(), decrypt=True))
    except (PermissionError, ValueError):
        raise PermissionError('Cannot open the selected primary credentials for this Windows user.') from None
    if (type(packet) is not dict or set(packet) != {'version', 'passwords', 'jwt_secret'}
            or type(packet['version']) is not int or packet['version'] != 1
            or type(packet['passwords']) is not dict
            or not set(required) <= packet['passwords'].keys()
            or not all(type(value) is str and 0 < len(value) <= 1024 and value.isprintable()
                       for value in packet['passwords'].values())
            or type(packet['jwt_secret']) is not str
            or not 32 <= len(packet['jwt_secret'].strip().encode('utf-8')) <= 1024):
        raise PermissionError('Invalid selected primary credential envelope.')
    return packet['passwords'], packet['jwt_secret']


def build_primary_runtime(root, *, port, revision, old):
    home = private_directory(root)
    allow = _HOST_ENV
    workspace = '91cce7eb-ed65-41c3-a476-c4cdc7396ce3'
    phase_python = False
    python_project = 'e0edd2ba-f3d4-5f6e-96d6-5fe09fc56b3d'

    def q(sql):
        return _docker(
            root, 'exec', '--user', 'postgres', '-e',
            'PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=4000',
            CONTAINER, 'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1',
            '-U', 'recursion_admin', '-d', DATABASE, '-c', sql,
        )

    python_env = {}
    python_api_env = {}
    python_role_env = {'runner':{}, 'evaluation':{}}
    numeric_import_env = {}

    if phase_python:
        if q( f"select count(*) from ar.projects where (workspace_id,id,name,status)=('{workspace}','{python_project}','Python Lifecycle QA','active')")!='1':
            raise RuntimeError('Expected the separately commissioned QA project')
        sealed = home/'phase1-python-storage.dpapi'
        if not 0 < OwnerPilotReplayStore._file(sealed).st_size <= 8192:
            raise RuntimeError('Invalid scoped MinIO credential envelope')
        access = json.loads(_dpapi(sealed.read_bytes(),decrypt=True))
        if (set(access) != {'workspace_id','project_id','endpoint','credentials'} or
            (access['workspace_id'],access['project_id'],access['endpoint']) != (workspace,python_project,'http://127.0.0.1:19000') or
            set(access['credentials']) != {'runner','prediction','cases'}):
            raise RuntimeError('MinIO identities do not belong to the isolated QA project')
        roles = access['credentials']
        if any(type(pair) is not list or len(pair)!=2 or not all(isinstance(x,str) and 1<=len(x)<=128 for x in pair) for pair in roles.values()) or len({v[0] for v in roles.values()})!=3 or len({v[1] for v in roles.values()})!=3:
            raise RuntimeError('MinIO identities must be distinct')
        python_env = dict(RECURSION_ENABLE_PHASE1_PYTHON='1',RECURSION_PHASE1_PROJECT_ID=python_project)
        for lane, names in [('runner', ('runner',)), ('evaluation', ('prediction','cases'))]:
            python_role_env[lane]['LAB_PHASE1_PROJECT_ID'] = python_project
            for name in names:
                stem = 'LAB_PHASE1_' + name.upper()
                (python_role_env[lane][stem+'_ACCESS_KEY'],python_role_env[lane][stem+'_SECRET_KEY']) = roles[name]
    auto_python=old.get('RECURSION_ENABLE_AUTOMATIC_PYTHON_ENROLLMENT') == '1'
    numeric_import_enabled = (auto_python and revision in {NUMERIC_REVISION, FEATURE_REVISION, LOCAL_RUNTIME_REVISION, BASELINE_REVISION, REVISION}
        and old.get('RECURSION_ENABLE_NUMERIC_IMPORT') == '1')
    regular_sealed = home/'regular-python-projects.dpapi'
    shared_role_keys = {'runner':{}, 'evaluation':{}}
    if regular_sealed.exists() and not auto_python:
        if phase_python:
            raise RuntimeError('Use either the legacy single-project Python rehearsal or shared enrollment, not both')
        if not 0 < OwnerPilotReplayStore._file(regular_sealed).st_size <= 65536:
            raise RuntimeError('Invalid protected Python project registry')
        registry = json.loads(_dpapi(regular_sealed.read_bytes(), decrypt=True))
        if type(registry) is not dict or set(registry) != {'version','workspace_id','projects'} or (
            registry['version'] != 1 or registry['workspace_id'] != REGULAR_WORKSPACE
            or type(registry['projects']) is not dict or not 1 <= len(registry['projects']) <= 32
        ):
            raise RuntimeError('Expected a versioned, bounded regular-workspace Python registry')
        actors=set()
        projects=[]
        for project, roles in registry['projects'].items():
            project_id=UUID(project)
            if not project_id.int or str(project_id)!=project or type(roles) is not dict or set(roles)!={'runner','prediction','cases'}:
                raise RuntimeError('Invalid Python project identity or role list')
            if q( f"SELECT count(*) FROM ar.projects p JOIN ar.workspaces w ON w.id=p.workspace_id "
                       f"WHERE (p.workspace_id,p.id)=('{REGULAR_WORKSPACE}','{project_id}') AND p.status='active' "
                       f"AND w.status='active' AND p.created_at >= '{REGULAR_NEW_PROJECTS_SINCE}'::timestamptz") != '1':
                raise RuntimeError('Shared Python registry contains an ineligible historical or inactive project')
            for pair in roles.values():
                if type(pair) is not list or len(pair)!=2 or not all(type(x) is str and 0<len(x.strip())<=128 for x in pair) or pair[0] in actors:
                    raise RuntimeError('Each shared Python project and lane requires its own scoped storage identity')
                actors.add(pair[0])
            projects.append(project)
            shared_role_keys['runner'][project]={'runner':roles['runner']}
            shared_role_keys['evaluation'][project]={k:roles[k] for k in ('prediction','cases')}
        python_env.update(RECURSION_ENABLE_PHASE1_PYTHON='1', RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON='1',
                          RECURSION_REGULAR_PYTHON_PROJECTS=json.dumps(sorted(projects)))
        for worker, registry_slice in shared_role_keys.items():
            python_role_env[worker].update(python_env, RECURSION_PYTHON_ROLE_PROJECT_KEYS=json.dumps(registry_slice))
    issuer = old['RECURSION_API_JWT_ISSUER']
    access_file=home/'lab-data-access.dpapi'
    OwnerPilotReplayStore._file(access_file)
    keys=json.loads(_dpapi(access_file.read_bytes(),decrypt=True))
    from .model_environment import selected_model_environment

    model = selected_model_environment(old)
    ca=(root/'.local/opensearch-ca.pem').resolve(strict=True)
    db_users = {
        name: 'recursion_lab_91cce7eb_' + name
        for name in ('research', 'knowledge', 'discover', 'exec', 'eval', 'checkpoint')
    }
    db_users['api'] = 'recursion_api'
    if numeric_import_enabled:
        db_users['import'] = 'recursion_importer'
    passwords, jwt_secret = load_primary_credentials(home, db_users)

    def worker_dsn(name):
        return make_conninfo(
            host='127.0.0.1', port=port, dbname=DATABASE,
            user=db_users[name], password=passwords[name],
            options='-c default_transaction_read_only=off -c statement_timeout=10000 -c lock_timeout=3000',
        )

    # Authenticate the existing scoped identities before any startup work.
    for name, user in db_users.items():
        try:
            with psycopg.connect(worker_dsn(name), connect_timeout=4, autocommit=True) as connection:
                identity = connection.execute(
                    "SELECT current_database(), session_user, "
                    "rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication "
                    "FROM pg_roles WHERE rolname = session_user"
                ).fetchone()
                if name == 'research':
                    if revision != REVISION:
                        raise RuntimeError("Run research dev setup --migrate before starting shared research.")
                    try:
                        connection.execute("SELECT 1 FROM ar.shared_research_scopes(NULL, NULL) LIMIT 1").fetchone()
                    except psycopg.Error:
                        raise RuntimeError("The selected research login cannot discover active projects.") from None
        except psycopg.Error:
            raise RuntimeError(f"Selected primary database rejected the existing {name} login.") from None
        if identity != (DATABASE, user, False):
            raise PermissionError(f"Unexpected selected primary database identity for {name}.")

    if not re.fullmatch(r'[\w.:/-]{1,120}', issuer):
        raise RuntimeError('Existing local issuer is not eligible for startup')
    if q(f"""select count(*) from ar.memberships m join ar.users u on u.id=m.user_id
           where m.workspace_id='{workspace}' and m.role='owner' and u.issuer='{issuer}' and u.subject='dev-user'""")!='1':
        raise RuntimeError('Expected unique clone-only lab ownership')
    python_research_env = {}
    PRIMARY_PYTHON_STORAGE_TICK = None
    if auto_python:
        if phase_python:
            raise RuntimeError('Use either legacy Python or approved shared enrollment, not both')
        from research.development.configuration import load_dev_settings
        from research.development.python_storage_startup import (
            build_owner_reference_staging_reader, prepare_python_storage_startup,
        )
        from research.development.python_commissioning import explicit_python_scopes
        from research.development.reusable_python_policy import reusable_policies
        from research.persistence.execution_profiles import ExecutionProfiles
        from research.persistence.restricted_transport import RestrictedTransport
        from research.persistence.runtime_catalog import RuntimeCatalog

        def scope_connector(name, role=None):
            def open_scope():
                connection = psycopg.connect(worker_dsn(name), connect_timeout=4, autocommit=True)
                if role is not None:
                    try:
                        connection.execute('SET ROLE ar_control')
                    except BaseException:
                        connection.close()
                        raise
                return connection
            return open_scope

        evaluate = scope_connector('eval')
        discover = scope_connector('discover', 'ar_control')
        approval_flags = dict(old)
        review_scopes = explicit_python_scopes(approval_flags)
        from research.development.reference_staging import configured_reference_scope

        staging_scope = configured_reference_scope(approval_flags)
        if staging_scope is not None and staging_scope not in review_scopes:
            raise PermissionError("Reference staging requires an explicitly approved Python review scope.")
        if review_scopes:
            python_env['RECURSION_PYTHON_PROJECT_SCOPES'] = approval_flags['RECURSION_PYTHON_PROJECT_SCOPES']
        approval_flags.pop('RECURSION_ENABLE_NUMERIC_IMPORT', None)
        if numeric_import_enabled:
            importer_dsn = worker_dsn('import')
            try:
                with psycopg.connect(importer_dsn, autocommit=True, connect_timeout=4) as probe:
                    with probe.transaction(), probe.cursor() as cursor:
                        from research.evaluation.private_import import _importer_scope
                        _importer_scope(cursor, UUID(REGULAR_WORKSPACE))
            except Exception:
                raise RuntimeError('The existing primary importer login could not be verified') from None
            numeric_import_env = {'RECURSION_ENABLE_NUMERIC_IMPORT':'1',
                                  'RECURSION_PRIVATE_IMPORT_DSN':importer_dsn,
                                  'RECURSION_NUMERIC_IMPORT_WORKSPACES':old.get('RECURSION_NUMERIC_IMPORT_WORKSPACES','')}
            approval_flags['RECURSION_ENABLE_NUMERIC_IMPORT'] = '1'
        approval_flags['RECURSION_ENABLE_PHASE1_PYTHON'] = '1'
        approval_flags['RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON'] = '1'
        approval_flags['RECURSION_ENABLE_EXECUTION_MANIFEST_PUBLICATION'] = '1'
        settings = load_dev_settings(root)

        def current_policy():
            policy_file = home / 'reusable-python-policies.dpapi'
            try:
                size = OwnerPilotReplayStore._file(policy_file).st_size
            except FileNotFoundError:
                return {}
            if not 0 < size <= 300_000:
                raise RuntimeError('Invalid protected Python evaluator policy')
            sealed = policy_file.read_bytes()
            if not 0 < len(sealed) <= 300_000:
                raise RuntimeError('Invalid bounded protected Python evaluator policy')
            by_scope = {}
            for policy in reusable_policies(_dpapi(sealed, decrypt=True).decode('utf-8')):
                by_scope.setdefault(policy.scope, []).append(policy)
            return by_scope

        def approved_plan_requests(scope):
            with discover() as connection, connection.transaction(), connection.cursor() as cursor:
                cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(scope.workspace_id),))
                cursor.execute("SELECT to_regprocedure('ar.python_plan_review_view(uuid,uuid,uuid,text)') IS NOT NULL")
                if cursor.fetchone() != (True,):
                    return ()
                cursor.execute("""
                    SELECT i.id,i.plan_sha256,v.status,v.requested_at
                    FROM ar.research_intakes i
                    CROSS JOIN LATERAL ar.python_plan_review_view(i.workspace_id,i.project_id,i.id,i.plan_sha256) v
                    WHERE (i.workspace_id,i.project_id)=(%s,%s)
                      AND i.plan->'python_evaluation_draft'='true'::jsonb
                      AND v.status IN ('pending','approved')
                      AND NOT EXISTS (SELECT FROM ar.research_intakes n
                          WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(i.workspace_id,i.project_id,i.id))
                    ORDER BY i.id LIMIT 20
                """, (scope.workspace_id, scope.project_id))
                return cursor.fetchall()

        def owner_runtime_review():
            from datetime import datetime, timedelta
            from research.development.local_runtime_review import REVIEWER
            from research.experiments.runtime_catalog import RuntimeManifest

            path = home / 'local-runtime-review.dpapi'
            try:
                info = OwnerPilotReplayStore._file(path)
            except FileNotFoundError:
                return None
            if not 0 < info.st_size <= 48 * 1024:
                raise PermissionError('Invalid owner-local runtime review envelope')
            with path.open('rb') as stream:
                sealed = stream.read(48 * 1024 + 1)
            if not 0 < len(sealed) <= 48 * 1024:
                raise PermissionError('Invalid bounded runtime review envelope')
            packet = json.loads(_dpapi(sealed, decrypt=True))
            if (type(packet) is not dict
                    or set(packet) != {'version', 'workspace_id', 'requests_after', 'runtime_sha256', 'manifest', 'password'}
                    or type(packet['version']) is not int or packet['version'] != 1
                    or packet['workspace_id'] != REGULAR_WORKSPACE
                    or type(packet['password']) is not str or not 16 <= len(packet['password']) <= 128
                    or not packet['password'].isprintable()):
                raise PermissionError('Invalid owner-local runtime review policy')
            after = datetime.fromisoformat(packet['requests_after'])
            manifest = RuntimeManifest.model_validate_json(json.dumps(packet['manifest'], allow_nan=False))
            if (after.utcoffset() != timedelta(0) or packet['manifest'] != manifest.canonical
                    or manifest.digest != packet['runtime_sha256']):
                raise PermissionError('An exact canonical runtime and UTC review cutoff are required')

            def reviewer():
                dsn = make_conninfo(worker_dsn('discover'), user=REVIEWER, password=packet['password'])
                return psycopg.connect(dsn, autocommit=True, connect_timeout=4)

            return after, manifest, reviewer

        def native_python_cache_ready(image_ref):
            # Use the same pinned SDK and cache directory as the existing runner.
            # This short-lived probe only calls Image.get. No pull or guest launch.
            sdk = root / '.local/microsandbox-0.8.4-trial'
            probe_env = {k: v for k,v in os.environ.items() if k.upper() in allow}
            probe_env.update(PYTHONPATH=os.pathsep.join(str(p.resolve(strict=True))
                             for p in (root / 'src', sdk / 'venv/Lib/site-packages')),
                             MSB_HOME=str((sdk / 'home').resolve(strict=True)))
            probe = (
                "import asyncio, sys; import microsandbox; "
                "from research.experiments.microsandbox_local import MicrosandboxLocal, cached_python_image_ready; "
                "MicrosandboxLocal(approved_image=lambda _: False); "
                "sys.exit(0 if asyncio.run(cached_python_image_ready(microsandbox, sys.argv[1])) else 1)"
            )
            return s.run([sys.executable, '-B', '-c', probe, image_ref], cwd=root, env=probe_env,
                         stdout=s.DEVNULL, stderr=s.DEVNULL, timeout=6, creationflags=s.CREATE_NO_WINDOW).returncode == 0

        def refresh_storage():
            from research.development.local_runtime_review import review_local_python_runtime
            by_scope = current_policy()
            try:
                runtime_review = owner_runtime_review()
            except Exception:
                # Bad reviewer configuration must not break unrelated imports.
                print('Owner-local Python runtime review deferred (protected configuration).', file=sys.stderr)
                runtime_review = None
            attempts = 2

            def cache_on_budget(image_ref):
                nonlocal attempts
                if not attempts:
                    return False
                attempts -= 1
                return native_python_cache_ready(image_ref)

            def approve_storage(scope):
                requests = approved_plan_requests(scope)
                exact_runtime_scope = scope if scope in review_scopes else None
                if (str(scope.workspace_id) == REGULAR_WORKSPACE or exact_runtime_scope is not None) and runtime_review is not None and attempts and any(
                    status == 'pending' and requested_at >= runtime_review[0]
                    for _, _, status, requested_at in requests
                ):
                    after, manifest, reviewer = runtime_review
                    try:
                        review_local_python_runtime(scope, after=after, manifest=manifest,
                            control_connect=discover, review_connect=reviewer, cached=cache_on_budget,
                            exact_scope=exact_runtime_scope)
                    except Exception:
                        # Never log driver exceptions or decrypted commissioning data.
                        print('Owner-local Python runtime review deferred (reviewer or cache unavailable).', file=sys.stderr)
                # Provisional credentials are only to independently verify a
                # frozen development package, never an execution approval.
                from research.persistence.object_result_transport import ObjectResultTransport
                from research.persistence.python_evaluation_packages import (
                    approved_package_policy, reviewable_package_storage_ready, work_reusable_python_package,
                )
                review_transport = ObjectResultTransport(evaluate, scope)
                if (reviewable_package_storage_ready(review_transport)
                        or work_reusable_python_package(review_transport, storage_probe=True)):
                    return True
                if not requests:
                    return False
                with RestrictedTransport(evaluate, scope)._transaction(evaluating=True) as cursor:
                    for plan, plan_sha, status, _ in requests:
                        if status == 'approved':
                            package = approved_package_policy(cursor, scope, plan, plan_sha)
                            if package is not None and RuntimeCatalog.match_environment(cursor, scope, package.environment):
                                return True
                    for policy in by_scope.get(scope, ()):
                        slug, rev, digest = policy.baseline_profile
                        profile = ExecutionProfiles.resolve(cursor, scope, slug, rev)
                        if not (profile and profile.get('contract_sha256') == digest
                                and profile.get('execution_adapter') == 'research-python-v2'
                                and profile.get('evaluator_adapter') == 'numeric-metrics'
                                and profile.get('environment_sha256') == policy.environment.environment_sha256
                                and RuntimeCatalog.match_environment(cursor, scope, policy.environment)):
                            continue
                        for plan, plan_sha, status, _ in requests:
                            if status == 'pending':
                                return True  # package is approved; no permission to run until independent decision
                            cursor.execute("""
                                SELECT ar.python_plan_review_allows_baseline(%s,%s,%s,%s,%s,%s,%s)
                            """, (scope.workspace_id, scope.project_id, plan, plan_sha, slug, rev, digest))
                            if cursor.fetchone() == (True,):
                                return True
                return False

            from research.development.python_baseline_setup import prepare_owner_python_reference
            from research.development.scoped_lab_python import _scoped_store, build_s3_client
            from research.persistence.python_baseline_publication import (
                publish_python_baseline, settle_python_baseline_package,
            )

            setup = {}
            def review_reference(scope):
                if len(setup) >= 2:
                    return False
                try:
                    api_reader = _scoped_store('baseline-source', scope,
                        (keys['storage_api']['user'], keys['storage_api']['password']), build_s3_client)
                    pending = prepare_owner_python_reference(discover, evaluate, scope, source_store=api_reader,
                                                             cached=cache_on_budget, approved_scopes=review_scopes,
                                                             reference_source_reader=lambda exact_scope:
                                                                 build_owner_reference_staging_reader(
                                                                     home, approval_flags, exact_scope, build_s3_client))
                except Exception as exc:
                    print(f'Owner-local reference setup deferred ({type(exc).__name__}).', file=sys.stderr)
                    return False
                if pending is None:
                    return False
                setup[scope] = pending
                return True

            storage = prepare_python_storage_startup(
                root=root, owner_home=home, settings=settings, environ=approval_flags,
                dsn=worker_dsn('discover'), discover_connect=discover, approve_scope=approve_storage,
                prepare_baseline_scope=review_reference,
            )
            if storage is None:
                return None
            for scope, (transport, prepared) in setup.items():
                pair = storage.owner_baseline_writer(scope)
                if pair is None:
                    continue
                try:
                    writer = _scoped_store('baseline-writer', scope, pair, build_s3_client)
                    receipts = publish_python_baseline(transport, prepared=prepared, manifest_store=writer)
                    if receipts is not None:
                        reader = _scoped_store('baseline-reader', scope, pair, build_s3_client)
                        settle_python_baseline_package(discover, prepared=prepared, artifacts=receipts, manifest_reader=reader)
                except Exception as exc:
                    print(f'Owner-local reference publication or settlement deferred ({type(exc).__name__}).', file=sys.stderr)
            return storage

        enrollment = refresh_storage()
        if enrollment is not None and enrollment.hot_public:
            PRIMARY_PYTHON_STORAGE_TICK = refresh_storage
        if enrollment is not None:
            python_env.update(enrollment.public_launch_environment())
            # Arm the resolver even when the first project is still awaiting review.
            # Only a fresh scoped generation plus active membership grants readiness.
            if enrollment.hot_public:
                python_env['RECURSION_ENABLE_PHASE1_PYTHON'] = '1'
            if review_scopes:
                python_api_env = dict(enrollment.worker_launch_environment('api'))
                if staging_scope is not None:
                    python_api_env['RECURSION_REFERENCE_STAGING_PROJECT_SCOPE'] = (
                        f'{staging_scope.workspace_id}/{staging_scope.project_id}'
                    )
            if enrollment.projects or enrollment.hot_public or numeric_import_env:
                python_env['RECURSION_ENABLE_PYTHON_RUNTIME_ROUTING'] = '1'
                if old.get('RECURSION_ENABLE_WORKSPACE_GUEST_CHECKS') == '1':
                    python_env['RECURSION_ENABLE_WORKSPACE_GUEST_CHECKS'] = '1'
                for lane in ('runner','evaluation'):
                    python_role_env[lane].update(python_env | enrollment.worker_launch_environment(lane))
                python_research_env = enrollment.worker_launch_environment('research')
    env={k:v for k,v in os.environ.items() if k.upper() in allow}
    env['RECURSION_ENABLE_NUMERIC_IMPORT'] = '1' if numeric_import_enabled else '0'
    # The API reconciles setup only in the same import workspaces as the worker.
    env['RECURSION_NUMERIC_IMPORT_WORKSPACES'] = numeric_import_env.get('RECURSION_NUMERIC_IMPORT_WORKSPACES', '')
    env['RECURSION_DATASET_PUBLIC_HOSTS']=old.get('RECURSION_DATASET_PUBLIC_HOSTS','')
    env['RECURSION_PUBLIC_DATASET_BUNDLES']=old.get('RECURSION_PUBLIC_DATASET_BUNDLES','[]')
    env['RECURSION_MOVIELENS_RESEARCH_WORKSPACE']=old.get('RECURSION_MOVIELENS_RESEARCH_WORKSPACE','')
    env.update(RECURSION_API_REPORT_CATALOG_DSN=worker_dsn('api'),
        RECURSION_API_S3_ENDPOINT='http://127.0.0.1:19000',RECURSION_API_S3_ACCESS_KEY=keys['storage_api']['user'],
        RECURSION_API_S3_SECRET_KEY=keys['storage_api']['password'],RECURSION_API_JWT_SECRET=jwt_secret,
        RECURSION_API_JWT_ISSUER=issuer,RECURSION_API_JWT_AUDIENCE=old['RECURSION_API_JWT_AUDIENCE'],
        RECURSION_ENVIRONMENT='development',RECURSION_MODEL_MODE='fake',RECURSION_LOCAL_SIGN_IN='1',
        RECURSION_API_HOST='127.0.0.1',RECURSION_API_PORT='18000',
        PYTHONPATH=os.pathsep.join(str(path) for path in (root / 'src', root)),PYTHONDONTWRITEBYTECODE='1')
    # Shared process roles use the same project scope and separately authenticated endpoints.
    if interpretation_tokens := old.get('RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS', '').strip():
        model['RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS'] = interpretation_tokens
    model.update(RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS='1',RECURSION_ENABLE_REHEARSAL_LOCAL_OBJECTIVE_MODELS='1',
                 RECURSION_REHEARSAL_POSTGRES_PORT=str(port),RECURSION_REHEARSAL_WORKSPACE_ID=workspace,
                 RECURSION_ENABLE_REPOSITORY_FIXTURE='1',RECURSION_ENABLE_QUEUED_REPOSITORY_INTAKE='1', RECURSION_ENABLE_REGISTERED_RESTRICTED_CONTRACTS='1',
                 RECURSION_ENABLE_HOSTED_EMBEDDINGS='0',RECURSION_OBJECTIVE_PUBLIC_HOSTS=old.get('RECURSION_OBJECTIVE_PUBLIC_HOSTS',''))
    model['RECURSION_WEB_SEARCH_PROVIDER'] = old.get('RECURSION_WEB_SEARCH_PROVIDER', '')
    model['RECURSION_PDFTOTEXT'] = old.get('RECURSION_PDFTOTEXT', '')
    def search_env(r):
        return dict(RECURSION_KNOWLEDGE_OPENSEARCH_URL='https://127.0.0.1:19200',
            RECURSION_KNOWLEDGE_OPENSEARCH_USERNAME=keys[r]['user'],RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD=keys[r]['password'],
            RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE=str(ca))
    def storage_env(r):
        return dict(RECURSION_API_S3_ENDPOINT='http://127.0.0.1:19000',
            RECURSION_API_S3_ACCESS_KEY=keys[r]['user'],RECURSION_API_S3_SECRET_KEY=keys[r]['password'])
    knowledge_marker = home / 'regular-knowledge-ready.json'
    regular_knowledge = {}
    if knowledge_marker.exists():
        if OwnerPilotReplayStore._file(knowledge_marker).st_size > 512 or json.loads(
            knowledge_marker.read_text(encoding='utf-8')
        ) != {'workspace_id': REGULAR_WORKSPACE, 'namespace': 'project-knowledge-v1'}:
            raise RuntimeError('Invalid regular-workspace knowledge commissioning marker')
        regular_knowledge = {'RECURSION_ENABLE_PROMOTED_REGULAR_KNOWLEDGE':'1'}
    sj_marker = home / 'sj-knowledge-ready.json'
    if sj_marker.exists():
        if OwnerPilotReplayStore._file(sj_marker).st_size > 512 or json.loads(
            sj_marker.read_text(encoding='utf-8')
        ) != {'workspace_id': SJ_KNOWLEDGE_WORKSPACE, 'namespace': 'project-knowledge-v1'}:
            raise RuntimeError('Invalid SJ_Test document commissioning marker')
        regular_knowledge = {'RECURSION_ENABLE_SJ_KNOWLEDGE':'1'}
    # Owner commissioning follows separately verified, exact MinIO/OpenSearch grants.
    marker = home / "commissioned-knowledge-workspaces.json"
    if marker.exists():
        from .primary_profile import regular_knowledge_workspaces

        if OwnerPilotReplayStore._file(marker).st_size > 2048:
            raise RuntimeError("Oversized knowledge commissioning marker")
        configured = {"RECURSION_COMMISSIONED_KNOWLEDGE_WORKSPACES": marker.read_text(encoding="utf-8")}
        regular_knowledge_workspaces(configured)
        regular_knowledge.update(configured)
    env.update(model | search_env('search_api') | {'KAFKA_ENABLED':'0'} | python_env | python_api_env | regular_knowledge)
    stage_setting = "RECURSION_REFERENCE_STAGING_PROJECT_SCOPE"
    if old.get(stage_setting):
        from .reference_staging import build_reference_staging_writer
        from ..api.bootstrap import build_s3_client

        forwarded = env.get(stage_setting) == old[stage_setting]
        writer_valid = False
        if forwarded:
            try:
                # Construct the local client exactly as the API will. This
                # confirms delivery and the scoped client gate without S3 I/O.
                writer_valid = build_reference_staging_writer(env, build_s3_client) is not None
            except Exception:
                pass  # Never log provider error text or the protected launch environment.
        print(f"Reference staging launch: selector_present=true "
              f"selector_forwarded={str(forwarded).lower()} "
              f"writer_delivery_valid={str(writer_valid).lower()}", file=sys.stderr)
    # Pass scope IDs only. The independent evaluator never receives the research login.
    from ..persistence.research_worker_scopes import shared_research_scopes

    def research_connection():
        return psycopg.connect(worker_dsn('research'), connect_timeout=4, autocommit=True)

    fixture_workspaces = sorted({str(scope.workspace_id) for scope in shared_research_scopes(research_connection)})
    worker_base={k:v for k,v in env.items() if k.upper() in allow or k in {'PYTHONPATH','PYTHONDONTWRITEBYTECODE'}}
    # Reuse the existing Postgres saver but this role and schema exist only on the clone.
    checkpoint_dsn = make_conninfo(worker_dsn('checkpoint'), options='-c search_path=lab_checkpoints -c default_transaction_read_only=off')
    checkpoint_lib = str((root/'.local/langgraph-pg-acceptance').resolve(strict=True))
    # Check the existing checkpoint store without running setup or migrations at startup.
    with psycopg.connect(checkpoint_dsn, connect_timeout=4, autocommit=True) as connection:
        if connection.execute("SELECT to_regclass('lab_checkpoints.checkpoints') IS NOT NULL").fetchone() != (True,):
            raise RuntimeError('The selected primary checkpoint store is not initialized.')
    worker_base['PYTHONPATH'] += os.pathsep + checkpoint_lib
    research_env=worker_base|model|python_env|python_research_env|regular_knowledge|search_env('search_api')|storage_env('storage_ingest')|dict(
        RECURSION_API_REPORT_CATALOG_DSN=worker_dsn('research'),RECURSION_RESEARCH_CHECKPOINT_DSN=checkpoint_dsn,
        RECURSION_ENVIRONMENT='development',RECURSION_API_HOST='127.0.0.1',RECURSION_MODEL_MODE='fake',KAFKA_ENABLED='0',
        RECURSION_ENABLE_PROMOTED_REGULAR_RESEARCH='1')
    for setting in ('RECURSION_WEB_SEARCH_PROVIDER', 'RECURSION_BRAVE_SEARCH_API_KEY'):
        if old.get(setting):
            research_env[setting] = old[setting]
    knowledge_env=worker_base|regular_knowledge|search_env('search_ingest')|storage_env('storage_ingest')|dict(
        RECURSION_KNOWLEDGE_DSN=worker_dsn('knowledge'),RECURSION_ENVIRONMENT='development',
        RECURSION_MODEL_MODE='fake',RECURSION_ENABLE_HOSTED_EMBEDDINGS='0')
    exec_base=worker_base|dict(LAB_DISCOVERY_DSN=worker_dsn('discover'),LAB_WORKSPACE=workspace, RECURSION_ENABLE_REGISTERED_RESTRICTED_CONTRACTS='1',
        RECURSION_RESTRICTED_PYTHON_IMAGE='docker.io/library/python@sha256:dae4bd7a37c5dfcd792f5494849d2f85c30148079b6560fca8f87446eb3352c3',
        MSB_HOME=str((root/'.local/microsandbox-0.8.4-trial/home').resolve(strict=True)))
    exec_base['PYTHONPATH']+=';'+str((root/'.local/microsandbox-0.8.4-trial/venv/Lib/site-packages').resolve(strict=True))

    return {
        "PRIMARY_DB_PORT": port,
        "PRIMARY_REVISION": revision,
        "PRIMARY_API_ENV": env,
        "PRIMARY_API_APP": "research.api.primary_app:create",
        "PRIMARY_PYTHON_STORAGE_TICK": PRIMARY_PYTHON_STORAGE_TICK,
        "PRIMARY_WORKERS": (
            ("knowledge", ["-m", "workers.api.main", "--knowledge-worker", "--shared-projects",
                           "--workspace-id", workspace], knowledge_env),
            ("research", ["-m", "workers.api.main", "--repository-fixture-worker", "--shared-projects",
                          "--workspace-id", workspace], research_env),
            ("execution", ["-m", "workers.execution.primary_service", "execution"],
             exec_base | python_role_env["runner"] | {"LAB_EXECUTION_DSN": worker_dsn("exec")}),
            ("evaluation", ["-m", "workers.execution.primary_service", "evaluation"],
             exec_base | python_role_env["evaluation"] | numeric_import_env | {
                 "LAB_EVALUATION_DSN": worker_dsn("eval"),
                 "LAB_FIXTURE_WORKSPACES": ",".join(fixture_workspaces)}),
        ),
    }
