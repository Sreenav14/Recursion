"""Per-project storage and catalog adapters for isolated Python worker commissioning."""

import re
from uuid import UUID

from ..api.bootstrap import build_s3_client
from ..api.object_storage import MinioObjectStorage
from ..kernel import Scope, fingerprint
from ..persistence.restricted_transport import RestrictedTransport
from ..persistence.runtime_catalog import RuntimeCatalog

_ENDPOINT = "http://127.0.0.1:19000"
_DIGEST = r"[0-9a-f]{64}"
_ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


def storage_request_allowed(role, scope, operation, params):
    if type(scope) is not Scope or operation not in ("GetObject", "HeadObject", "PutObject"):
        return False
    w, p = str(scope.workspace_id), str(scope.project_id)
    end = params.get("Key")
    bucket = params.get("Bucket")
    if not isinstance(end, str) or len(end) > 500:
        return False
    version = params.get("VersionId")
    immutable = isinstance(version, str) and 0 < len(version) <= 1024 and version.isprintable() and version.lower() != "null"
    feature = bucket == "ar-sources" and re.fullmatch(rf"research-features/{w}/{p}/{_ID}/{_ID}/{_DIGEST}", end)
    output = bucket == "ar-artifacts" and re.fullmatch(rf"research-results/{w}/{p}/{_ID}/(predictions|models)/{_DIGEST}", end)
    cases = bucket == "ar-benchmarks" and re.fullmatch(rf"research-development-cases/{w}/{p}/{_ID}/{_DIGEST}", end)
    manifest = (bucket == "ar-artifacts" and
                re.fullmatch(rf"{w}/{p}/execution-manifests/{_ID}/{_DIGEST}/{_DIGEST}[.]json", end))
    baseline = (bucket == "ar-artifacts" and re.fullmatch(
        rf"{w}/{p}/execution-manifests/{_ID}/baseline-v1/{_DIGEST}/"
        rf"(?:execution_manifest|execution_environment)/{_DIGEST}[.]json", end))
    if role in ("reference-stage-writer", "reference-stage-reader"):
        staged = bucket == "ar-artifacts" and re.fullmatch(rf"{w}/{p}/reference-workspaces/{_DIGEST}", end)
        return bool(staged and ((role == "reference-stage-writer" and operation == "PutObject" and version is None)
                                or (role == "reference-stage-reader" and operation == "GetObject" and immutable)))
    if role == "baseline-writer":
        return bool(baseline and (operation in ("PutObject", "HeadObject") or (operation == "GetObject" and immutable)))
    if role == "baseline-reader":
        return bool(baseline and operation == "GetObject" and immutable)
    if role == "baseline-source":
        return (bucket == "ar-artifacts" and operation == "GetObject" and immutable
                and re.fullmatch(rf"{w}/{p}/manual/{_DIGEST}", end) is not None)
    if role == "feature-reader":
        return bool(feature and operation == "GetObject" and immutable)
    if role in ("feature-import", "case-import"):
        allowed = feature if role == "feature-import" else cases
        return bool(allowed and (operation in ("PutObject", "HeadObject")
                                 or (operation == "GetObject" and immutable)))
    if role == "manifest-writer":
        return bool(manifest and (operation in ("PutObject", "HeadObject") or (operation == "GetObject" and immutable)))
    if role == "manifest-reader":
        return bool(manifest and operation == "GetObject" and immutable)
    if role == "runner":
        return bool((feature and operation == "GetObject" and immutable)
                    or (output and (operation == "PutObject" or operation == "HeadObject"
                                    or (operation == "GetObject" and immutable))))
    if role == "prediction":
        return bool(output and output.group(1) == "predictions" and operation == "GetObject" and immutable)
    if role == "cases":
        return bool(cases and operation == "GetObject" and immutable)
    return False


def _scoped_client(role, scope, credentials, client_factory):
    client = client_factory(_ENDPOINT, *credentials, read_timeout=4, max_attempts=1)
    if client.meta.endpoint_url != _ENDPOINT:
        raise PermissionError("Expected the existing local lab MinIO endpoint")

    def guard(params, model, **_):
        if not storage_request_allowed(role, scope, model.name, params):
            raise PermissionError("Object operation is outside the enrolled Python worker scope")

    client.meta.events.register("before-parameter-build.s3.*", guard)
    return client


