"""Centralized, typed runtime configuration for Recursion API and workers."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field

from .runtime_mode import ApiMode

EnvironmentName = Literal["development", "container", "test"]

DEFAULT_COMPOSE_PROJECT = "recursion-dev"
DEFAULT_DEV_POSTGRES_PORT = 15432
DEFAULT_DEV_OPENSEARCH_PORT = 19200
DEFAULT_DEV_S3_PORT = 19000
DEFAULT_DEV_API_PORT = 18000
DEFAULT_DEV_WEB_PORT = 5175

DEFAULT_CONTAINER_POSTGRES_PORT = 5432
DEFAULT_CONTAINER_OPENSEARCH_PORT = 9200
DEFAULT_CONTAINER_S3_PORT = 9000
DEFAULT_CONTAINER_API_PORT = 8000

DEFAULT_JWT_ISSUER = "https://idp.local/realms/recursion"
DEFAULT_JWT_AUDIENCE = "recursion-api"

_SECRET_SUBSTRINGS = ("PASSWORD", "SECRET", "KEY", "TOKEN", "DSN")


def repo_root() -> Path:
    """Return the repository root containing pyproject.toml."""
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return Path.cwd()


def load_dotenv_file(env_path: Path | None = None) -> dict[str, str]:
    """Parse a dotenv file without mutating os.environ or logging values."""
    target = env_path if env_path is not None else repo_root() / ".env"
    if not target.is_file():
        return {}
    parsed: dict[str, str] = {}
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        parsed[key] = value
    return parsed


def merge_environment(
    environ: Mapping[str, str] | None = None,
    *,
    env_file: Path | None = None,
    use_dotenv: bool = True,
) -> dict[str, str]:
    """Combine .env defaults with explicit process environment overrides."""
    base = dict(os.environ if environ is None else environ)
    if not use_dotenv:
        return base
    for key, value in load_dotenv_file(env_file).items():
        if key not in base or base[key] == "":
            base[key] = value
    return base


def detect_environment(
    environ: Mapping[str, str],
    explicit: EnvironmentName | None = None,
) -> EnvironmentName:
    """Determine runtime environment without side effects."""
    if explicit is not None:
        return explicit
    raw = environ.get("RECURSION_ENVIRONMENT", "").strip().lower()
    if raw:
        if raw not in ("development", "container", "test"):
            raise ValueError("RECURSION_ENVIRONMENT must be development, container, or test.")
        return raw  # type: ignore[return-value]
    if environ.get("RECURSION_CONTAINER") == "1" or Path("/.dockerenv").exists():
        return "container"
    return "development"


def local_objective_models_enabled(environ: Mapping[str, str], dsn: str) -> bool:
    if environ.get("RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS") != "1":
        return False
    from psycopg.conninfo import conninfo_to_dict

    database = conninfo_to_dict(dsn)
    if environ.get("RECURSION_ENABLE_REHEARSAL_LOCAL_OBJECTIVE_MODELS") == "1":
        # The local launcher must separately verify the owned disposable
        # container and its loopback binding before setting these pins.
        approved_port = environ.get("RECURSION_REHEARSAL_POSTGRES_PORT", "")
        if (detect_environment(environ) != "development" or Path("/.dockerenv").exists()
                or environ.get("RECURSION_CONTAINER") == "1"
                or environ.get("RECURSION_COMPOSE_PROJECT", DEFAULT_COMPOSE_PROJECT) != "recursion-dev"
                or environ.get("RECURSION_API_HOST", "127.0.0.1") != "127.0.0.1"
                or environ.get("RECURSION_REHEARSAL_WORKSPACE_ID") != "91cce7eb-ed65-41c3-a476-c4cdc7396ce3"
                or len(approved_port) != 5 or not approved_port.isascii() or not approved_port.isdecimal()
                or not 32768 <= int(approved_port) <= 65535
                or database.get("host") != "127.0.0.1" or database.get("port") != approved_port
                or database.get("dbname") != "recursion_rehearsal_071_087"
                or {"service", "hostaddr"} & database.keys()
                or environ.get("PGHOSTADDR") or environ.get("PGSERVICE")):
            raise ValueError("Rehearsal model execution requires the pinned disposable loopback database and lab workspace.")
        return True

    if (detect_environment(environ) != "development" or Path("/.dockerenv").exists()
        or environ.get("RECURSION_COMPOSE_PROJECT", DEFAULT_COMPOSE_PROJECT) != "recursion-dev"
        or environ.get("RECURSION_API_HOST", "127.0.0.1") != "127.0.0.1"
        or database.get("host") != "127.0.0.1" or database.get("port") != "15432"
        or database.get("dbname") != "recursion" or database.get("service") or database.get("hostaddr")):
        raise ValueError("Local objective models require the native loopback recursion-dev API and PostgreSQL.")
    return True


def _parse_port(raw: str | None, default: int, name: str) -> int:
    if not raw or not raw.strip():
        return default
    try:
        port = int(raw.strip())
    except ValueError as error:
        raise ValueError(f"{name} must be an integer between 1 and 65535.") from error
    if not 1 <= port <= 65535:
        raise ValueError(f"{name} must be an integer between 1 and 65535.")
    return port


def _replace_url_host_port(url: str, *, new_host: str, new_port: int) -> str:
    parsed = urlsplit(url)
    if not parsed.hostname:
        return url
    auth = ""
    if parsed.username is not None:
        auth = quote(parsed.username, safe="")
        if parsed.password is not None:
            auth += f":{quote(parsed.password, safe='')}"
        auth += "@"
    host_part = f"[{new_host}]" if ":" in new_host else new_host
    netloc = f"{auth}{host_part}:{new_port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def translate_postgres_dsn(
    dsn: str,
    *,
    environment: EnvironmentName,
    host: str,
    port: int,
) -> str:
    """Translate container-only 'postgres' hostnames for host development."""
    cleaned = dsn.strip()
    if not cleaned or environment != "development":
        return cleaned
    parsed = urlsplit(cleaned)
    if parsed.hostname == "postgres":
        return _replace_url_host_port(cleaned, new_host=host, new_port=port)
    return cleaned


def translate_s3_endpoint(
    endpoint: str,
    *,
    environment: EnvironmentName,
    port: int,
    default_when_empty: bool = False,
) -> str:
    """Translate container-only 'object-store' endpoints for host development."""
    cleaned = endpoint.strip()
    if environment != "development":
        return cleaned
    if not cleaned:
        return f"http://127.0.0.1:{port}" if default_when_empty else ""
    parsed = urlsplit(cleaned)
    if parsed.hostname == "object-store":
        return _replace_url_host_port(cleaned, new_host="127.0.0.1", new_port=port)
    return cleaned


def translate_opensearch_url(
    url: str,
    *,
    environment: EnvironmentName,
    port: int,
) -> str:
    """Translate container-only 'node-0.example.com' URLs for host development."""
    cleaned = url.strip()
    if not cleaned or environment != "development":
        return cleaned
    parsed = urlsplit(cleaned)
    if parsed.hostname == "node-0.example.com":
        return _replace_url_host_port(cleaned, new_host="127.0.0.1", new_port=port)
    return cleaned


def resolve_local_path(
    raw: str,
    *,
    environment: EnvironmentName,
    root: Path,
    container_mappings: Mapping[str, Path] | None = None,
) -> str:
    """Resolve container or relative paths into host filesystem paths when in development."""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if environment == "development":
        if container_mappings and cleaned in container_mappings:
            return str(container_mappings[cleaned])
        candidate = Path(cleaned)
        if not candidate.is_absolute():
            return str((root / candidate).resolve())
    return cleaned


class _SettingsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DatabaseSettings(_SettingsModel):
    """PostgreSQL connection settings without exposing credential strings in repr."""

    host: str
    port: int
    database: str
    migration_user: str
    migration_password: str = Field(default="", repr=False)
    admin_password: str = Field(default="", repr=False)
    report_catalog_dsn: str = Field(default="", repr=False)
    knowledge_dsn: str = Field(default="", repr=False)
    research_dsn: str = Field(default="", repr=False)
    ranking_dsn: str = Field(default="", repr=False)
    evaluator_dsn: str = Field(default="", repr=False)
    importer_dsn: str = Field(default="", repr=False)
    report_publisher_dsn: str = Field(default="", repr=False)


class StorageSettings(_SettingsModel):
    """MinIO / S3 connection settings without exposing secrets in repr."""

    port: int
    endpoint: str
    root_access_key: str = Field(default="", repr=False)
    root_secret_key: str = Field(default="", repr=False)
    kms_secret_key: str = Field(default="", repr=False)
    api_access_key: str = Field(default="", repr=False)
    api_secret_key: str = Field(default="", repr=False)
    knowledge_access_key: str = Field(default="", repr=False)
    knowledge_secret_key: str = Field(default="", repr=False)
    ranking_access_key: str = Field(default="", repr=False)
    ranking_secret_key: str = Field(default="", repr=False)
    evaluator_access_key: str = Field(default="", repr=False)
    evaluator_secret_key: str = Field(default="", repr=False)
    evaluator_source_access_key: str = Field(default="", repr=False)
    evaluator_source_secret_key: str = Field(default="", repr=False)
    report_access_key: str = Field(default="", repr=False)
    report_secret_key: str = Field(default="", repr=False)


class SearchSettings(_SettingsModel):
    """OpenSearch TLS endpoint and scoped credential settings."""

    port: int
    ca_file: str
    api_url: str
    api_username: str
    api_password: str = Field(default="", repr=False)
    knowledge_url: str
    knowledge_username: str
    knowledge_password: str = Field(default="", repr=False)
    research_url: str
    research_username: str
    research_password: str = Field(default="", repr=False)
    ranking_url: str
    ranking_username: str
    ranking_password: str = Field(default="", repr=False)
    evaluator_url: str
    evaluator_username: str
    evaluator_password: str = Field(default="", repr=False)
    admin_password: str = Field(default="", repr=False)
    benchmark_password: str = Field(default="", repr=False)


class ModelSettings(_SettingsModel):
    """Model runtime and embedding policy settings."""

    mode: Literal["fake", "litellm"] = "fake"
    runtime_config: str = ""
    api_runtime_config: str = ""
    enable_metered_objective_research: bool = False
    objective_public_hosts: str = ""
    enable_hosted_embeddings: bool = False
    embedding_model: str = ""
    embedding_api_base: str = ""
    embedding_api_key: str = Field(default="", repr=False)
    planner_model: str = ""
    research_model: str = ""
    reasoning_model: str = ""
    local_retrieval_model: str = ""
    local_retrieval_sha256: str = ""


class RuntimeSettings(_SettingsModel):
    """Top-level typed runtime configuration for Recursion."""

    environment: EnvironmentName
    compose_project: str
    api_mode: ApiMode
    api_host: str
    api_port: int
    web_host: str
    web_port: int
    local_sign_in: bool
    jwt_issuer: str
    jwt_audience: str
    jwt_secret: str = Field(default="", repr=False)
    repository_fixture_enabled: bool = False
    queued_repository_intake_enabled: bool = False
    worker_workspace_id: str = ""
    worker_project_id: str = ""
    database: DatabaseSettings
    storage: StorageSettings
    search: SearchSettings
    models: ModelSettings

    def redacted_summary(self) -> dict[str, object]:
        """Return a safe diagnostic summary containing no credentials or keys."""
        return {
            "environment": self.environment,
            "compose_project": self.compose_project,
            "api_mode": self.api_mode.value,
            "api_origin": f"http://{self.api_host}:{self.api_port}",
            "web_origin": f"http://{self.web_host}:{self.web_port}",
            "local_sign_in": self.local_sign_in,
            "jwt_secret_configured": len(self.jwt_secret.strip().encode()) >= 32,
            "postgres_host": self.database.host,
            "postgres_port": self.database.port,
            "postgres_db": self.database.database,
            "s3_endpoint": self.storage.endpoint or "(unset)",
            "opensearch_ca_file": self.search.ca_file or "(unset)",
            "api_opensearch_url": self.search.api_url or "(unset)",
            "knowledge_opensearch_url": self.search.knowledge_url or "(unset)",
            "model_mode": self.models.mode,
            "hosted_embeddings_enabled": self.models.enable_hosted_embeddings,
            "repository_fixture_enabled": self.repository_fixture_enabled,
            "queued_repository_intake_enabled": self.queued_repository_intake_enabled,
        }


def load_settings(
    environ: Mapping[str, str] | None = None,
    *,
    env_file: Path | None = None,
    use_dotenv: bool | None = None,
    environment: EnvironmentName | None = None,
    project_root: Path | None = None,
) -> RuntimeSettings:
    """Load and validate centralized runtime settings from environment and optional .env."""
    if use_dotenv is None:
        use_dotenv = environ is None
    env = merge_environment(environ, env_file=env_file, use_dotenv=use_dotenv)
    resolved_env = detect_environment(env, explicit=environment)
    root = project_root if project_root is not None else repo_root()

    raw_mode = env.get("RECURSION_API_MODE", ApiMode.DURABLE.value).strip() or ApiMode.DURABLE.value
    try:
        api_mode = ApiMode(raw_mode)
    except ValueError as error:
        raise ValueError("RECURSION_API_MODE must be durable or demo.") from error

    is_dev = resolved_env == "development"
    default_pg_host = "127.0.0.1" if is_dev else "postgres"
    pg_host = env.get("RECURSION_POSTGRES_HOST", "").strip() or default_pg_host
    pg_port = _parse_port(
        env.get("RECURSION_POSTGRES_PORT"),
        DEFAULT_DEV_POSTGRES_PORT if is_dev else DEFAULT_CONTAINER_POSTGRES_PORT,
        "RECURSION_POSTGRES_PORT",
    )
    s3_port = _parse_port(
        env.get("RECURSION_S3_PORT"),
        DEFAULT_DEV_S3_PORT if is_dev else DEFAULT_CONTAINER_S3_PORT,
        "RECURSION_S3_PORT",
    )
    os_port = _parse_port(
        env.get("RECURSION_OPENSEARCH_PORT"),
        DEFAULT_DEV_OPENSEARCH_PORT if is_dev else DEFAULT_CONTAINER_OPENSEARCH_PORT,
        "RECURSION_OPENSEARCH_PORT",
    )
    api_host = env.get("RECURSION_API_HOST", "").strip() or (
        "127.0.0.1" if (is_dev or api_mode is ApiMode.DEMO) else "0.0.0.0"
    )
    api_port = _parse_port(
        env.get("RECURSION_API_PORT"),
        DEFAULT_DEV_API_PORT if is_dev else DEFAULT_CONTAINER_API_PORT,
        "RECURSION_API_PORT",
    )
    web_host = env.get("RECURSION_WEB_HOST", "").strip() or "127.0.0.1"
    web_port = _parse_port(env.get("RECURSION_WEB_PORT"), DEFAULT_DEV_WEB_PORT, "RECURSION_WEB_PORT")

    ca_mappings = {"/run/recursion/opensearch-ca.pem": root / ".local" / "opensearch-ca.pem"}
    default_ca = str(root / ".local" / "opensearch-ca.pem") if (is_dev and (root / ".local" / "opensearch-ca.pem").is_file()) else ""
    raw_ca = (
        env.get("RECURSION_OPENSEARCH_CA_FILE", "").strip()
        or env.get("RECURSION_API_OPENSEARCH_CA_FILE", "").strip()
        or env.get("RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE", "").strip()
        or default_ca
    )
    ca_file = resolve_local_path(raw_ca, environment=resolved_env, root=root, container_mappings=ca_mappings)

    model_mappings = {"/app/config/model-runtime.json": root / "config" / "model-runtime.example.json"}
    local_model_json = root / ".local" / "model-runtime.json"
    if local_model_json.is_file():
        model_mappings["/app/config/model-runtime.json"] = local_model_json

    model_mode = (env.get("RECURSION_MODEL_MODE", "fake").strip().lower() or "fake")
    if model_mode not in ("fake", "litellm"):
        raise ValueError("RECURSION_MODEL_MODE must be fake or litellm.")

    raw_s3_endpoint = env.get("RECURSION_API_S3_ENDPOINT", "").strip() or env.get("RECURSION_S3_ENDPOINT", "").strip()
    s3_endpoint = translate_s3_endpoint(
        raw_s3_endpoint,
        environment=resolved_env,
        port=s3_port,
        default_when_empty=(is_dev and api_mode is ApiMode.DURABLE),
    )

    def _dsn(name: str) -> str:
        return translate_postgres_dsn(
            env.get(name, ""),
            environment=resolved_env,
            host=pg_host,
            port=pg_port,
        )

    def _os_url(name: str, *, password: str = "") -> str:
        explicit_url = env.get(name, "").strip()
        if explicit_url:
            return translate_opensearch_url(explicit_url, environment=resolved_env, port=os_port)
        if is_dev and password and ca_file and Path(ca_file).is_file():
            return f"https://127.0.0.1:{os_port}"
        return ""

    database = DatabaseSettings(
        host=pg_host,
        port=pg_port,
        database=env.get("RECURSION_POSTGRES_DB", "").strip() or "recursion",
        migration_user=env.get("RECURSION_MIGRATION_USER", "").strip() or "recursion_migrator",
        migration_password=env.get("RECURSION_MIGRATION_PASSWORD", ""),
        admin_password=env.get("RECURSION_POSTGRES_PASSWORD", ""),
        report_catalog_dsn=_dsn("RECURSION_API_REPORT_CATALOG_DSN"),
        knowledge_dsn=_dsn("RECURSION_KNOWLEDGE_DSN"),
        research_dsn=_dsn("RECURSION_RESEARCH_DSN"),
        ranking_dsn=_dsn("RECURSION_RANKING_DSN"),
        evaluator_dsn=_dsn("RECURSION_PRIVATE_EVALUATOR_DSN"),
        importer_dsn=_dsn("RECURSION_PRIVATE_IMPORT_DSN"),
        report_publisher_dsn=_dsn("RECURSION_REPORT_PUBLISHER_DSN"),
    )

    storage = StorageSettings(
        port=s3_port,
        endpoint=s3_endpoint,
        root_access_key=env.get("RECURSION_S3_ACCESS_KEY", ""),
        root_secret_key=env.get("RECURSION_S3_SECRET_KEY", ""),
        kms_secret_key=env.get("RECURSION_MINIO_KMS_SECRET_KEY", ""),
        api_access_key=env.get("RECURSION_API_S3_ACCESS_KEY", ""),
        api_secret_key=env.get("RECURSION_API_S3_SECRET_KEY", ""),
        knowledge_access_key=env.get("RECURSION_KNOWLEDGE_S3_ACCESS_KEY", ""),
        knowledge_secret_key=env.get("RECURSION_KNOWLEDGE_S3_SECRET_KEY", ""),
        ranking_access_key=env.get("RECURSION_RANKING_S3_ACCESS_KEY", ""),
        ranking_secret_key=env.get("RECURSION_RANKING_S3_SECRET_KEY", ""),
        evaluator_access_key=env.get("RECURSION_EVALUATOR_S3_ACCESS_KEY", ""),
        evaluator_secret_key=env.get("RECURSION_EVALUATOR_S3_SECRET_KEY", ""),
        evaluator_source_access_key=env.get("RECURSION_EVALUATOR_SOURCE_ACCESS_KEY", ""),
        evaluator_source_secret_key=env.get("RECURSION_EVALUATOR_SOURCE_SECRET_KEY", ""),
        report_access_key=env.get("RECURSION_REPORT_S3_ACCESS_KEY", ""),
        report_secret_key=env.get("RECURSION_REPORT_S3_SECRET_KEY", ""),
    )

    api_os_password = env.get("RECURSION_API_OPENSEARCH_PASSWORD", "")
    knowledge_os_password = env.get("RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD", "")
    research_os_password = env.get("RECURSION_RESEARCH_OPENSEARCH_PASSWORD", "")
    evaluator_os_password = env.get("RECURSION_EVALUATOR_OPENSEARCH_PASSWORD", "")

    search = SearchSettings(
        port=os_port,
        ca_file=ca_file,
        api_url=_os_url("RECURSION_API_OPENSEARCH_URL", password=api_os_password),
        api_username=env.get("RECURSION_API_OPENSEARCH_USERNAME", "").strip() or "recursion_campaign",
        api_password=api_os_password,
        knowledge_url=_os_url("RECURSION_KNOWLEDGE_OPENSEARCH_URL", password=knowledge_os_password),
        knowledge_username=env.get("RECURSION_KNOWLEDGE_OPENSEARCH_USERNAME", "").strip() or "recursion_knowledge",
        knowledge_password=knowledge_os_password,
        research_url=_os_url("RECURSION_RESEARCH_OPENSEARCH_URL", password=research_os_password),
        research_username=env.get("RECURSION_RESEARCH_OPENSEARCH_USERNAME", "").strip() or "recursion_research",
        research_password=research_os_password,
        ranking_url=_os_url("RECURSION_RANKING_OPENSEARCH_URL", password=api_os_password),
        ranking_username=env.get("RECURSION_RANKING_OPENSEARCH_USERNAME", "").strip() or "recursion_campaign",
        ranking_password=api_os_password,
        evaluator_url=_os_url("RECURSION_EVALUATOR_OPENSEARCH_URL", password=evaluator_os_password),
        evaluator_username=env.get("RECURSION_EVALUATOR_OPENSEARCH_USERNAME", "").strip() or "recursion_development_review",
        evaluator_password=evaluator_os_password,
        admin_password=env.get("RECURSION_OPENSEARCH_PASSWORD", ""),
        benchmark_password=env.get("RECURSION_OPENSEARCH_BENCHMARK_PASSWORD", ""),
    )

    models = ModelSettings(
        mode=model_mode,  # type: ignore[arg-type]
        runtime_config=resolve_local_path(
            env.get("RECURSION_MODEL_RUNTIME_CONFIG", ""),
            environment=resolved_env,
            root=root,
            container_mappings=model_mappings,
        ),
        api_runtime_config=resolve_local_path(
            env.get("RECURSION_API_MODEL_RUNTIME_CONFIG", ""),
            environment=resolved_env,
            root=root,
            container_mappings=model_mappings,
        ),
        enable_hosted_embeddings=env.get("RECURSION_ENABLE_HOSTED_EMBEDDINGS") == "1",
        enable_metered_objective_research=env.get("RECURSION_ENABLE_METERED_OBJECTIVE_RESEARCH") == "1",
        objective_public_hosts=env.get("RECURSION_OBJECTIVE_PUBLIC_HOSTS", "").strip(),
        embedding_model=env.get("RECURSION_EMBEDDING_MODEL", "").strip(),
        embedding_api_base=env.get("RECURSION_EMBEDDING_API_BASE", "").strip(),
        embedding_api_key=env.get("RECURSION_EMBEDDING_API_KEY", ""),
        planner_model=env.get("RECURSION_PLANNER_MODEL", "").strip(),
        research_model=env.get("RECURSION_RESEARCH_MODEL", "").strip(),
        reasoning_model=env.get("RECURSION_REASONING_MODEL", "").strip(),
        local_retrieval_model=resolve_local_path(
            env.get("RECURSION_LOCAL_RETRIEVAL_MODEL", ""),
            environment=resolved_env,
            root=root,
        ),
        local_retrieval_sha256=env.get("RECURSION_LOCAL_RETRIEVAL_SHA256", "").strip(),
    )

    return RuntimeSettings(
        environment=resolved_env,
        compose_project=env.get("RECURSION_COMPOSE_PROJECT", "").strip() or DEFAULT_COMPOSE_PROJECT,
        api_mode=api_mode,
        api_host=api_host,
        api_port=api_port,
        web_host=web_host,
        web_port=web_port,
        local_sign_in=env.get("RECURSION_LOCAL_SIGN_IN") == "1",
        jwt_issuer=env.get("RECURSION_API_JWT_ISSUER", "").strip() or DEFAULT_JWT_ISSUER,
        jwt_audience=env.get("RECURSION_API_JWT_AUDIENCE", "").strip() or DEFAULT_JWT_AUDIENCE,
        jwt_secret=env.get("RECURSION_API_JWT_SECRET", ""),
        repository_fixture_enabled=env.get("RECURSION_ENABLE_REPOSITORY_FIXTURE") == "1",
        queued_repository_intake_enabled=env.get("RECURSION_ENABLE_QUEUED_REPOSITORY_INTAKE") == "1",
        worker_workspace_id=env.get("RECURSION_WORKER_WORKSPACE_ID", "").strip(),
        worker_project_id=env.get("RECURSION_WORKER_PROJECT_ID", "").strip(),
        database=database,
        storage=storage,
        search=search,
        models=models,
    )


def validate_api_settings(settings: RuntimeSettings) -> None:
    """Validate required API configuration with explicit missing-variable errors."""
    if len(settings.jwt_secret.strip().encode()) < 32:
        raise ValueError("RECURSION_API_JWT_SECRET must contain at least 32 bytes.")
    if settings.api_mode is ApiMode.DURABLE:
        missing: list[str] = []
        if not settings.database.report_catalog_dsn:
            missing.append("RECURSION_API_REPORT_CATALOG_DSN")
        if not settings.storage.endpoint:
            missing.append("RECURSION_API_S3_ENDPOINT")
        if not settings.storage.api_access_key:
            missing.append("RECURSION_API_S3_ACCESS_KEY")
        if not settings.storage.api_secret_key:
            missing.append("RECURSION_API_S3_SECRET_KEY")
        if missing:
            raise ValueError(f"Durable API requires {', '.join(missing)}.")


def build_api_process_environment(
    settings: RuntimeSettings,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a role-filtered environment for the API process (no DB/S3/OS admin secrets)."""
    source = os.environ if base_env is None else base_env
    env = {
        key: value
        for key, value in source.items()
        if not key.startswith(("RECURSION_", "KAFKA_")) and not any(s in key for s in _SECRET_SUBSTRINGS)
    }
    env.update({
        "RECURSION_ENVIRONMENT": settings.environment,
        "RECURSION_API_MODE": settings.api_mode.value,
        "RECURSION_API_HOST": settings.api_host,
        "RECURSION_API_PORT": str(settings.api_port),
        "RECURSION_WEB_HOST": settings.web_host,
        "RECURSION_WEB_PORT": str(settings.web_port),
        "RECURSION_POSTGRES_HOST": settings.database.host,
        "RECURSION_POSTGRES_PORT": str(settings.database.port),
        "RECURSION_POSTGRES_DB": settings.database.database,
        "RECURSION_API_JWT_SECRET": settings.jwt_secret,
        "RECURSION_API_JWT_ISSUER": settings.jwt_issuer,
        "RECURSION_API_JWT_AUDIENCE": settings.jwt_audience,
        "RECURSION_LOCAL_SIGN_IN": "1" if settings.local_sign_in else "0",
        "RECURSION_COMPOSE_PROJECT": settings.compose_project,
        "RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS": merge_environment(source).get("RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS", "0"),
        "RECURSION_ENABLE_REPOSITORY_FIXTURE": "1" if settings.repository_fixture_enabled else "0",
        "RECURSION_ENABLE_QUEUED_REPOSITORY_INTAKE": "1" if settings.queued_repository_intake_enabled else "0",
        "RECURSION_ENABLE_HOSTED_EMBEDDINGS": "1" if settings.models.enable_hosted_embeddings else "0",
        "RECURSION_MODEL_MODE": settings.models.mode,
        "RECURSION_ENABLE_METERED_OBJECTIVE_RESEARCH": "1" if settings.models.enable_metered_objective_research else "0",
        "RECURSION_OBJECTIVE_PUBLIC_HOSTS": settings.models.objective_public_hosts,
    })
    if settings.api_mode is ApiMode.DURABLE:
        env.update({
            "RECURSION_API_REPORT_CATALOG_DSN": settings.database.report_catalog_dsn,
            "RECURSION_API_S3_ENDPOINT": settings.storage.endpoint,
            "RECURSION_API_S3_ACCESS_KEY": settings.storage.api_access_key,
            "RECURSION_API_S3_SECRET_KEY": settings.storage.api_secret_key,
        })
    if settings.search.api_url:
        env.update({
            "RECURSION_API_OPENSEARCH_URL": settings.search.api_url,
            "RECURSION_API_OPENSEARCH_USERNAME": settings.search.api_username,
            "RECURSION_API_OPENSEARCH_PASSWORD": settings.search.api_password,
            "RECURSION_API_OPENSEARCH_CA_FILE": settings.search.ca_file,
        })
    if settings.search.knowledge_url:
        env.update({
            "RECURSION_KNOWLEDGE_OPENSEARCH_URL": settings.search.knowledge_url,
            "RECURSION_KNOWLEDGE_OPENSEARCH_USERNAME": settings.search.knowledge_username,
            "RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD": settings.search.knowledge_password,
            "RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE": settings.search.ca_file,
        })
    if settings.models.api_runtime_config:
        env["RECURSION_API_MODEL_RUNTIME_CONFIG"] = settings.models.api_runtime_config
    if merge_environment(source).get("KAFKA_ENABLED", "").strip().lower() in ("1", "true"):
        env["RECURSION_RESEARCH_INITIATION_OUTBOX"] = "1"
    if settings.models.local_retrieval_model and settings.models.local_retrieval_sha256:
        env["RECURSION_LOCAL_RETRIEVAL_MODEL"] = settings.models.local_retrieval_model
        env["RECURSION_LOCAL_RETRIEVAL_SHA256"] = settings.models.local_retrieval_sha256
    if interpretation_tokens := merge_environment(source).get("RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS", "").strip():
        env["RECURSION_OBJECTIVE_INTERPRETATION_MAX_OUTPUT_TOKENS"] = interpretation_tokens
    return env


