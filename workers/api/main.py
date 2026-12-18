"""Serve the FastAPI BFF (M6) or scoped API worker loops."""

import argparse
from contextlib import nullcontext
import logging
import os
from uuid import UUID, uuid4


def _poll_knowledge_projects(stop, scopes, process_project, *, shared: bool) -> None:
    """Poll one bounded work unit per project; never busy-loop across a shared workspace."""
    while not stop.is_set():
        worked = False
        try:
            for scope in scopes():
                if stop.is_set():
                    return
                try:
                    worked = process_project(scope) or worked
                except Exception as error:
                    if not shared:
                        raise
                    logging.warning("Knowledge project %s needs recovery (%s).",
                                    scope.project_id, type(error).__name__)
        except Exception as error:
            if not shared:
                raise
            logging.warning("Knowledge worker scope discovery needs recovery (%s).",
                            type(error).__name__)
        if shared or not worked:
            stop.wait(2)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--knowledge-worker", action="store_true")
    mode.add_argument("--reconcile-embedding", metavar="OPERATION_SHA256")
    mode.add_argument("--research-worker", action="store_true")
    mode.add_argument("--repository-fixture-worker", action="store_true")
    mode.add_argument("--reconcile-research", metavar="OPERATION_KEY")
    parser.add_argument("--workspace-id")
    parser.add_argument("--project-id")
    parser.add_argument("--shared-projects", action="store_true", help="Serve active projects in the assigned workspace")
    parser.add_argument("--campaign-id")
    parser.add_argument("--confirmed-tokens", type=int)
    parser.add_argument("--confirmed-cost-micros", type=int)
    args = parser.parse_args()
    knowledge_mode = args.knowledge_worker or args.reconcile_embedding is not None
    research_mode = args.research_worker or args.reconcile_research is not None
    fixture_mode = args.repository_fixture_worker
    worker_mode = knowledge_mode or research_mode or fixture_mode
    if args.shared_projects and (
        not (fixture_mode or args.knowledge_worker) or not args.workspace_id or args.project_id
    ):
        parser.error("Shared project discovery requires the repository research or knowledge worker "
                     "and a workspace ID only.")
    if worker_mode and not (args.workspace_id and (args.project_id or args.shared_projects)):
        parser.error("Supply the workspace and project IDs for scoped workers and reconciliation.")

    from research.api.bootstrap import (
        build_configured_application,
        build_role_connector,
        build_s3_client,
        build_scoped_connector,
    )
    from research.development.primary_profile import (
        DATABASE, REGULAR_NEW_PROJECTS_SINCE, regular_knowledge_workspace, regular_knowledge_workspaces,
    )
    from research.api.runtime_mode import ApiMode, validate_api_environment
    from research.api.settings import load_settings

    if not worker_mode:
        try:
            api_mode = validate_api_environment(os.environ)
        except ValueError as error:
            parser.error(str(error))
        import uvicorn

        settings = load_settings(os.environ if api_mode is ApiMode.DURABLE else {
            **os.environ,
            "RECURSION_API_MODE": ApiMode.DEMO.value,
        }, use_dotenv=False)
        try:
            app = build_configured_application(settings, env=os.environ)
        except (KeyError, ValueError) as error:
            parser.error(str(error))
        uvicorn.run(app, host=settings.api_host, port=settings.api_port)
        return

    fresh_knowledge_workspaces = regular_knowledge_workspaces(os.environ)
    if fresh_knowledge_workspaces:
        from psycopg.conninfo import conninfo_to_dict
        from research.evaluation.registered_decision_contract import LAB_WORKSPACE_ID

        fresh_dsn = os.environ.get(
            "RECURSION_KNOWLEDGE_DSN" if knowledge_mode else "RECURSION_API_REPORT_CATALOG_DSN", ""
        )
        target = conninfo_to_dict(fresh_dsn)
        if (not args.shared_projects or str(args.workspace_id) != LAB_WORKSPACE_ID
                or target.get("host") != "127.0.0.1" or target.get("dbname") != DATABASE
                or target.get("port") in (None, "15432", "25432")):
            parser.error("Promoted knowledge requires the canonical shared worker and primary database.")

    if fixture_mode:
        environment = {"RECURSION_API_REPORT_CATALOG_DSN": os.environ.get("RECURSION_API_REPORT_CATALOG_DSN", "")}
        if os.environ.get("RECURSION_ENABLE_QUEUED_REPOSITORY_INTAKE") == "1":
            if not (intake_endpoint := os.environ.get("RECURSION_API_S3_ENDPOINT")):
                parser.error("Configure RECURSION_API_S3_ENDPOINT for background repository intake.")
            environment["RECURSION_API_S3_ENDPOINT"] = intake_endpoint
    else:
        environment = os.environ

    from research.api import Store
    from research.experiments.local_word_vectors import load_local_word_vectors
    from research.experiments.opensearch import OpenSearchOperator

    store = Store()
    if endpoint := environment.get("RECURSION_API_S3_ENDPOINT"):
        from research.api.object_storage import MinioObjectStorage

        access_key = os.environ.get("RECURSION_API_S3_ACCESS_KEY", "")
        secret_key = os.environ.get("RECURSION_API_S3_SECRET_KEY", "")
        if not access_key or not secret_key:
            raise SystemExit("Configure the scoped RECURSION_API_S3_ACCESS_KEY and RECURSION_API_S3_SECRET_KEY.")
        store = Store(objects=MinioObjectStorage(build_s3_client(endpoint, access_key, secret_key)))

    local_vectors = load_local_word_vectors(environment) if not research_mode and not fixture_mode else None
    dsn_name = (
        "RECURSION_RESEARCH_DSN"
        if research_mode
        else "RECURSION_KNOWLEDGE_DSN"
        if knowledge_mode
        else "RECURSION_API_REPORT_CATALOG_DSN"
    )
    report_catalog = None
    connect_reports = None
    if report_dsn := environment.get(dsn_name, "").strip():
        if not endpoint and not research_mode and not fixture_mode:
            raise SystemExit("Configure the API MinIO endpoint to serve persisted report downloads.")
        from research.api.durable_reports import PostgresReportCatalog

        connect_reports = build_scoped_connector(report_dsn)
        report_catalog = PostgresReportCatalog(
            connect_reports,
            semantic_profile=local_vectors.profile_id if local_vectors else None,
        )

    def connect_control():
        if connect_reports is None:
            raise RuntimeError("PostgreSQL catalog is not configured.")
        return build_role_connector(connect_reports, "control")()

    def connect_tasks():
        if connect_reports is None:
            raise RuntimeError("PostgreSQL catalog is not configured.")
        return build_role_connector(connect_reports, "research")()

    if fixture_mode:
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from research.kernel import Scope
        from research.persistence.experiment_slot import experiment_slot
        from research.persistence.repository_uploads import work_repository_intake
        from research.persistence.research_runs import FIXTURE_LANES, PostgresResearchRuns, run_fixture_job
        from research.persistence.research_worker_scopes import active_project_scopes, shared_research_scopes
        from research.persistence.restricted_execution import RestrictedExecutions
        from research.persistence.research_notifications import poll_research_notifications_once
        from research.persistence.jobs import PostgresJobs
        from research.persistence.worker_health import WorkerHealth, worker_stop_event

        if report_catalog is None:
            parser.error("Configure the scoped repository fixture database login.")
        from research.development.python_commissioning import active_commissioned_python_scopes, commissioned_python_scopes

        fixed_scope = None if args.shared_projects else Scope.parse(args.workspace_id, args.project_id)
        workspace_id = UUID(args.workspace_id)
        # Validate configured authority at startup without discovering or provisioning a project.
        commissioned_python_scopes(os.environ, dsn=report_dsn)
        public_hosts = frozenset(item.strip().lower() for item in os.environ.get(
            "RECURSION_OBJECTIVE_PUBLIC_HOSTS", "").split(",") if item.strip())
        objective_runtime = knowledge_index = None
        runtime_path = os.environ.get("RECURSION_API_MODEL_RUNTIME_CONFIG", "").strip()
        from research.api.settings import local_objective_models_enabled, merge_environment

        runtime_env = merge_environment()
        local_models = local_objective_models_enabled(runtime_env, report_dsn)
        if local_models or (os.environ.get("RECURSION_MODEL_MODE") == "litellm" and runtime_path):
            from research.intelligence.model_runtime import build_local_objective_runtime, build_model_runtime, load_model_runtime_config
            from research.intelligence.postgres_quota import PostgresQuotaWindows
            from research.knowledge.opensearch import OpenSearchKnowledgeIndex

            if local_models:
                objective_runtime = build_local_objective_runtime(runtime_env)
            else:
                config = load_model_runtime_config(runtime_path, environ=runtime_env)
                objective_runtime = build_model_runtime(config, environ=runtime_env,
                                                        quota_windows=PostgresQuotaWindows(connect_control))
            objective_runtime.validate_provider()
            if search_url := os.environ.get("RECURSION_KNOWLEDGE_OPENSEARCH_URL"):
                knowledge_index = OpenSearchKnowledgeIndex(OpenSearchOperator(search_url,
                    os.environ["RECURSION_KNOWLEDGE_OPENSEARCH_USERNAME"],
                    os.environ["RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD"],
                    ca_file=os.environ.get("RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE") or None),
                    fresh_knowledge_workspaces=fresh_knowledge_workspaces)
        stop = worker_stop_event()
        owner = f"repository-fixture:{uuid4()}"
        wakeup = Event()
        checkpoint_dsn = os.environ.get("RECURSION_RESEARCH_CHECKPOINT_DSN", "").strip()
        if checkpoint_dsn and objective_runtime is not None:
            from research.orchestration.checkpoints import postgres_checkpointer

            try:
                with postgres_checkpointer(checkpoint_dsn):
                    pass
            except Exception as error:
                parser.error(f"The configured research checkpoint store is unavailable ({type(error).__name__}).")
        kafka_config = None
        if args.shared_projects:
            from research.api.settings import repo_root
            from research.persistence.research_kafka import KafkaSettings

            try:
                kafka_config = KafkaSettings.from_environment(os.environ, root=repo_root())
            except ValueError as error:
                parser.error(str(error))
        promoted_shared = False
        if args.shared_projects and os.environ.get("RECURSION_ENABLE_PROMOTED_REGULAR_RESEARCH") == "1":
            from psycopg import errors
            from psycopg.conninfo import conninfo_to_dict

            target = conninfo_to_dict(report_dsn)
            promoted_shared = target.get("host") == "127.0.0.1" and target.get("dbname") == DATABASE
            if not promoted_shared:
                parser.error("Promoted research requires the selected loopback database.")
            try:
                next(shared_research_scopes(connect_reports), None)
            except (errors.UndefinedFunction, errors.InsufficientPrivilege):
                parser.error("Apply the shared research discovery migration to the selected primary.")

        def scopes():
            if fixed_scope:
                yield fixed_scope
                return
            if promoted_shared:
                yield from shared_research_scopes(connect_reports)
            else:
                yield from active_project_scopes(connect_control, workspace_id)

        from research.development.scoped_lab_python import manifest_store_resolver
        from research.persistence.execution_manifest_publisher import (
            build_candidate_manifest_control_registrar, register_next_published_candidate,
        )

        manifest_registrar = build_candidate_manifest_control_registrar(
            control_connect=connect_control,
            resolve_manifest_reader=manifest_store_resolver(os.environ, role="manifest-reader"),
        )

        automatic_runs = PostgresResearchRuns(
            None, connect_control, initiation_outbox=(
                os.environ.get("RECURSION_RESEARCH_INITIATION_OUTBOX") == "1"
                or os.environ.get("KAFKA_ENABLED", "").strip().lower() in ("1", "true")
            ),
        )
        from research.intelligence.model_runtime import automatic_python_model_pin

        local_model_pin = automatic_python_model_pin(objective_runtime)
        local_authorization_pin = local_model_pin
        if local_model_pin is None:
            local_authorization_pin = automatic_python_model_pin(objective_runtime, accept_metered_usage=True)
            if local_authorization_pin is not None:
                from research.kernel import fingerprint

                local_model_pin = fingerprint(objective_runtime.config.model_dump(mode="json"))

        def poll(lane):
            awaiting_health = lane == "health" and promoted_shared
            while not stop.is_set():
                try:
                    worked = False
                    sweep_failed = False
                    python_scopes = (active_commissioned_python_scopes(connect_control, os.environ, dsn=report_dsn)
                                     if lane == "restricted_admission" else frozenset())
                    for scope in scopes():
                        if stop.is_set():
                            return
                        try:
                            if scope.workspace_id != workspace_id and lane == "restricted_admission" and scope not in python_scopes:
                                continue
                            if lane == "health":
                                transaction = PostgresJobs(connect_control, scope)._transaction
                                extra = ("objective_model",) if objective_runtime is not None else ()
                                WorkerHealth(transaction, scope, "objective_review").record_capabilities("ready", *extra)
                            elif lane == "experiment":
                                with connect_control() as connection, experiment_slot(connection) as acquired:
                                    if acquired:
                                        worked = run_fixture_job(connect_control, scope, owner, lane) or worked
                            elif lane == "restricted_admission":
                                from research.evaluation.registered_decision_contract import LAB_WORKSPACE_ID

                                phase1_python = scope in python_scopes
                                lab_restricted = str(scope.workspace_id) == LAB_WORKSPACE_ID
                                if phase1_python:
                                    worked = register_next_published_candidate(
                                        connect_control, scope, manifest_registrar,
                                    ) or worked
                                with PostgresJobs(connect_control, scope)._transaction() as cursor:
                                    if phase1_python and local_model_pin is not None:
                                        from research.knowledge.web_search import public_reference_policy
                                        worked = automatic_runs.resume_authorized_python(
                                            cursor, scope, model_runtime_sha256=local_model_pin,
                                            authorization_sha256=local_authorization_pin,
                                            public_policy=public_reference_policy(public_hosts),
                                        ) or worked
                                    restricted = RestrictedExecutions(connect_control)
                                    admitted = restricted.admit_next_automatic(cursor, scope) if lab_restricted else None
                                    if admitted is None and lab_restricted:
                                        admitted = restricted.admit_next_successor(cursor, scope)
                                    if admitted is None and phase1_python:
                                        from research.persistence.object_result_transport import ObjectResearchExecutions
                                        admitted = True if ObjectResearchExecutions(connect_control).admit_next_approved(cursor, scope) else None
                                    worked = admitted is not None or worked
                                if phase1_python and admitted is None:
                                    from research.persistence.object_model_feedback import admit_next_successor
                                    worked = admit_next_successor(connect_control, scope) or worked
                                if checkpoint_dsn and admitted is None:
                                    from research.orchestration.checkpoints import postgres_checkpointer
                                    from research.persistence.restricted_feedback import work_restricted_feedback
                                    from research.persistence.restricted_final_feedback import work_restricted_final_feedback

                                    if lab_restricted:
                                        with PostgresJobs(connect_control, scope)._transaction() as cursor:
                                            worked = work_restricted_feedback(
                                                cursor, scope, lambda: postgres_checkpointer(checkpoint_dsn),
                                            ) or worked
                                        with PostgresJobs(connect_control, scope)._transaction() as cursor:
                                            worked = work_restricted_final_feedback(
                                                cursor, scope, lambda: postgres_checkpointer(checkpoint_dsn),
                                            ) or worked
                                    if phase1_python and objective_runtime is not None:
                                        from research.persistence.object_model_feedback import work_object_model_feedback
                                        worked = work_object_model_feedback(
                                            connect_control, scope, owner, lambda: postgres_checkpointer(checkpoint_dsn),
                                            objective_runtime=objective_runtime, metered_enabled=False,
                                        ) or worked
                                    if lab_restricted and os.environ.get("RECURSION_ENABLE_REGISTERED_RESTRICTED_CONTRACTS") == "1":
                                        from research.persistence.registered_model_feedback import work_registered_model_feedback
                                        worked = work_registered_model_feedback(
                                            connect_control, scope, owner, lambda: postgres_checkpointer(checkpoint_dsn),
                                            objective_runtime=objective_runtime,
                                            metered_enabled=os.environ.get("RECURSION_ENABLE_METERED_OBJECTIVE_RESEARCH") == "1",
                                        ) or worked
                            elif lane == "intake":
                                worked = work_repository_intake(connect_control, scope, owner, store.objects) or worked
                            else:
                                worked = run_fixture_job(connect_control, scope, owner, lane,
                                    objective_runtime=objective_runtime, knowledge_index=knowledge_index,
                                    metered_enabled=os.environ.get("RECURSION_ENABLE_METERED_OBJECTIVE_RESEARCH") == "1",
                                    public_hosts=public_hosts, checkpoint_dsn=checkpoint_dsn) or worked
                        except Exception as error:
                            sweep_failed = True
                            logging.warning("Repository worker %s needs recovery for project %s (%s).",
                                            lane, scope.project_id, type(error).__name__)
                    if awaiting_health and not sweep_failed:
                        print("Research health sweep completed.", flush=True)
                        awaiting_health = False
                    if worked and not args.shared_projects:
                        continue
                except Exception as error:
                    logging.warning("Repository worker scope discovery needs recovery (%s).", type(error).__name__)
                if lane == "investigation" and kafka_config:
                    wakeup.wait(2)
                    wakeup.clear()
                else:
                    stop.wait(10 if lane == "health" else 2)

        notification_projects = frozenset()

        def notification_scopes():
            nonlocal notification_projects
            notification_projects = frozenset()
            projects = tuple(scopes())
            notification_projects = frozenset(projects)
            return projects

        def poll_notifications(publish, receive):
            while not stop.is_set():
                try:
                    if poll_research_notifications_once(connect_control, notification_scopes, owner, publish, receive, stop):
                        stop.wait(2)
                except Exception as error:
                    logging.warning("Research notification delivery needs recovery (%s).", type(error).__name__)
                    stop.wait(2)

        lanes = (*FIXTURE_LANES, "health", "restricted_admission", *(("intake",) if endpoint else ()))
        transport = nullcontext()
        if kafka_config:
            from research.persistence.research_kafka import initiation_transport

            transport = initiation_transport(
                kafka_config, workspace_id, wakeup,
                scope_allowed=lambda scope: scope in notification_projects,
            )
        with transport as notifications, ThreadPoolExecutor(max_workers=len(lanes) + bool(kafka_config)) as pool:
            try:
                for lane in lanes:
                    pool.submit(poll, lane)
                if notifications:
                    pool.submit(poll_notifications, *notifications)
                stop.wait()
            except KeyboardInterrupt:
                stop.set()
        return

    model_runtime = None
    runtime_config = environment.get("RECURSION_API_MODEL_RUNTIME_CONFIG", "").strip()
    if runtime_config and args.reconcile_research is None and not knowledge_mode:
        from research.intelligence.model_runtime import build_model_runtime, load_model_runtime_config
        from research.intelligence.postgres_quota import PostgresQuotaWindows
        from research.api.settings import merge_environment

        quota = PostgresQuotaWindows(connect_control) if report_catalog is not None else None
        model_config = load_model_runtime_config(runtime_config, environ=merge_environment())
        if model_config.spend_mode != "free_only":
            parser.error("Local campaign model routes require free_only spend mode.")
        model_runtime = build_model_runtime(model_config, quota_windows=quota, environ=merge_environment())

    if research_mode:
        from research.kernel import Scope
        from research.persistence.research_calls import PostgresResearchCalls

        if report_catalog is None:
            parser.error("Configure the scoped research database login.")
        scope = Scope.parse(args.workspace_id, args.project_id)

        if args.reconcile_research is not None:
            if (
                not args.campaign_id
                or not args.reconcile_research.startswith("research:")
                or args.confirmed_cost_micros is None
                or not 0 <= args.confirmed_cost_micros <= 10**12
                or args.confirmed_tokens is not None
                and not 0 <= args.confirmed_tokens <= 10**12
            ):
                parser.error("Supply the campaign ID and the confirmed cost in USD micros.")
            calls = PostgresResearchCalls(connect_control, scope, UUID(args.campaign_id), model_runtime)
            if not calls.settle(
                args.reconcile_research,
                args.confirmed_cost_micros,
                verified=True,
                uncertain_only=True,
                confirmed_tokens=args.confirmed_tokens,
            ):
                parser.error("Select an uncertain reservation and provide confirmed tokens for durable operations.")
            print("Research reservation reconciled.")
            return
        if model_runtime is None:
            parser.error("Configure the approved research model routes.")
        from research.orchestration.durable_draft import work_draft_research
        from research.orchestration.checkpoints import postgres_checkpointer
        from research.persistence.jobs import PostgresJobs
        from research.persistence.worker_health import WorkerHealth, worker_stop_event

        research_index = None
        if research_search := environment.get("RECURSION_RESEARCH_OPENSEARCH_URL"):
            from research.knowledge.opensearch import OpenSearchKnowledgeIndex

            password = environment.get("RECURSION_RESEARCH_OPENSEARCH_PASSWORD")
            if not password:
                parser.error("Configure the project-scoped read-only OpenSearch identity for research.")
            research_index = OpenSearchKnowledgeIndex(
                OpenSearchOperator(
                    research_search,
                    "recursion_research",
                    password,
                    ca_file=environment.get("RECURSION_RESEARCH_OPENSEARCH_CA_FILE") or None,
                )
            )
            research_index.check_ready()
        report_catalog.check_ready()
        health = WorkerHealth(PostgresJobs(connect_control, scope)._transaction, scope, "research")
        stop = worker_stop_event()
        failures = 0
        checkpoint_dsn = environment.get("RECURSION_RESEARCH_CHECKPOINT_DSN", "").strip()
        try:
            if checkpoint_dsn:
                # Verify driver, connectivity and schema before advertising readiness.
                with postgres_checkpointer(checkpoint_dsn):
                    pass
            while not stop.is_set():
                try:
                    with (postgres_checkpointer(checkpoint_dsn) if checkpoint_dsn else nullcontext()) as saver:
                        worked = work_draft_research(connect_control, connect_tasks, scope, model_runtime,
                                                     knowledge_index=research_index, checkpointer=saver)
                    health.record("ready")
                except Exception as error:
                    failures += 1
                    logging.warning("Draft research needs recovery (%s).", type(error).__name__)
                    if failures >= 5:
                        raise
                    stop.wait(2**failures)
                else:
                    failures = 0
                    if not worked:
                        stop.wait(2)
        except KeyboardInterrupt:
            pass
        return

    knowledge_index = None
    embedding_meter = None
    knowledge_url = environment.get("RECURSION_KNOWLEDGE_OPENSEARCH_URL", "").strip()
    embedding_model = environment.get("RECURSION_EMBEDDING_MODEL", "").strip()
    hosted_embeddings = environment.get("RECURSION_ENABLE_HOSTED_EMBEDDINGS") == "1"
    if knowledge_url or hosted_embeddings or args.reconcile_embedding is not None:
        if not knowledge_url or report_catalog is None:
            raise SystemExit("Configure the knowledge OpenSearch URL and PostgreSQL catalog together.")
        from research.knowledge.opensearch import OpenSearchKnowledgeIndex

        embedder = local_vectors
        if hosted_embeddings or args.reconcile_embedding is not None:
            from research.knowledge.embedding_usage import ApprovedEmbeddingRoute, EmbeddingLimits, PostgresEmbeddingMeter
            from research.knowledge.embeddings import LiteLLMEmbedder

            if not embedding_model:
                parser.error("Configure the exact hosted embedding model.")
            try:
                approval = (
                    None
                    if args.reconcile_embedding is not None
                    else ApprovedEmbeddingRoute.from_environment(environment)
                )
                limits = EmbeddingLimits.from_environment(environment)
            except (KeyError, ValueError):
                parser.error("Configure the hosted embedding approval and limits.")
            embedder = LiteLLMEmbedder(
                embedding_model,
                api_base=environment.get("RECURSION_EMBEDDING_API_BASE") or None,
                api_key=environment.get("RECURSION_EMBEDDING_API_KEY") or None,
                response_model=approval.response_model if approval else None,
            )
            embedding_meter = PostgresEmbeddingMeter(connect_control, embedder, limits, approval=approval)
        knowledge_index = OpenSearchKnowledgeIndex(
            OpenSearchOperator(
                knowledge_url,
                os.environ.get("RECURSION_KNOWLEDGE_OPENSEARCH_USERNAME", ""),
                os.environ.get("RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD", ""),
                ca_file=os.environ.get("RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE") or None,
            ),
            embedder,
            fresh_knowledge_workspaces=fresh_knowledge_workspaces,
        )

    if knowledge_mode:
        if knowledge_index is None:
            parser.error("Configure OpenSearch and the scoped knowledge database login.")
        from research.kernel import Scope
        from research.knowledge.durable_findings import deliver_finding
        from functools import lru_cache
        from research.knowledge.durable_worker import run_knowledge_job
        from research.persistence.jobs import PostgresJobs
        from research.persistence.research_worker_scopes import active_project_scopes
        from research.persistence.worker_health import WorkerHealth, worker_stop_event

        fixed_scope = None if args.shared_projects else Scope.parse(args.workspace_id, args.project_id)
        workspace_id = UUID(args.workspace_id)
        if args.reconcile_embedding is not None:
            assert fixed_scope is not None  # Reconciliation never accepts shared discovery.
            key = args.reconcile_embedding
            if (
                len(key) != 64
                or any(char not in "0123456789abcdef" for char in key)
                or args.confirmed_tokens is None
                or args.confirmed_cost_micros is None
            ):
                parser.error("Supply the operation digest and confirmed token and cost values.")
            if not embedding_meter.reconcile(fixed_scope, key, args.confirmed_tokens, args.confirmed_cost_micros):
                parser.error("The selected operation is absent or already settled.")
            print("Embedding reservation reconciled.")
            return

        from research.api.object_storage import ObjectRef

        report_catalog.check_ready()

        def read_text(ref):
            return store.objects.read(ObjectRef(*ref)).decode("utf-8")

        owner = f"knowledge:{uuid4()}"

        def scopes():
            if fixed_scope is not None:
                yield fixed_scope
                return
            yield from active_project_scopes(connect_control, workspace_id)
            for commissioned in sorted(fresh_knowledge_workspaces - {workspace_id}):
                yield from active_project_scopes(
                    connect_control, commissioned, created_since=REGULAR_NEW_PROJECTS_SINCE,
                )

        @lru_cache(maxsize=256)
        def project_health(scope):
            return WorkerHealth(PostgresJobs(connect_control, scope)._transaction, scope, "knowledge")

        def process_project(scope):
            if scope.workspace_id not in fresh_knowledge_workspaces | {workspace_id}:
                raise PermissionError("Discovered knowledge project escaped its assigned workspace.")
            health = project_health(scope)
            indexed = delivered = False
            degraded = False
            try:
                indexed = run_knowledge_job(
                    connect_control, scope, owner, knowledge_index, report_catalog, read_text, embedding_meter
                )
            except Exception as error:
                degraded = True
                logging.warning("Knowledge job needs recovery (%s).", type(error).__name__)
            try:
                # Existing regular-workspace grants may include findings. New
                # explicit scopes authorize document indexing and search only.
                legacy = regular_knowledge_workspace(os.environ)
                if scope.workspace_id == workspace_id or (
                    scope.workspace_id == legacy and os.environ.get("RECURSION_ENABLE_SJ_KNOWLEDGE") != "1"
                ):
                    delivered = deliver_finding(connect_control, scope, knowledge_index)
            except Exception as error:
                degraded = True
                logging.warning("Finding delivery needs recovery (%s).", type(error).__name__)
            health.record("degraded" if degraded else "ready")
            return indexed or delivered

        try:
            _poll_knowledge_projects(worker_stop_event(), scopes, process_project, shared=args.shared_projects)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