def _scoped_store(role, scope, credentials, client_factory):
    return MinioObjectStorage(_scoped_client(role, scope, credentials, client_factory))


def commissioned_python_options(*, workspace_id, connect, evaluating, environ, client_factory=build_s3_client):
    """Bind one explicitly enrolled scope per service; default launch is unchanged."""
    project = environ.get("LAB_PHASE1_PROJECT_ID")
    if not project:
        return {}
    if type(workspace_id) is not UUID or type(evaluating) is not bool or not callable(connect):
        raise TypeError("Expected the lab workspace and its separate worker connector")
    allowed = Scope(workspace_id=workspace_id, project_id=UUID(project))
    role_keys = ("prediction", "cases") if evaluating else ("runner",)
    supplied = {}
    for role in ("runner", "prediction", "cases"):
        stem = "LAB_PHASE1_" + role.upper()
        pair = (environ.get(stem + "_ACCESS_KEY"), environ.get(stem + "_SECRET_KEY"))
        if role in role_keys:
            if not all(isinstance(item, str) and item.strip() and len(item) <= 128 for item in pair):
                raise PermissionError("Enrolled Python worker needs its dedicated MinIO identity")
            supplied[role] = pair
        elif any(pair):
            raise PermissionError("Python worker received another role's credentials")
    if evaluating and any(a == b for a, b in zip(supplied["prediction"], supplied["cases"], strict=True)):
        raise PermissionError("Prediction and evaluator case identities must differ")

    def eligible(scope):
        return type(scope) is Scope and scope == allowed

    def require_scope(scope):
        if not eligible(scope):
            raise PermissionError("Python worker scope was not enrolled")

    def image_for_scope(scope, request=None):
        require_scope(scope)
        with RestrictedTransport(connect, scope)._transaction(evaluating=evaluating) as cursor:
            if request is None:
                return RuntimeCatalog.select_image(cursor, scope)
            match = RuntimeCatalog.select_python(cursor, scope, request)
            return match[1].image_ref if match is not None else None

    def images_for_scope(scope):
        require_scope(scope)
        with RestrictedTransport(connect, scope)._transaction(evaluating=evaluating) as cursor:
            return RuntimeCatalog.python_images(cursor, scope)

    def approved_image(scope, ref):
        require_scope(scope)
        with RestrictedTransport(connect, scope)._transaction(evaluating=evaluating) as cursor:
            return RuntimeCatalog.approved_image(cursor, scope, ref)

    def approved_environment(cursor, scope, environment):
        require_scope(scope)
        return RuntimeCatalog.match_environment(cursor, scope, environment)

    def stores(scope):
        require_scope(scope)
        results = tuple(_scoped_store(role, scope, supplied[role], client_factory) for role in role_keys)
        return results if evaluating else results[0]

    opts = dict(object_eligible=eligible, object_image_for_scope=image_for_scope,
                object_approved_environment=approved_environment)
    if environ.get("RECURSION_ENABLE_PYTHON_RUNTIME_ROUTING") == "1":
        opts["object_images_for_scope"] = images_for_scope
    if evaluating:
        return opts | dict(object_stores_for_scope=stores)

    def workspace_checks(scope):
        require_scope(scope)
        from ..persistence.workspace_guest_checks import WorkspaceGuestChecks

        return WorkspaceGuestChecks(connect, scope)

    if environ.get("RECURSION_ENABLE_WORKSPACE_GUEST_CHECKS") == "1":
        opts["workspace_checks_for_scope"] = workspace_checks
    return opts | dict(object_store_for_scope=stores, approved_image=approved_image)



