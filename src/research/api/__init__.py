"""FastAPI BFF package (M6 backend slice; no UI)."""

from typing import TYPE_CHECKING

from .auth import Hs256Verifier, Principal, TokenVerifier, sign_hs256_token
from .store import Store

__all__ = ["create_app", "Hs256Verifier", "Principal", "TokenVerifier",
           "sign_hs256_token", "Store"]


if TYPE_CHECKING:
    from .app import create_app


def __getattr__(name):
    # Storage contracts and worker code must import without initializing FastAPI.
    if name == "create_app":
        from .app import create_app

        return create_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
