"""Command line entry point for running the public benchmark."""

import argparse
import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from .evaluation.smoke import evaluate_opensearch_smoke, run_smoke


def _litellm_version() -> str:
    """The installed LiteLLM version. Raises ImportError when the
    `models` extra is not installed, so model-check fails closed instead
    of approving a runtime whose first dispatch would fail."""
    import litellm

    version = getattr(litellm, "__version__", None)
    if version is None:
        from importlib.metadata import PackageNotFoundError
        from importlib.metadata import version as package_version

        try:
            version = package_version("litellm-core")
        except PackageNotFoundError:
            version = "unknown"
    return str(version)


def _write_report(destination: Path, report: str) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=destination.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(report)
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    smoke = commands.add_parser("smoke", help="Compare two configurations on the bundled fixture")
    smoke.add_argument("--output", type=Path, help="Write the JSON report to this file")
    smoke.add_argument("--measure", action="store_true", help="Add timing and count measurements to the report")
    evaluate = commands.add_parser("evaluate-smoke", help="Score OpenSearch rankings from standard input")
    evaluate.add_argument("--output", type=Path, help="Write the JSON report to this file")
    evaluate.add_argument("--measure", action="store_true", help="Add timing and count measurements to the report")
    research = commands.add_parser("research-smoke", help="Run the bounded specialist workflow with deterministic models")
    research.add_argument("--output", type=Path, help="Write the JSON report to this file")
    from .evaluation.repository_fixtures import DEFAULT_FIXTURE, FIXTURES

    repository_fixture = commands.add_parser("repository-fixture", help="Check a bundled repository experiment")
    repository_fixture.add_argument("--fixture", choices=tuple(FIXTURES), default=DEFAULT_FIXTURE)
    repository_fixture.add_argument("--output", type=Path, help="Write the JSON report to this file")
    model_check = commands.add_parser("model-check", help="Validate a model runtime config and its gateway composition (no provider call)")
    model_check.add_argument("--config", type=Path, required=True, help="Path to the model runtime JSON config")
    research_live = commands.add_parser("research-live", help="Run the specialist workflow with real models through the model gateway")
    research_live.add_argument("--config", type=Path, required=True, help="Path to the model runtime JSON config")
    research_live.add_argument("--objective", help="Research objective for the live run")
    research_live.add_argument("--output", type=Path, help="Write the JSON report to this file")
    study = commands.add_parser("retrieval-study", help="Measure retrieval quality, latency and embedding spend")
    study.add_argument("--fixture", type=Path, help="Public fixture with documents, questions and relevance")
    study.add_argument("--repeats", type=int, default=1)
    study.add_argument("--semantic", action="store_true", help="Use the configured and metered semantic route")
    study.add_argument("--workspace-id")
    study.add_argument("--project-id")
    study.add_argument("--output", type=Path, help="Write the JSON report to this file")
    staging = commands.add_parser("staging-inventory", help="Review expired staging receipts and optionally clean them")
    staging.add_argument("--workspace-id", required=True)
    staging.add_argument("--project-id", required=True)
    staging.add_argument("--limit", type=int, default=100)
    staging.add_argument("--role", choices=("control", "evaluator", "importer"), default="control")
    staging.add_argument("--apply", action="store_true", help="Remove eligible exact versions and temporary indexes")
    dev_parser = commands.add_parser("dev", help="Manage uv-first local development infrastructure, servers, and workers")
    dev_commands = dev_parser.add_subparsers(dest="dev_command", required=True)
    dev_setup = dev_commands.add_parser("setup", help="Check prerequisites and initialize local dev infrastructure")
    dev_setup.add_argument("--install-web", action="store_true", help="Force `npm ci` in apps/web")
    dev_setup.add_argument("--refresh-ca", action="store_true", help="Overwrite .local/opensearch-ca.pem from dev OpenSearch")
    dev_migration = dev_setup.add_mutually_exclusive_group()
    dev_migration.add_argument("--migrate", action="store_true", help="Apply the pending upgrade to the selected development database")
    dev_migration.add_argument("--rehearse-migration", action="store_true",
                               help="Verify the pending promoted-primary upgrade and roll back the transaction")
    dev_up = dev_commands.add_parser("up", help="Start dev infrastructure, FastAPI reload server, Vite HMR, and workers")
    dev_up.add_argument("--no-infra", action="store_true", help="Do not start Docker Compose infrastructure")
    dev_up.add_argument("--allow-unmigrated", action="store_true", help="Start API even if DB schema is behind head")
    dev_up.add_argument("--detach", action="store_true", help="Leave supervised processes running in background")
    dev_up.add_argument("--local-sign-in", action="store_true", help="Explicitly enable loopback-only dev session sign-in")
    dev_up.add_argument("--workers", help="Comma-separated worker list, 'all', or 'none'")
    dev_up.add_argument("--workspace-id", help="Scoped workspace UUID for workers")
    dev_up.add_argument("--project-id", help="Scoped project UUID for workers")
    dev_up.add_argument("--shared-research-projects", action="store_true",
                        help="Share the objective research worker across projects in the assigned workspace")
    dev_commands.add_parser("status", help="Show local dev infrastructure, API, frontend, worker, and schema status")
    dev_commands.add_parser("doctor", help="Diagnose local dev configuration, TLS, DB, storage, and port issues")
    dev_logs = dev_commands.add_parser("logs", help="View recent logs from supervised dev processes or Docker infra")
    dev_logs.add_argument("service", nargs="?", help="Component or infra service name (api, web, knowledge, postgres, ...)")
    dev_logs.add_argument("--tail", type=int, default=60)
    dev_logs.add_argument("--follow", "-f", action="store_true")
    dev_down = dev_commands.add_parser("down", help="Stop supervised dev processes (and optionally dev infra without deleting volumes)")
    dev_down.add_argument("--infra", action="store_true", help="Also stop recursion-dev Docker containers (preserves volumes)")
    dev_worker = dev_commands.add_parser("worker", help="Run a single scoped trusted worker natively")
    dev_worker.add_argument("name", help="Worker name (knowledge, research, coordinator, campaigns, reports, repository-fixture)")
    dev_worker.add_argument("--workspace-id", help="Scoped workspace UUID")
    dev_worker.add_argument("--project-id", help="Scoped project UUID")
    dev_worker.add_argument("--shared-projects", action="store_true",
                            help="Serve the assigned workspace with one repository-fixture worker")
    args = parser.parse_args(argv)

    if args.command == "dev":
        from .development.commands import cmd_doctor, cmd_down, cmd_logs, cmd_setup, cmd_status, cmd_up, cmd_worker

        handlers = {
            "setup": cmd_setup,
            "up": cmd_up,
            "status": cmd_status,
            "doctor": cmd_doctor,
            "logs": cmd_logs,
            "down": cmd_down,
            "worker": cmd_worker,
        }
        try:
            code = handlers[args.dev_command](args)
        except Exception as error:
            dev_parser.exit(1, f"Development command failed: {error}\n")
        if code:
            raise SystemExit(code)
        return

    if args.command == "staging-inventory":
        try:
            import psycopg
            from .kernel import Scope
            from .persistence.jobs import PostgresJobs
            from .persistence.staged_assets import StagedAssets

            def connect_staging():
                connection = psycopg.connect(os.environ["RECURSION_STAGING_DSN"], autocommit=True, connect_timeout=5)
                try:
                    if connection.execute("""
                        SELECT rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole OR rolreplication
                        FROM pg_roles WHERE rolname = session_user
                    """).fetchone() != (False,):
                        raise PermissionError("Use a scoped staging inventory login.")
                    connection.execute({
                        "control": "SET ROLE ar_control", "evaluator": "SET ROLE ar_evaluator",
                        "importer": "SET ROLE ar_benchmark_importer",
                    }[args.role])
                except BaseException:
                    connection.close()
                    raise
                return connection

            scope = Scope.parse(args.workspace_id, args.project_id)
            inventory = StagedAssets(PostgresJobs(connect_staging, scope)._transaction, scope)

            def remove(bucket, key, object_version):
                if bucket == "opensearch":
                    from .experiments.opensearch import OpenSearchError, OpenSearchOperator

                    operator = OpenSearchOperator(
                        os.environ["RECURSION_STAGING_OPENSEARCH_URL"], os.environ["RECURSION_STAGING_OPENSEARCH_USER"],
                        os.environ["RECURSION_STAGING_OPENSEARCH_PASSWORD"],
                        ca_file=os.environ.get("RECURSION_STAGING_OPENSEARCH_CA_FILE"),
                    )
                    try:
                        if operator._request("DELETE", f"/{key}").get("acknowledged") is not True:
                            raise ValueError("OpenSearch did not acknowledge cleanup.")
                    except OpenSearchError as error:
                        if error.status != 404:
                            raise
                else:
                    from boto3 import client
                    from botocore.config import Config

                    s3 = client("s3", endpoint_url=os.environ["RECURSION_STAGING_S3_ENDPOINT"], region_name="us-east-1",
                                aws_access_key_id=os.environ["RECURSION_STAGING_S3_ACCESS_KEY"],
                                aws_secret_access_key=os.environ["RECURSION_STAGING_S3_SECRET_KEY"],
                                config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                                              connect_timeout=5, read_timeout=15))
                    s3.delete_object(Bucket=bucket, Key=key, VersionId=object_version)

            items = inventory.cleanup(remove, args.limit) if args.apply else inventory.inventory(args.limit)
            print(json.dumps({"dry_run": not args.apply, "items": items}, indent=2))
        except Exception as error:
            staging.error(f"Cannot inventory staging ({type(error).__name__}). Check scoped configuration.")
        return

    command = {"smoke": smoke, "evaluate-smoke": evaluate, "research-smoke": research,
               "model-check": model_check, "research-live": research_live, "retrieval-study": study,
               "repository-fixture": repository_fixture}[args.command]
    if args.command in ("model-check", "research-live"):
        # Model commands fail closed: any config, gateway or provider
        # error is a nonzero exit, and there is never a fake fallback.
        try:
            from .intelligence.model_runtime import load_model_runtime

            runtime = load_model_runtime(args.config)
            os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "true"
            runtime.validate_provider()
            if args.command == "model-check":
                result = runtime.summary()
                result["litellm_version"] = _litellm_version()
            else:
                from .orchestration.live import run_research_live

                result = run_research_live(
                    runtime,
                    objective=args.objective or "Improve document retrieval against the public fixture.")
        except Exception as error:
            command.error(str(error))
        report = json.dumps(result, indent=2, sort_keys=True) + "\n"
        if getattr(args, "output", None) is None:
            print(report, end="")
        else:
            try:
                _write_report(args.output, report)
            except OSError as error:
                command.error(f"could not write report: {error}")
        return
    try:
        if args.command == "smoke":
            result = run_smoke(measure=args.measure)
        elif args.command == "evaluate-smoke":
            raw = sys.stdin.buffer.read(65537)
            if len(raw) > 65536:
                raise ValueError("rankings input exceeds 64 KiB")
            result = evaluate_opensearch_smoke(json.loads(raw), measure=args.measure)
        elif args.command == "repository-fixture":
            from .evaluation.repository_equivalence import repository_fixture_report

            if args.fixture == DEFAULT_FIXTURE:
                result = repository_fixture_report()
            else:
                fixture = FIXTURES[args.fixture]
                result = fixture.experiment() | {"investigation": fixture.investigation()}
                if fixture.followup is not None and result["status"] == "awaiting_followup":
                    result.update(fixture.followup(result))
                if fixture.confirm is not None and result["status"] == "awaiting_confirmation":
                    result.update(fixture.confirm(result["selected_candidate"]))
        elif args.command == "retrieval-study":
            from .evaluation.retrieval_study import run_retrieval_study
            from .evaluation.smoke import load_synthetic_fixture

            if args.fixture is None:
                fixture = load_synthetic_fixture()
            else:
                with args.fixture.open("rb") as stream:
                    raw = stream.read(16 * 1024 * 1024 + 1)
                if len(raw) > 16 * 1024 * 1024:
                    raise ValueError("The public fixture exceeds 16 MiB.")
                fixture = json.loads(raw)
            embedder = _study_embedder(args) if args.semantic else None
            result = run_retrieval_study(fixture, embedder=embedder, repeats=args.repeats)
        else:
            from .orchestration.smoke import run_research_smoke

            result = run_research_smoke()
    except ModuleNotFoundError as error:
        if args.command == "retrieval-study":
            command.error(f"semantic runtime dependencies are unavailable ({error.name})")
        if args.command != "research-smoke":
            raise
        command.error(f"research dependencies are unavailable ({error.name}); use the research Docker target")
    except (OSError, ValueError) as error:
        command.error(str(error))
    except Exception as error:
        if args.command != "retrieval-study":
            raise
        command.error(f"retrieval study could not complete ({type(error).__name__})")

    report = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output is None:
        print(report, end="")
    else:
        try:
            _write_report(args.output, report)
        except OSError as error:
            command.error(f"could not write report: {error}")


