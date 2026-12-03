"""Startup policy for the local API process."""

from collections.abc import Mapping
from enum import StrEnum


class ApiMode(StrEnum):
    DURABLE = "durable"
    DEMO = "demo"


def validate_api_environment(environment: Mapping[str, str]) -> ApiMode:
    try:
        mode = ApiMode(environment.get("RECURSION_API_MODE", ApiMode.DURABLE))
    except ValueError as error:
        raise ValueError("RECURSION_API_MODE must be durable or demo.") from error
    if len(environment.get("RECURSION_API_JWT_SECRET", "").strip().encode()) < 32:
        raise ValueError("RECURSION_API_JWT_SECRET must contain at least 32 bytes.")
    if mode is ApiMode.DURABLE:
        required = (
            "RECURSION_API_REPORT_CATALOG_DSN", "RECURSION_API_S3_ENDPOINT",
            "RECURSION_API_S3_ACCESS_KEY", "RECURSION_API_S3_SECRET_KEY",
        )
        if missing := [key for key in required if not environment.get(key, "").strip()]:
            raise ValueError(f"Durable API requires {', '.join(missing)}.")
    return mode
