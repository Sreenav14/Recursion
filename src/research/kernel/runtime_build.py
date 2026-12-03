"""Fingerprint deployed research source and dependencies without relying on Git."""

from functools import cache
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from platform import python_version

from .fingerprint import fingerprint


@cache
def runtime_build_sha256():
    root = Path(__file__).resolve().parents[1]
    files = [(path.relative_to(root).as_posix(), sha256(path.read_bytes()).hexdigest())
             for path in sorted(root.rglob("*.py"))]
    dependencies = {}
    for name in ("boto3", "botocore", "langgraph", "litellm", "psycopg", "pydantic"):
        try:
            dependencies[name] = version(name)
        except PackageNotFoundError:
            continue
    return fingerprint({"source": files, "dependencies": dependencies, "python": python_version()})
