"""Importable FastAPI application factory and shared runtime wiring."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager, nullcontext
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .app import create_app
from .auth import Hs256Verifier, sign_hs256_token
from .runtime_mode import ApiMode
from .settings import RuntimeSettings, load_settings, merge_environment, validate_api_settings
from .store import Store

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_PYTHON_PHASE1_PROCEDURES = (
    "ar.resolve_runtime_catalog(uuid,uuid,text)",
    "ar.next_reviewed_object_admission(uuid,uuid)",
    "ar.next_object_successor_review(uuid,uuid,uuid)",
)


def _python_phase1_available(env, objective_model_runtime, connect) -> bool:
    """Feature configuration must not advertise Python on a pre-Phase-1 database."""
    if (connect is None or not getattr(objective_model_runtime, "local_development", False)
            or env.get("RECURSION_ENABLE_REHEARSAL_LOCAL_OBJECTIVE_MODELS") != "1"
            or env.get("RECURSION_ENABLE_PHASE1_PYTHON") != "1"):
        return False
    try:
        with build_role_connector(connect, "control")() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT bool_and(to_regprocedure(signature) IS NOT NULL) "
                "FROM unnest(%s::text[]) AS procedures(signature)",
                (list(_PYTHON_PHASE1_PROCEDURES),),
            )
            available = cursor.fetchone() == (True,)
    except Exception as error:
        logging.warning("Python experiment schema preflight failed (%s).", type(error).__name__)
        return False
    if not available:
        logging.warning("Python experiments are disabled: the required review and revision schema is absent.")
    return available


def _is_loopback_hostname(host_header: str | None) -> bool:
    if not host_header:
        return False
    parsed = urlsplit(f"http://{host_header}")
    return (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


def _is_loopback_origin(origin_header: str | None) -> bool:
    if not origin_header:
        return False
    parsed = urlsplit(origin_header)
    return parsed.scheme == "http" and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


def _security_headers(response: JSONResponse) -> JSONResponse:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def register_local_session_routes(app: FastAPI, settings: RuntimeSettings) -> None:
    """Mount loopback-only server-side development session routes.

    Routes are excluded from the OpenAPI snapshot and never registered in
    container mode or when RECURSION_LOCAL_SIGN_IN is disabled.
    """
    if not settings.local_sign_in or settings.environment == "container":
        return

    allowed_clients = set(_LOOPBACK_HOSTS)
    if settings.environment == "test":
        allowed_clients.add("testclient")

    def _require_loopback(request: Request) -> JSONResponse | None:
        client_host = request.client.host if request.client else None
        if client_host not in allowed_clients or not _is_loopback_hostname(request.headers.get("host")):
            return _security_headers(JSONResponse(status_code=403, content={"detail": "Loopback access required."}))
        return None

    @app.get("/_local/session", include_in_schema=False)
    def local_session_status(request: Request):
        if denied := _require_loopback(request):
            return denied
        return _security_headers(JSONResponse(status_code=200, content={"enabled": True}))

    @app.post("/_local/session", include_in_schema=False)
    def local_session_issue(request: Request):
        if denied := _require_loopback(request):
            return denied
        if (
            request.headers.get("x-recursion-local-session") != "1"
            or not _is_loopback_origin(request.headers.get("origin"))
        ):
            return _security_headers(JSONResponse(status_code=403, content={"detail": "Invalid local session origin."}))
        token = sign_hs256_token(
            settings.jwt_secret,
            {
                "iss": settings.jwt_issuer,
                "aud": settings.jwt_audience,
                "sub": "dev-user",
                "name": "Dev User",
                "exp": int(time.time()) + 3600,
            },
        )
        return _security_headers(JSONResponse(status_code=200, content={"token": token}))


def build_s3_client(endpoint: str, access_key: str, secret_key: str, *, read_timeout: int = 10,
                    max_attempts: int | None = None):
    """Build a path-addressed SigV4 S3 client for MinIO."""
    from boto3 import client
    from botocore.config import Config

    return client(
        "s3",
        endpoint_url=endpoint,
        region_name="us-east-1",
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=5,
            read_timeout=read_timeout,
            retries={"total_max_attempts": max_attempts} if max_attempts is not None else None,
        ),
    )


def build_scoped_connector(dsn: str, *, error_message: str = "Use a dedicated report catalog login.") -> Callable[[], Any]:
    """Return a psycopg connection factory verifying the login is non-privileged."""
    import psycopg

    def connect():
        connection = psycopg.connect(dsn, autocommit=True, connect_timeout=5)
        try:
            if connection.execute("""
                SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
                FROM pg_roles WHERE rolname = session_user
            """).fetchone() != (False,):
                raise PermissionError(error_message)
        except BaseException:
            connection.close()
            raise
        return connection

    return connect


def build_role_connector(connect_base: Callable[[], Any], role: str) -> Callable[[], Any]:
    """Return a connection factory that immediately enters the scoped SQL role."""

    def connect_role():
        connection = connect_base()
        try:
            connection.execute("SET ROLE ar_research" if role == "research" else "SET ROLE ar_control")
        except BaseException:
            connection.close()
            raise
        return connection

    return connect_role


def build_configured_application(
    settings: RuntimeSettings,
    *,
    env: Mapping[str, str] | None = None,
    reference_feature_store=None,
    dataset_setup_transaction=nullcontext,
    dataset_setup_scope_resolver=None,
) -> FastAPI:
    """Compose the FastAPI application from validated RuntimeSettings."""
    validate_api_settings(settings)
    source_env = os.environ if env is None else env

    from ..campaigns import CampaignService
    from ..experiments.candidate import OpenSearchCandidateRanker
    from ..experiments.local_word_vectors import load_local_word_vectors
    from ..experiments.opensearch import OpenSearchOperator
    from .auth import Hs256Verifier
    from .durable_reports import PostgresReportCatalog
    from .object_storage import MinioObjectStorage

    from ..development.primary_profile import regular_knowledge_workspaces

    fresh_knowledge_workspace = regular_knowledge_workspaces(source_env)
    s3_client = None
    store = Store()
    if settings.api_mode is ApiMode.DURABLE and settings.storage.endpoint:
        s3_client = build_s3_client(
            settings.storage.endpoint,
            settings.storage.api_access_key,
            settings.storage.api_secret_key,
        )
        store = Store(
            objects=MinioObjectStorage(s3_client),
            fresh_knowledge_workspaces=fresh_knowledge_workspace,
        )

    ranker = None
    if settings.api_mode is ApiMode.DURABLE and settings.search.api_url:
        ranker = OpenSearchCandidateRanker(
            OpenSearchOperator(
                settings.search.api_url,
                settings.search.api_username,
                settings.search.api_password,
                ca_file=settings.search.ca_file or None,
            )
        )

    local_vectors = None
    if settings.api_mode is ApiMode.DURABLE and settings.models.local_retrieval_model:
        local_vectors = load_local_word_vectors({
            "RECURSION_LOCAL_RETRIEVAL_MODEL": settings.models.local_retrieval_model,
            "RECURSION_LOCAL_RETRIEVAL_SHA256": settings.models.local_retrieval_sha256,
        })

    report_catalog = None
    connect_base = None
    if settings.api_mode is ApiMode.DURABLE and settings.database.report_catalog_dsn:
        connect_base = build_scoped_connector(settings.database.report_catalog_dsn)
        report_catalog = PostgresReportCatalog(
            connect_base,
            semantic_profile=local_vectors.profile_id if local_vectors else None,
            source_store=reference_feature_store if reference_feature_store is not None else (
                store.objects if s3_client is not None else None),
            research_initiation_outbox=(source_env.get("RECURSION_RESEARCH_INITIATION_OUTBOX") == "1"
                                        or source_env.get("KAFKA_ENABLED", "").strip().lower() in ("1", "true")),
        )

    model_runtime = None
    objective_model_runtime = None
    runtime_path = settings.models.api_runtime_config or (
        settings.models.runtime_config if settings.models.mode == "litellm" else None)
    from .settings import local_objective_models_enabled

    if settings.api_mode is ApiMode.DURABLE and local_objective_models_enabled(source_env, settings.database.report_catalog_dsn):
        from ..intelligence.model_runtime import build_local_objective_runtime

        objective_model_runtime = build_local_objective_runtime(source_env)
    elif settings.api_mode is ApiMode.DURABLE and runtime_path:
        from ..intelligence.model_runtime import build_model_runtime, load_model_runtime_config
        from ..intelligence.postgres_quota import PostgresQuotaWindows

        quota = (
            PostgresQuotaWindows(build_role_connector(connect_base, "control"))
            if connect_base is not None
            else None
        )
        model_config = load_model_runtime_config(runtime_path, environ=source_env)
        objective_model_runtime = build_model_runtime(model_config, quota_windows=quota, environ=source_env)
        # The existing retrieval paths retain their own free-only admission.
        if model_config.spend_mode == "free_only":
            model_runtime = objective_model_runtime

    knowledge_index = None
    embedding_meter = None
    if settings.api_mode is ApiMode.DURABLE and (
        settings.search.knowledge_url or settings.models.enable_hosted_embeddings
    ):
        if not settings.search.knowledge_url or report_catalog is None:
            raise ValueError("Configure the knowledge OpenSearch URL and PostgreSQL catalog together.")
        from ..knowledge.opensearch import OpenSearchKnowledgeIndex

        embedder = local_vectors
        if settings.models.enable_hosted_embeddings:
            from ..knowledge.embedding_usage import ApprovedEmbeddingRoute, EmbeddingLimits, PostgresEmbeddingMeter
            from ..knowledge.embeddings import LiteLLMEmbedder

            if not settings.models.embedding_model:
                raise ValueError("Configure the exact hosted embedding model.")
            try:
                approval = ApprovedEmbeddingRoute.from_environment(source_env)
                limits = EmbeddingLimits.from_environment(source_env)
            except (KeyError, ValueError) as error:
                raise ValueError("Configure the hosted embedding approval and limits.") from error
            embedder = LiteLLMEmbedder(
                settings.models.embedding_model,
                api_base=settings.models.embedding_api_base or None,
                api_key=settings.models.embedding_api_key or None,
                response_model=approval.response_model,
            )
            embedding_meter = PostgresEmbeddingMeter(
                build_role_connector(connect_base, "control"),
                embedder,
                limits,
                approval=approval,
            )
        knowledge_index = OpenSearchKnowledgeIndex(
            OpenSearchOperator(
                settings.search.knowledge_url,
                settings.search.knowledge_username,
                settings.search.knowledge_password,
                ca_file=settings.search.ca_file or None,
            ),
            embedder,
            fresh_knowledge_workspaces=fresh_knowledge_workspace,
        )

    setup_sweep_enabled = (
        connect_base is not None and report_catalog is not None
        and source_env.get("RECURSION_ENABLE_NUMERIC_IMPORT") == "1"
        and (dataset_setup_scope_resolver is not None
             or _python_phase1_available(source_env, objective_model_runtime, connect_base))
    )

    def reconcile_pending_dataset_setups():
        from ..orchestration.dataset_setup import reconcile_dataset_setup

        connector = build_role_connector(connect_base, "control")
        scopes = set(active_commissioned_python_scopes(
            connector, source_env, dsn=settings.database.report_catalog_dsn,
        ) if dynamic_python_scope is not None else commissioned)
        if dataset_setup_scope_resolver is not None:
            scopes.update(dataset_setup_scope_resolver(connector))
        for scope in sorted(scopes, key=lambda item: (str(item.workspace_id), str(item.project_id))):
            try:
                with dataset_setup_transaction():
                    reconcile_dataset_setup(report_catalog, scope)
            except Exception as error:
                logging.warning("Dataset setup reconciliation paused (%s).", type(error).__name__)

    async def poll_dataset_setups(stopped: asyncio.Event):
        while not stopped.is_set():
            try:
                await asyncio.to_thread(reconcile_pending_dataset_setups)
            except Exception as error:
                logging.warning("Dataset setup scope discovery paused (%s).", type(error).__name__)
            try:
                await asyncio.wait_for(stopped.wait(), timeout=5)
            except TimeoutError:
                pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stopped = asyncio.Event()
        setup_task = asyncio.create_task(poll_dataset_setups(stopped)) if setup_sweep_enabled else None
        try:
            yield
        finally:
            stopped.set()
            if setup_task is not None:
                await setup_task
            if s3_client is not None:
                close = getattr(s3_client, "close", None)
                if callable(close):
                    close()

    from ..development.python_commissioning import commissioned_python_scopes, active_commissioned_python_scopes
    from ..development.primary_profile import REGULAR_NEW_PROJECTS_SINCE, REGULAR_WORKSPACE

    commissioned = set()
    dynamic_python_scope = None
    if source_env.get("RECURSION_PYTHON_HOT_STORAGE_FILE") and _python_phase1_available(
        source_env, objective_model_runtime, connect_base,
    ):
        control_connector = build_role_connector(connect_base, "control")

        def dynamic_python_scope(scope):
            try:
                return scope in active_commissioned_python_scopes(
                    control_connector, source_env, dsn=settings.database.report_catalog_dsn,
                )
            except Exception:
                # Hot mode never falls back to stale startup authority.
                return False

    elif not source_env.get("RECURSION_PYTHON_HOT_STORAGE_FILE") and (source_env.get("RECURSION_PHASE1_PROJECT_ID") or source_env.get("RECURSION_REGULAR_PYTHON_PROJECTS")) and _python_phase1_available(
        source_env, objective_model_runtime, connect_base,
    ):
        try:
            configured = commissioned_python_scopes(source_env, dsn=settings.database.report_catalog_dsn)
            for scope in configured:
                if str(scope.workspace_id) != REGULAR_WORKSPACE:
                    commissioned.add(scope)
                    continue
                with build_role_connector(connect_base, "control")() as connection, connection.transaction():
                    connection.execute("SELECT set_config('app.workspace_id', %s, true)", (REGULAR_WORKSPACE,))
                    if connection.execute(
                        "SELECT EXISTS (SELECT FROM ar.projects p JOIN ar.workspaces w ON w.id=p.workspace_id "
                        "WHERE (p.workspace_id,p.id)=(%s,%s) AND p.status='active' AND w.status='active' "
                        "AND p.created_at >= %s::timestamptz)",
                        (scope.workspace_id, scope.project_id, REGULAR_NEW_PROJECTS_SINCE),
                    ).fetchone() == (True,):
                        commissioned.add(scope)
        except Exception as error:
            commissioned.clear()
            logging.warning("Python experiments are disabled: enrollment preflight failed (%s).", type(error).__name__)

    app = create_app(
        Hs256Verifier(settings.jwt_secret, settings.jwt_issuer, settings.jwt_audience),
        store=store,
        service=CampaignService(candidate_ranker=ranker, publish_report=store.publish_report),
        run_in_background=True,
        model_runtime=model_runtime,
        objective_model_runtime=objective_model_runtime,
        metered_objective_enabled=settings.models.enable_metered_objective_research,
        objective_public_references_enabled=bool(settings.models.objective_public_hosts),
        objective_public_hosts=settings.models.objective_public_hosts,
        report_catalog=report_catalog,
        knowledge_index=knowledge_index,
        embedding_meter=embedding_meter,
        runtime_mode=settings.api_mode,
        repository_fixture_enabled=settings.repository_fixture_enabled,
        queued_repository_intake_enabled=settings.queued_repository_intake_enabled,
        model_execution_configured=settings.models.mode == "litellm",
        model_runtime_path_set=bool(runtime_path),
        registered_restricted_contracts_enabled=bool(
            getattr(objective_model_runtime, "local_development", False)
            and source_env.get("RECURSION_ENABLE_REHEARSAL_LOCAL_OBJECTIVE_MODELS") == "1"
            and source_env.get("RECURSION_ENABLE_REGISTERED_RESTRICTED_CONTRACTS") == "1"),
        python_phase1_scopes=frozenset(commissioned),
        python_phase1_scope_resolver=dynamic_python_scope,
        lifespan=lifespan,
    )
    register_local_session_routes(app, settings)
    return app


def create_app_from_env() -> FastAPI:
    """Importable ASGI factory for `uvicorn --factory` and launcher processes."""
    env = merge_environment()
    settings = load_settings(env)
    return build_configured_application(settings, env=env)
