"""Bearer-token verification behind a small interface.

The production gate is a real OIDC provider (Keycloak per the V1 plan):
the BFF would verify RS256 tokens against the provider JWKS. This module
defines the verifier interface the API depends on and ships one concrete
verifier, HS256 over stdlib HMAC, so the API and its tests run locally
with no provider and no extra dependencies. Tokens are OIDC-style JWTs:
``iss``, ``sub``, ``aud``, ``exp`` plus an optional legacy ``workspaces``
claim. Workspace access is determined from the membership store.
"""

import base64
import hashlib
import hmac
import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID


class TokenError(ValueError):
    """The bearer token is missing, malformed, or fails verification."""


@dataclass(frozen=True)
class Principal:
    subject: str
    display_name: str | None = None
    workspace_ids: frozenset[UUID] = field(default_factory=frozenset)
    issuer: str | None = None


class TokenVerifier(Protocol):
    def verify(self, token: str) -> Principal: ...


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def sign_hs256_token(secret: str, claims: dict) -> str:
    """Mint an HS256 JWT. Test/local-development signer for Hs256Verifier."""
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = _b64url_encode(json.dumps(claims).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    signature = hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(signature)}"


class Hs256Verifier:
    """Verify HS256 JWTs against a shared secret, issuer, and audience."""

    def __init__(self, secret: str, issuer: str, audience: str) -> None:
        if not secret:
            raise ValueError("verifier secret must not be empty")
        self._secret = secret.encode()
        self._issuer = issuer
        self._audience = audience

    def verify(self, token: str) -> Principal:
        parts = token.split(".")
        if len(token) > 8192 or len(parts) != 3 or any(
            re.fullmatch(r"[A-Za-z0-9_-]+", part) is None for part in parts
        ):
            raise TokenError("token is not a JWT")
        header_b64, payload_b64, signature_b64 = parts
        try:
            header = json.loads(_b64url_decode(header_b64))
            payload = json.loads(_b64url_decode(payload_b64))
            signature = _b64url_decode(signature_b64)
        except (ValueError, UnicodeDecodeError) as error:
            raise TokenError("token segments are not valid base64/JSON") from error
        if not isinstance(header, dict) or not isinstance(payload, dict):
            raise TokenError("token header and payload must be JSON objects")
        if header.get("alg") != "HS256":
            raise TokenError("unsupported token alg")
        expected = hmac.new(
            self._secret, f"{header_b64}.{payload_b64}".encode("ascii"), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(expected, signature):
            raise TokenError("token signature mismatch")
        if payload.get("iss") != self._issuer:
            raise TokenError("token issuer mismatch")
        audience = payload.get("aud")
        audiences = audience if isinstance(audience, list) else [audience]
        if self._audience not in audiences:
            raise TokenError("token audience mismatch")
        expires = payload.get("exp")
        if (type(expires) not in (int, float)
                or isinstance(expires, float) and not math.isfinite(expires)
                or expires <= time.time()):
            raise TokenError("token expired or missing exp")
        subject = payload.get("sub")
        if not isinstance(subject, str) or not subject:
            raise TokenError("token missing sub")
        raw_workspaces = payload.get("workspaces", [])
        if not isinstance(raw_workspaces, list):
            raise TokenError("workspaces claim must be a list")
        try:
            workspace_ids = frozenset(UUID(str(item)) for item in raw_workspaces)
        except ValueError as error:
            raise TokenError("workspaces claim contains a non-UUID value") from error
        name = payload.get("name")
        return Principal(
            subject=subject,
            display_name=name if isinstance(name, str) else None,
            workspace_ids=workspace_ids,
            issuer=self._issuer,
        )