def shared_python_options(*, discover_connect, connect, evaluating, environ, dsn,
                          client_factory=build_s3_client):
    """Build role-separated adapters for exact independently commissioned projects."""
    import json

    from ..evaluation.registered_decision_contract import LAB_WORKSPACE_ID
    from ..persistence.research_worker_scopes import active_project_scopes
    from .primary_profile import REGULAR_NEW_PROJECTS_SINCE, REGULAR_WORKSPACE
    from .python_commissioning import (
        active_exact_python_scopes, commissioned_python_scopes, import_scope_key, published_python_scopes,
    )

    from .python_storage_live import hot_python_role_environment

    regular_workspace = UUID(REGULAR_WORKSPACE)
    lane = "evaluation" if evaluating else "runner"
    names = ("prediction", "cases") if evaluating else ("runner",)
    hot = "RECURSION_PYTHON_HOT_STORAGE_FILE" in environ

    def load(role_env):
        exact = published_python_scopes(role_env)
        commissioned = frozenset(scope for scope in commissioned_python_scopes(role_env, dsn=dsn)
                                 if scope.workspace_id == regular_workspace or scope in exact)
        if not commissioned:
            return commissioned, {}, exact
        raw = role_env.get("RECURSION_PYTHON_ROLE_PROJECT_KEYS", "")
        if type(raw) is not str or not 0 < len(raw) <= 32_768:
            raise PermissionError("Expected protected project-specific credentials for the worker role")
        keys = json.loads(raw)
        if type(keys) is not dict or set(keys) != {import_scope_key(scope) for scope in commissioned}:
            raise PermissionError("Worker credentials must match exactly the commissioned projects")
        seen = set()
        for role_keys in keys.values():
            if type(role_keys) is not dict or set(role_keys) != set(names):
                raise PermissionError("Worker received credentials outside its role")
            for pair in role_keys.values():
                if (type(pair) is not list or len(pair) != 2 or
                        not all(type(item) is str and 0 < len(item.strip()) <= 128 for item in pair) or pair[0] in seen):
                    raise PermissionError("Each project and worker lane needs a separate identity")
                seen.add(pair[0])
        return commissioned, keys, exact

    static = None if hot else load(environ)
    if static is not None and not static[0]:
        return {}

    def snapshot():
        if static is not None:
            return static
        role_env = hot_python_role_environment(environ, lane)
        return load(role_env or {})

    def eligible(scope):
        return type(scope) is Scope and scope in snapshot()[0]

    def require_scope(scope):
        if type(scope) is not Scope:
            raise PermissionError("Expected a commissioned Python scope")
        commissioned, keys, _ = snapshot()
        if scope not in commissioned:
            raise PermissionError("Python worker scope was not commissioned")
        return keys[import_scope_key(scope)]

    def discover():
        commissioned, _, exact = snapshot()
        legacy = commissioned - exact
        if legacy:
            yield from (scope for scope in active_project_scopes(
                discover_connect, regular_workspace, created_since=REGULAR_NEW_PROJECTS_SINCE,
            ) if scope in legacy)
        if exact:
            # The existing lab loop already discovers the lab projects. Use
            # the same Python-only adapter for exact enrollment there.
            active = sorted(active_exact_python_scopes(discover_connect, exact, dsn=dsn), key=import_scope_key)
            yield from (scope for scope in active
                        if scope in commissioned and str(scope.workspace_id) != LAB_WORKSPACE_ID)

    def image_for_scope(scope, request=None):
        require_scope(scope)
        with RestrictedTransport(connect, scope)._transaction(evaluating=evaluating) as cursor:
            if request is None:
                return RuntimeCatalog.select_image(cursor, scope)
            match = RuntimeCatalog.select_python(cursor, scope, request)
            return match[1].image_ref if match is not None else None

    def images_for_scope(scope):
        require_scope(scope)
        with RestrictedTransport(connect, scope)._transaction(evaluating=evaluating) as cursor:
            return RuntimeCatalog.python_images(cursor, scope)

    def approved_image(scope, ref):
        require_scope(scope)
        with RestrictedTransport(connect, scope)._transaction(evaluating=evaluating) as cursor:
            return RuntimeCatalog.approved_image(cursor, scope, ref)

    def approved_environment(cursor, scope, environment):
        require_scope(scope)
        return RuntimeCatalog.match_environment(cursor, scope, environment)

    def stores(scope):
        roles = require_scope(scope)
        result = tuple(_scoped_store(role, scope, roles[role], client_factory) for role in names)
        return result if evaluating else result[0]

    options = dict(object_eligible=eligible, object_image_for_scope=image_for_scope,
                   object_approved_environment=approved_environment, additional_python_scopes=discover)
    if hot:
        options["object_storage_generation_for_scope"] = lambda scope: fingerprint(require_scope(scope))
    if environ.get("RECURSION_ENABLE_PYTHON_RUNTIME_ROUTING") == "1":
        options["object_images_for_scope"] = images_for_scope
    if evaluating:
        return options | dict(object_stores_for_scope=stores)

    def workspace_checks(scope):
        require_scope(scope)
        from ..persistence.workspace_guest_checks import WorkspaceGuestChecks

        return WorkspaceGuestChecks(connect, scope)

    if environ.get("RECURSION_ENABLE_WORKSPACE_GUEST_CHECKS") == "1":
        options["workspace_checks_for_scope"] = workspace_checks
    return options | dict(object_store_for_scope=stores, approved_image=approved_image)


