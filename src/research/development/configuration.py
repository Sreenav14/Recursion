"""Development configuration, Compose helpers, and worker registry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..api.settings import (
    DEFAULT_COMPOSE_PROJECT,
    RuntimeSettings,
    build_api_process_environment,
    build_web_process_environment,
    build_worker_process_environment,
    load_settings,
    merge_environment,
    repo_root,
)

INFRA_SERVICES = ("postgres", "opensearch", "object-store")


@dataclass(frozen=True)
class WorkerDefinition:
    name: str
    role: str
    description: str
    script_relpath: str
    args: tuple[str, ...]
    aliases: tuple[str, ...] = ()


WORKERS: tuple[WorkerDefinition, ...] = (
    WorkerDefinition(
        name="knowledge",
        role="knowledge",
        description="Knowledge ingestion and findings outbox worker",
        script_relpath="workers/api/main.py",
        args=("--knowledge-worker",),
    ),
    WorkerDefinition(
        name="research",
        role="research",
        description="Draft research coordinator and LangGraph worker",
        script_relpath="workers/api/main.py",
        args=("--research-worker",),
        aliases=("coordinator",),
    ),
    WorkerDefinition(
        name="campaigns",
        role="campaigns",
        description="Durable validation ranking worker",
        script_relpath="workers/campaigns/main.py",
        args=("--durable",),
        aliases=("ranking",),
    ),
    WorkerDefinition(
        name="reports",
        role="reports",
        description="Confirmed campaign and computation report publisher",
        script_relpath="workers/campaigns/publish_report.py",
        args=("--worker",),
    ),
    WorkerDefinition(
        name="repository-fixture",
        role="repository-fixture",
        description="Repository static review, fixture, and intake worker",
        script_relpath="workers/api/main.py",
        args=("--repository-fixture-worker",),
    ),
)

WORKER_BY_NAME: dict[str, WorkerDefinition] = {}
for _worker in WORKERS:
    WORKER_BY_NAME[_worker.name] = _worker
    for _alias in _worker.aliases:
        WORKER_BY_NAME[_alias] = _worker


def resolve_worker(name: str) -> WorkerDefinition:
    key = name.strip().lower()
    if key not in WORKER_BY_NAME:
        valid = ", ".join(w.name for w in WORKERS)
        raise ValueError(f"Unknown worker {name!r}. Expected one of: {valid} (or alias coordinator, ranking).")
    return WORKER_BY_NAME[key]


def load_dev_settings(root: Path | None = None) -> RuntimeSettings:
    resolved_root = root if root is not None else repo_root()
    env = merge_environment(env_file=resolved_root / ".env", use_dotenv=True)
    settings = load_settings(env, env_file=resolved_root / ".env", environment="development", project_root=resolved_root)
    if settings.compose_project != DEFAULT_COMPOSE_PROJECT:
        raise ValueError(f"Native development uses {DEFAULT_COMPOSE_PROJECT}. Set RECURSION_COMPOSE_PROJECT accordingly.")
    return settings


def compose_base_command(settings: RuntimeSettings, root: Path | None = None) -> list[str]:
    resolved_root = root if root is not None else repo_root()
    return [
        "docker",
        "compose",
        "-p",
        settings.compose_project,
        "-f",
        str(resolved_root / "compose.yaml"),
        "-f",
        str(resolved_root / "compose.dev.yaml"),
    ]


def compose_infra_environment(settings: RuntimeSettings) -> dict[str, str]:
    """Return environment variables required by compose.yaml + compose.dev.yaml."""
    import os

    env = dict(os.environ)
    env.update({
        "RECURSION_POSTGRES_PASSWORD": settings.database.admin_password,
        "RECURSION_MIGRATION_PASSWORD": settings.database.migration_password,
        "RECURSION_POSTGRES_PORT": str(settings.database.port),
        "RECURSION_OPENSEARCH_PASSWORD": settings.search.admin_password,
        "RECURSION_OPENSEARCH_PORT": str(settings.search.port),
        "RECURSION_S3_ACCESS_KEY": settings.storage.root_access_key,
        "RECURSION_S3_SECRET_KEY": settings.storage.root_secret_key,
        "RECURSION_MINIO_KMS_SECRET_KEY": settings.storage.kms_secret_key,
        "RECURSION_S3_PORT": str(settings.storage.port),
        "RECURSION_API_S3_ACCESS_KEY": settings.storage.api_access_key,
        "RECURSION_API_S3_SECRET_KEY": settings.storage.api_secret_key,
    })
    return env


def state_dir(settings: RuntimeSettings, root: Path | None = None) -> Path:
    resolved_root = root if root is not None else repo_root()
    return resolved_root / ".local" / "dev-supervisor" / settings.compose_project


__all__ = [
    "INFRA_SERVICES",
    "WORKERS",
    "WorkerDefinition",
    "build_api_process_environment",
    "build_web_process_environment",
    "build_worker_process_environment",
    "compose_base_command",
    "compose_infra_environment",
    "load_dev_settings",
    "repo_root",
    "resolve_worker",
    "state_dir",
]
