"""Serve the FastAPI BFF (M6) — the only published-port process.

The verifier is the local HS256 implementation behind the API's
TokenVerifier interface (see research.api.auth); a real OIDC provider
(Keycloak per the V1 plan) replaces it at the M6 integration gate.
Issuer/audience defaults match the API package's local-development
values. The JWT secret has no default: without it the process refuses
to start rather than serve with an unverifiable or empty secret.
"""

import argparse
import logging
import os
from uuid import uuid4


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--knowledge-worker", action="store_true")
    mode.add_argument("--reconcile-embedding", metavar="OPERATION_SHA256")
    mode.add_argument("--research-worker", action="store_true")
    mode.add_argument("--reconcile-research", metavar="OPERATION_KEY")
    parser.add_argument("--workspace-id")
    parser.add_argument("--project-id")
    parser.add_argument("--campaign-id")
    parser.add_argument("--confirmed-tokens", type=int)
    parser.add_argument("--confirmed-cost-micros", type=int)
    args = parser.parse_args()
    knowledge_mode = args.knowledge_worker or args.reconcile_embedding is not None
    research_mode = args.research_worker or args.reconcile_research is not None
    worker_mode = knowledge_mode or research_mode
    if worker_mode and not (args.workspace_id and args.project_id):
        parser.error("Supply the workspace and project IDs for scoped workers and reconciliation.")
    from research.api.runtime_mode import ApiMode, validate_api_environment

    if worker_mode:
        environment = os.environ
    else:
        try:
            api_mode = validate_api_environment(os.environ)
        except ValueError as error:
            parser.error(str(error))
        environment = os.environ if api_mode is ApiMode.DURABLE else {}
    verifier_key = os.environ.get("RECURSION_API_JWT_SECRET", "")
    issuer = os.environ.get("RECURSION_API_JWT_ISSUER", "https://idp.local/realms/recursion")
    audience = os.environ.get("RECURSION_API_JWT_AUDIENCE", "recursion-api")

    import uvicorn

    from research.api import Hs256Verifier, Store, create_app
    from research.campaigns import CampaignService
    from research.experiments.candidate import OpenSearchCandidateRanker
    from research.experiments.local_word_vectors import load_local_word_vectors
    from research.experiments.opensearch import OpenSearchOperator

    store = Store()
    if endpoint := environment.get("RECURSION_API_S3_ENDPOINT"):
        from boto3 import client
        from botocore.config import Config

        from research.api.object_storage import MinioObjectStorage

        access_key = os.environ.get("RECURSION_API_S3_ACCESS_KEY", "")
        secret_key = os.environ.get("RECURSION_API_S3_SECRET_KEY", "")
        if not access_key or not secret_key:
            raise SystemExit("Configure the scoped RECURSION_API_S3_ACCESS_KEY and RECURSION_API_S3_SECRET_KEY.")
        s3 = client(
            "s3", endpoint_url=endpoint, region_name="us-east-1",
            aws_access_key_id=access_key, aws_secret_access_key=secret_key,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          connect_timeout=5, read_timeout=10),
        )
        store = Store(objects=MinioObjectStorage(s3))
    ranker = None
    if search_url := environment.get("RECURSION_API_OPENSEARCH_URL"):
        ranker = OpenSearchCandidateRanker(OpenSearchOperator(
            search_url, os.environ.get("RECURSION_API_OPENSEARCH_USERNAME", ""),
            os.environ.get("RECURSION_API_OPENSEARCH_PASSWORD", ""),
            ca_file=os.environ.get("RECURSION_API_OPENSEARCH_CA_FILE") or None))
    model_runtime = None
    report_catalog = None
    local_vectors = load_local_word_vectors(environment) if not research_mode else None
    dsn_name = ("RECURSION_RESEARCH_DSN" if research_mode else
                "RECURSION_KNOWLEDGE_DSN" if knowledge_mode else "RECURSION_API_REPORT_CATALOG_DSN")
    if report_dsn := environment.get(dsn_name, "").strip():
        if not endpoint and not research_mode:
            raise SystemExit("Configure the API MinIO endpoint to serve persisted report downloads.")
        import psycopg

        from research.api.durable_reports import PostgresReportCatalog

        def connect_reports():
            connection = psycopg.connect(report_dsn, autocommit=True, connect_timeout=5)
            try:
                if connection.execute("""
                    SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
                    FROM pg_roles WHERE rolname = session_user
                """).fetchone() != (False,):
                    raise PermissionError("Use a dedicated report catalog login.")
            except BaseException:
                connection.close()
                raise
            return connection

        report_catalog = PostgresReportCatalog(connect_reports,
                                                semantic_profile=local_vectors.profile_id if local_vectors else None)

    def connect_as(role):
        connection = connect_reports()
        try:
            connection.execute("SET ROLE ar_research" if role == "research" else "SET ROLE ar_control")
        except BaseException:
            connection.close()
            raise
        return connection

    def connect_control():
        return connect_as("control")

    def connect_tasks():
        return connect_as("research")

    runtime_config = environment.get("RECURSION_API_MODEL_RUNTIME_CONFIG", "").strip()
    if runtime_config and args.reconcile_research is None and not knowledge_mode:
        from research.intelligence.model_runtime import build_model_runtime, load_model_runtime_config
        from research.intelligence.postgres_quota import PostgresQuotaWindows

        quota = PostgresQuotaWindows(connect_control) if report_catalog is not None else None
        model_config = load_model_runtime_config(runtime_config)
        if model_config.spend_mode != "free_only":
            parser.error("Local campaign model routes require free_only spend mode.")
        model_runtime = build_model_runtime(model_config, quota_windows=quota)
    if research_mode:
        from uuid import UUID

        from research.kernel import Scope
        from research.persistence.research_calls import PostgresResearchCalls

        if report_catalog is None:
            parser.error("Configure the scoped research database login.")
        scope = Scope.parse(args.workspace_id, args.project_id)

        if args.reconcile_research is not None:
            if (not args.campaign_id or not args.reconcile_research.startswith("research:")
                    or args.confirmed_cost_micros is None or not 0 <= args.confirmed_cost_micros <= 10**12
                    or args.confirmed_tokens is not None and not 0 <= args.confirmed_tokens <= 10**12):
                parser.error("Supply the campaign ID and the confirmed cost in USD micros.")
            calls = PostgresResearchCalls(connect_control, scope, UUID(args.campaign_id), model_runtime)
            if not calls.settle(args.reconcile_research, args.confirmed_cost_micros, verified=True, uncertain_only=True,
                                confirmed_tokens=args.confirmed_tokens):
                parser.error("Select an uncertain reservation and provide confirmed tokens for durable operations.")
            print("Research reservation reconciled.")
            return
        if model_runtime is None:
            parser.error("Configure the approved research model routes.")
        from research.orchestration.durable_draft import work_draft_research
        from research.persistence.jobs import PostgresJobs
        from research.persistence.worker_health import WorkerHealth, worker_stop_event

        research_index = None
        if research_search := environment.get("RECURSION_RESEARCH_OPENSEARCH_URL"):
            from research.knowledge.opensearch import OpenSearchKnowledgeIndex

            password = environment.get("RECURSION_RESEARCH_OPENSEARCH_PASSWORD")
            if not password:
                parser.error("Configure the project-scoped read-only OpenSearch identity for research.")
            research_index = OpenSearchKnowledgeIndex(OpenSearchOperator(
                research_search, "recursion_research", password,
                ca_file=environment.get("RECURSION_RESEARCH_OPENSEARCH_CA_FILE") or None,
            ))
            research_index.check_ready()
        report_catalog.check_ready()
        health = WorkerHealth(PostgresJobs(connect_control, scope)._transaction, scope, "research")
        stop = worker_stop_event()
        failures = 0
        try:
            while not stop.is_set():
                try:
                    worked = work_draft_research(connect_control, connect_tasks, scope, model_runtime,
                                                 knowledge_index=research_index)
                    health.record("ready")
                except Exception as error:
                    failures += 1
                    logging.warning("Draft research needs recovery (%s).", type(error).__name__)
                    if failures >= 5:
                        raise
                    stop.wait(2 ** failures)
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
            from research.knowledge.embeddings import LiteLLMEmbedder
            from research.knowledge.embedding_usage import ApprovedEmbeddingRoute, EmbeddingLimits, PostgresEmbeddingMeter

            if not embedding_model:
                parser.error("Configure the exact hosted embedding model.")
            try:
                approval = (None if args.reconcile_embedding is not None
                            else ApprovedEmbeddingRoute.from_environment(environment))
                limits = EmbeddingLimits.from_environment(environment)
            except (KeyError, ValueError):
                parser.error("Configure the hosted embedding approval and limits.")
            embedder = LiteLLMEmbedder(embedding_model, api_base=environment.get("RECURSION_EMBEDDING_API_BASE") or None,
                                      api_key=environment.get("RECURSION_EMBEDDING_API_KEY") or None,
                                      response_model=approval.response_model if approval else None)
            embedding_meter = PostgresEmbeddingMeter(connect_control, embedder, limits, approval=approval)
        knowledge_index = OpenSearchKnowledgeIndex(
            OpenSearchOperator(
                knowledge_url, os.environ.get("RECURSION_KNOWLEDGE_OPENSEARCH_USERNAME", ""),
                os.environ.get("RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD", ""),
                ca_file=os.environ.get("RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE") or None),
            embedder,
        )

    if knowledge_mode:
        if knowledge_index is None:
            parser.error("Configure OpenSearch and the scoped knowledge database login.")
        from research.kernel import Scope
        from research.knowledge.durable_findings import deliver_finding
        from research.knowledge.durable_worker import run_knowledge_job
        from research.persistence.jobs import PostgresJobs
        from research.persistence.worker_health import WorkerHealth, worker_stop_event

        scope = Scope.parse(args.workspace_id, args.project_id)
        if args.reconcile_embedding is not None:
            key = args.reconcile_embedding
            if (len(key) != 64 or any(char not in "0123456789abcdef" for char in key)
                    or args.confirmed_tokens is None or args.confirmed_cost_micros is None):
                parser.error("Supply the operation digest and confirmed token and cost values.")
            if not embedding_meter.reconcile(scope, key, args.confirmed_tokens, args.confirmed_cost_micros):
                parser.error("The selected operation is absent or already settled.")
            print("Embedding reservation reconciled.")
            return

        from research.api.object_storage import ObjectRef

        report_catalog.check_ready()

        def read_text(ref):
            return store.objects.read(ObjectRef(*ref)).decode("utf-8")

        owner = f"knowledge:{uuid4()}"
        health = WorkerHealth(PostgresJobs(connect_control, scope)._transaction, scope, "knowledge")
        stop = worker_stop_event()
        try:
            while not stop.is_set():
                indexed = delivered = False
                degraded = False
                try:
                    indexed = run_knowledge_job(connect_control, scope, owner, knowledge_index,
                                                report_catalog, read_text, embedding_meter)
                except Exception as error:
                    degraded = True
                    logging.warning("Knowledge job needs recovery (%s).", type(error).__name__)
                try:
                    delivered = deliver_finding(connect_control, scope, knowledge_index)
                except Exception as error:
                    degraded = True
                    logging.warning("Finding delivery needs recovery (%s).", type(error).__name__)
                health.record("degraded" if degraded else "ready")
                if indexed or delivered:
                    continue
                stop.wait(2)
        except KeyboardInterrupt:
            pass
        return
    app = create_app(Hs256Verifier(verifier_key, issuer, audience), store=store,
                     service=CampaignService(candidate_ranker=ranker, publish_report=store.publish_report),
                     run_in_background=True, model_runtime=model_runtime, report_catalog=report_catalog,
                     knowledge_index=knowledge_index, embedding_meter=embedding_meter, runtime_mode=api_mode)
    uvicorn.run(app, host="0.0.0.0" if api_mode is ApiMode.DURABLE else "127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