def python_worker_options(*, workspace_id, discover_connect, connect, evaluating, environ, dsn):
    shared = shared_python_options(discover_connect=discover_connect, connect=connect, evaluating=evaluating,
                                   environ=environ, dsn=dsn)
    dedicated = commissioned_python_options(workspace_id=workspace_id, connect=connect,
                                             evaluating=evaluating, environ=environ)
    if not (shared and dedicated):
        return shared or dedicated

    def scoped(name):
        def choose(scope, *args):
            options = shared if shared["object_eligible"](scope) else dedicated
            return options[name](scope, *args)
        return choose

    def approved_environment(cursor, scope, environment):
        options = shared if shared["object_eligible"](scope) else dedicated
        return options["object_approved_environment"](cursor, scope, environment)

    options = {**shared,
               "object_eligible": lambda scope: shared["object_eligible"](scope) or dedicated["object_eligible"](scope),
               "object_approved_environment": approved_environment}
    if generation := shared.get("object_storage_generation_for_scope"):
        options["object_storage_generation_for_scope"] = (
            lambda scope: generation(scope) if shared["object_eligible"](scope) else "dedicated")
    for name in ("object_image_for_scope", "object_images_for_scope", "object_store_for_scope",
                 "object_stores_for_scope", "workspace_checks_for_scope", "approved_image"):
        if name in options and name in dedicated:
            options[name] = scoped(name)
    return options


def manifest_store_resolver(environ, *, role, client_factory=build_s3_client):
    """Return a per-project client only from the trusted launcher's role slice."""
    import json
    from .primary_profile import REGULAR_WORKSPACE
    from .python_commissioning import import_scope_key, published_python_scopes

    if role not in ("manifest-writer", "manifest-reader"):
        raise ValueError("Manifest access requires a dedicated service role")
    from .python_storage_live import hot_python_role_environment

    lane = "evaluation" if role == "manifest-writer" else "research"
    hot = "RECURSION_PYTHON_HOT_STORAGE_FILE" in environ

    def load(role_env):
        raw = role_env.get("RECURSION_PYTHON_MANIFEST_KEYS", "")
        exact = published_python_scopes(role_env)
        if not raw:
            return {}, exact
        if type(raw) is not str or len(raw) > 16_384:
            raise PermissionError("Invalid protected manifest scope mapping")
        keys = json.loads(raw)
        if type(keys) is not dict or len(keys) > 32:
            raise PermissionError("Invalid protected manifest scope mapping")
        identities = set()
        explicit_keys = {import_scope_key(scope) for scope in exact}
        for project, pair in keys.items():
            regular_key = re.fullmatch(_ID, project) and UUID(project).int
            if ((not regular_key and project not in explicit_keys) or type(pair) is not list or len(pair) != 2
                    or any(type(value) is not str or not 0 < len(value.strip()) <= 128 for value in pair)
                    or pair[0] in identities):
                raise PermissionError("Invalid protected manifest role identity")
            identities.add(pair[0])
        return keys, exact

    static = None if hot else load(environ)
    if static is not None and not static[0]:
        return None

    def stores(scope):
        if type(scope) is not Scope:
            return None
        keys, exact = static if static is not None else load(hot_python_role_environment(environ, lane) or {})
        if str(scope.workspace_id) != REGULAR_WORKSPACE and scope not in exact:
            return None
        pair = keys.get(import_scope_key(scope))
        return _scoped_store(role, scope, pair, client_factory) if pair is not None else None

    return stores