def _study_embedder(args):
    if not args.workspace_id or not args.project_id:
        raise ValueError("Semantic studies require a workspace and project.")
    import psycopg

    from .kernel import Scope
    from .knowledge.embedding_usage import ApprovedEmbeddingRoute, EmbeddingLimits, PostgresEmbeddingMeter
    from .knowledge.embeddings import LiteLLMEmbedder

    scope = Scope.parse(args.workspace_id, args.project_id)
    if os.environ.get("RECURSION_ENABLE_HOSTED_EMBEDDINGS") != "1":
        raise ValueError("Hosted embeddings require explicit enablement and a verified scoped route.")
    try:
        approval = ApprovedEmbeddingRoute.from_environment(os.environ)
        if approval.scope != scope:
            raise ValueError("The embedding approval is for a different project.")
        embedder = LiteLLMEmbedder(os.environ["RECURSION_EMBEDDING_MODEL"],
                                  api_key=os.environ.get("RECURSION_EMBEDDING_API_KEY") or None,
                                  api_base=os.environ.get("RECURSION_EMBEDDING_API_BASE") or None,
                                  response_model=approval.response_model)
        limits = EmbeddingLimits.from_environment(os.environ)
        dsn = os.environ["RECURSION_KNOWLEDGE_DSN"]
    except KeyError:
        raise ValueError("Configure the embedding route, quota, price and scoped database login.") from None

    def connect():
        connection = psycopg.connect(dsn, autocommit=True, connect_timeout=5)
        try:
            if connection.execute("""
                SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
                FROM pg_roles WHERE rolname = session_user
            """).fetchone() != (False,):
                raise ValueError("Use a scoped embedding database login.")
            connection.execute("SET ROLE ar_control")
        except BaseException:
            connection.close()
            raise
        return connection

    meter = PostgresEmbeddingMeter(connect, embedder, limits, approval=approval)

    class StudyEmbedder:
        model_version = embedder.model_version
        dimension = embedder.dimension
        test_double = False
        calls = 0
        cost_micros = 0

        def record(self, micros):
            self.calls += 1
            self.cost_micros += micros

        def embed(self, text):
            return meter.embed(scope, [text], record=self.record)[0]

    return StudyEmbedder()


if __name__ == "__main__":
    main()