def build_web_process_environment(
    settings: RuntimeSettings,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a secret-free environment for the Vite development server."""
    source = os.environ if base_env is None else base_env
    env = {
        key: value
        for key, value in source.items()
        if not key.startswith(("RECURSION_", "KAFKA_")) and not any(s in key for s in _SECRET_SUBSTRINGS)
    }
    env["RECURSION_API_PORT"] = str(settings.api_port)
    env["RECURSION_API_HOST"] = settings.api_host
    env["RECURSION_WEB_PORT"] = str(settings.web_port)
    env["RECURSION_WEB_HOST"] = settings.web_host
    return env


def build_worker_process_environment(
    settings: RuntimeSettings,
    role: Literal["knowledge", "campaigns", "reports", "research", "repository-fixture"],
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a role-filtered subprocess environment for a trusted host worker."""
    source = os.environ if base_env is None else base_env
    env = {
        key: value
        for key, value in source.items()
        if not key.startswith(("RECURSION_", "KAFKA_")) and not any(s in key for s in _SECRET_SUBSTRINGS)
    }
    env["RECURSION_ENVIRONMENT"] = settings.environment
    env["RECURSION_MODEL_MODE"] = settings.models.mode
    env["RECURSION_ENABLE_HOSTED_EMBEDDINGS"] = "1" if settings.models.enable_hosted_embeddings else "0"
    if settings.models.local_retrieval_model and settings.models.local_retrieval_sha256:
        env["RECURSION_LOCAL_RETRIEVAL_MODEL"] = settings.models.local_retrieval_model
        env["RECURSION_LOCAL_RETRIEVAL_SHA256"] = settings.models.local_retrieval_sha256

    if role == "knowledge":
        os_url = settings.search.knowledge_url or f"https://127.0.0.1:{settings.search.port}"
        env.update({
            "RECURSION_KNOWLEDGE_DSN": settings.database.knowledge_dsn,
            "RECURSION_API_S3_ENDPOINT": settings.storage.endpoint,
            "RECURSION_API_S3_ACCESS_KEY": settings.storage.knowledge_access_key,
            "RECURSION_API_S3_SECRET_KEY": settings.storage.knowledge_secret_key,
            "RECURSION_KNOWLEDGE_OPENSEARCH_URL": os_url,
            "RECURSION_KNOWLEDGE_OPENSEARCH_USERNAME": settings.search.knowledge_username,
            "RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD": settings.search.knowledge_password,
            "RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE": settings.search.ca_file,
        })
        if settings.models.embedding_model:
            env["RECURSION_EMBEDDING_MODEL"] = settings.models.embedding_model
        if settings.models.enable_hosted_embeddings and settings.models.embedding_api_key:
            env["RECURSION_EMBEDDING_API_KEY"] = settings.models.embedding_api_key
        if settings.models.embedding_api_base:
            env["RECURSION_EMBEDDING_API_BASE"] = settings.models.embedding_api_base
    elif role == "campaigns":
        os_url = settings.search.ranking_url or settings.search.api_url or f"https://127.0.0.1:{settings.search.port}"
        env.update({
            "RECURSION_RANKING_DSN": settings.database.ranking_dsn,
            "RECURSION_RANKING_S3_ENDPOINT": settings.storage.endpoint,
            "RECURSION_RANKING_S3_ACCESS_KEY": settings.storage.ranking_access_key,
            "RECURSION_RANKING_S3_SECRET_KEY": settings.storage.ranking_secret_key,
            "RECURSION_RANKING_OPENSEARCH_URL": os_url,
            "RECURSION_RANKING_OPENSEARCH_USERNAME": settings.search.ranking_username,
            "RECURSION_RANKING_OPENSEARCH_PASSWORD": settings.search.ranking_password,
            "RECURSION_RANKING_OPENSEARCH_CA_FILE": settings.search.ca_file,
        })
    elif role == "reports":
        env.update({
            "RECURSION_REPORT_PUBLISHER_DSN": settings.database.report_publisher_dsn,
            "RECURSION_REPORT_S3_ENDPOINT": settings.storage.endpoint,
            "RECURSION_REPORT_S3_ACCESS_KEY": settings.storage.report_access_key,
            "RECURSION_REPORT_S3_SECRET_KEY": settings.storage.report_secret_key,
        })
    elif role == "research":
        env.update({
            "RECURSION_RESEARCH_DSN": settings.database.research_dsn,
            "RECURSION_API_MODEL_RUNTIME_CONFIG": settings.models.api_runtime_config or settings.models.runtime_config,
        })
        if checkpoint_dsn := merge_environment(source).get("RECURSION_RESEARCH_CHECKPOINT_DSN"):
            env["RECURSION_RESEARCH_CHECKPOINT_DSN"] = checkpoint_dsn
        if settings.search.research_url and settings.search.research_password:
            env.update({
                "RECURSION_RESEARCH_OPENSEARCH_URL": settings.search.research_url,
                "RECURSION_RESEARCH_OPENSEARCH_PASSWORD": settings.search.research_password,
                "RECURSION_RESEARCH_OPENSEARCH_CA_FILE": settings.search.ca_file,
            })
        for passthrough in (
            "RECURSION_PLANNER_MODEL", "RECURSION_RESEARCH_MODEL", "RECURSION_REASONING_MODEL",
            "RECURSION_PLANNER_PROVIDER", "RECURSION_RESEARCH_PROVIDER", "RECURSION_REASONING_PROVIDER",
            "RECURSION_PLANNER_API_KEY", "RECURSION_RESEARCH_API_KEY", "RECURSION_REASONING_API_KEY",
            "RECURSION_PLANNER_API_BASE", "RECURSION_RESEARCH_API_BASE", "RECURSION_REASONING_API_BASE",
        ):
            if val := source.get(passthrough):
                env[passthrough] = val
    elif role == "repository-fixture":
        worker_settings = merge_environment(source)
        local_models = worker_settings.get("RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS", "0")
        from ..persistence.research_kafka import KAFKA_ENV_KEYS

        env.update({key: worker_settings[key] for key in KAFKA_ENV_KEYS if key in worker_settings})
        if checkpoint_dsn := worker_settings.get("RECURSION_RESEARCH_CHECKPOINT_DSN"):
            env["RECURSION_RESEARCH_CHECKPOINT_DSN"] = checkpoint_dsn
        env.update({
            "RECURSION_COMPOSE_PROJECT": settings.compose_project,
            "RECURSION_API_HOST": settings.api_host,
            "RECURSION_ENABLE_LOCAL_OBJECTIVE_MODELS": local_models,
            "RECURSION_API_REPORT_CATALOG_DSN": settings.database.report_catalog_dsn,
            "RECURSION_ENABLE_QUEUED_REPOSITORY_INTAKE": "1" if settings.queued_repository_intake_enabled else "0",
            "RECURSION_ENABLE_METERED_OBJECTIVE_RESEARCH": "1" if settings.models.enable_metered_objective_research else "0",
            "RECURSION_OBJECTIVE_PUBLIC_HOSTS": settings.models.objective_public_hosts,
        })
        if settings.models.mode == "litellm" or local_models == "1":
            env["RECURSION_API_MODEL_RUNTIME_CONFIG"] = settings.models.api_runtime_config or settings.models.runtime_config
            if settings.search.knowledge_url:
                env.update({
                    "RECURSION_KNOWLEDGE_OPENSEARCH_URL": settings.search.knowledge_url,
                    "RECURSION_KNOWLEDGE_OPENSEARCH_USERNAME": settings.search.knowledge_username,
                    "RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD": settings.search.knowledge_password,
                    "RECURSION_KNOWLEDGE_OPENSEARCH_CA_FILE": settings.search.ca_file,
                })
        if settings.queued_repository_intake_enabled:
            env.update({
                "RECURSION_API_S3_ENDPOINT": settings.storage.endpoint,
                "RECURSION_API_S3_ACCESS_KEY": settings.storage.api_access_key,
                "RECURSION_API_S3_SECRET_KEY": settings.storage.api_secret_key,
            })
    return env