def development_import_tick(*, discover_connect, importer_connect, dsn, environ, client_factory=build_s3_client):
    """Poll scoped imports and describe queue capability, not proof of a write."""
    import json
    from contextlib import contextmanager
    from time import monotonic

    from ..evaluation.numeric_dataset_registration import ScopedDevelopmentPublisher
    from ..evaluation.private_import import _importer_scope, process_queued_import
    from ..persistence.staged_assets import StagedAssets
    from ..persistence.worker_health import WorkerHealth
    from itertools import chain
    from .python_commissioning import (
        active_exact_python_scopes, additional_import_scopes, discover_regular_python_projects,
        import_scope_key, published_python_scopes,
    )
    from .python_storage_live import hot_python_role_environment

    if environ.get("RECURSION_ENABLE_NUMERIC_IMPORT") != "1":
        return None
    if not callable(importer_connect) or importer_connect is discover_connect:
        raise PermissionError("Dataset import requires the separate trusted importer login")
    roles = ("feature-import", "case-import")
    cached = {}
    failed_storage_until = {}
    offset = 0

    def poll(stop):
        nonlocal offset
        if stop is not None and stop.is_set():
            return False
        hot = hot_python_role_environment(environ, "evaluation")
        protected = environ if hot is None else hot
        raw = protected.get("RECURSION_PYTHON_IMPORT_KEYS", "{}")
        if type(raw) is not str or len(raw) > 32_768:
            raise PermissionError("Invalid bounded Python dataset import credentials")
        keys = json.loads(raw)
        if type(keys) is not dict or len(keys) > 32:
            raise PermissionError("Invalid Python dataset import credentials")
        if not keys:
            cached.clear()
            failed_storage_until.clear()
            return False
        regular = discover_regular_python_projects(discover_connect, environ, dsn=dsn, import_only=True)
        extra = additional_import_scopes(discover_connect, environ, dsn=dsn) if environ.get("RECURSION_NUMERIC_IMPORT_WORKSPACES") else ()
        exact = {scope for scope in published_python_scopes(protected) if import_scope_key(scope) in keys}
        active = active_exact_python_scopes(discover_connect, exact, dsn=dsn) if exact else ()
        scopes = sorted({scope for scope in chain(regular, extra, active) if import_scope_key(scope) in keys},
                        key=import_scope_key)
        for scope in cached.keys() - set(scopes):
            del cached[scope]
            failed_storage_until.pop(scope, None)
        if not scopes:
            return False
        scope = scopes[offset % len(scopes)]
        offset += 1
        provided = keys[import_scope_key(scope)]
        if type(provided) is not dict or set(provided) != set(roles):
            raise PermissionError("Dataset import keys must be scoped to the two write lanes")
        pairs = tuple(provided[role] for role in roles)
        if (any(type(pair) is not list or len(pair) != 2 or
                   not all(type(value) is str and 0 < len(value.strip()) <= 128 for value in pair)
                   for pair in pairs)
                or pairs[0][0] == pairs[1][0] or pairs[0][1] == pairs[1][1]):
            raise PermissionError("Dataset feature and case identities must be distinct")

        @contextmanager
        def transaction():
            with importer_connect() as connection, connection.transaction(), connection.cursor() as cursor:
                _importer_scope(cursor, scope.workspace_id)
                yield cursor

        key = tuple(map(tuple, pairs))
        if scope not in cached or cached[scope][0] != key:
            stores = tuple(_scoped_store(role, scope, pair, client_factory) for role, pair in zip(roles, pairs, strict=True))
            publisher = ScopedDevelopmentPublisher(scope, *stores, StagedAssets(transaction, scope))
            cached[scope] = key, stores, publisher, WorkerHealth(transaction, scope, "numeric_import")
            failed_storage_until.pop(scope, None)
        _, stores, publisher, health = cached[scope]

        def observe_storage(verified):
            if verified:
                failed_storage_until.pop(scope, None)
            else:
                # Keep admitting worker retries, but do not advertise queue
                # readiness again on the next idle poll of this endpoint.
                failed_storage_until[scope] = monotonic() + 45

        try:
            with importer_connect() as connection:
                worked = process_queued_import(connection, None, workspace_id=scope.workspace_id,
                                               project_id=scope.project_id, numeric_publisher=publisher,
                                               on_numeric_storage_outcome=observe_storage)
            # MinIO's service health does not validate either scoped IAM lane.
            # Only the committed per-import 'ready' receipt proves publication.
            queue_ready = monotonic() >= failed_storage_until.get(scope, 0)
            health.record("ready" if queue_ready and all(store.service_ready() for store in stores) else "degraded")
            return worked
        except Exception:
            health.record("degraded")
            raise

    return poll
