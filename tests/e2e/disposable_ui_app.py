"""Read-only real Recursion API assembly for a separately commissioned scratch UI.

No server, database, workspace, login, or model is created here. Future callers
must acquire the scratch binding from the trusted disposable identity checks.
"""
from dataclasses import dataclass, field
import os
import re
from secrets import token_hex
from time import time
from uuid import UUID

import psycopg
from fastapi import FastAPI, Request
from starlette.responses import JSONResponse

from research.api.app import create_app
from research.api.auth import Hs256Verifier, sign_hs256_token
from research.api.durable_reports import PostgresReportCatalog
from research.api.settings import ApiMode
from research.kernel import Problem, Scope

from .disposable_object_boundary import DATABASE, HEAD
from .disposable_ui_identity import VerifiedScratchBinding, validate_requested_port


_PG_REDIRECTS = frozenset({"PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGUSER",
                           "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS"})
_AUDIENCE = "recursion-disposable-ui"
_SUBJECT = "synthetic-viewer"


@dataclass(frozen=True, slots=True)
class DisposableReadOnlyUi:
    app: FastAPI
    issuer: str
    subject: str
    bearer: str = field(repr=False)


def _validate_binding(binding):
    if (type(binding) is not VerifiedScratchBinding
            or not re.fullmatch(r"[0-9a-f]{32}", binding.nonce)
            or not re.fullmatch(r"[0-9a-f]{64}", binding.container_id)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", binding.image_id)
            or not re.fullmatch(r"[1-9][0-9]{0,19}", binding.system_identifier)
            or int(binding.system_identifier) >= 2**64
            or (binding.database, binding.schema, binding.runtime_owner) != (DATABASE, HEAD, "recursion_migrator")):
        raise PermissionError("Expected an exact verified disposable UI database.")
    validate_requested_port(binding.port, ())


class DisposableSessionError(PermissionError):
    """Only fixed stage and verifier condition names, never observed values."""


def _sql_reason(error):
    return {"42501": "insufficient_privilege", "28P01": "authentication_failed",
            "57014": "statement_timeout", "42P01": "missing_relation",
            "42703": "missing_column", "42883": "missing_function"}.get(error.sqlstate, "database_error")


def _require_metadata(actual, expected, *, stage, fields):
    if type(actual) is not tuple or len(actual) != len(expected):
        raise DisposableSessionError(f"{stage}:unexpected_shape")
    mismatch = [label for label, observed, wanted in zip(fields, actual, expected, strict=True)
                if observed != wanted]
    if mismatch:
        raise DisposableSessionError(f"{stage}:mismatch:" + ",".join(mismatch))


def _scratch_connector(binding, *, password):
    _validate_binding(binding)
    if (type(password) is not str or not re.fullmatch(r"[0-9a-f]{64}", password)
            or _PG_REDIRECTS.intersection(os.environ)):
        raise PermissionError("Expected a disposable UI session without PostgreSQL redirection.")
    user = f"recursion_ui_{binding.nonce}"

    def connect():
        if _PG_REDIRECTS.intersection(os.environ):
            raise PermissionError("Ambient PostgreSQL redirection is not allowed.")
        try:
            connection = psycopg.connect(
                host="127.0.0.1", port=binding.port, dbname=binding.database, user=user,
                password=password, autocommit=True, connect_timeout=3, sslmode="disable", gssencmode="disable",
                options="-c default_transaction_read_only=on -c statement_timeout=3000 -c lock_timeout=1000",
            )
        except psycopg.Error as error:
            raise DisposableSessionError("connect:" + _sql_reason(error)) from None
        stage = "role_query"
        try:
            actual = connection.execute("""
                SELECT current_database(), session_user, current_setting('transaction_read_only'),
                       (pg_catalog.pg_control_system()).system_identifier::text,
                       rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication OR rolinherit,
                       pg_catalog.pg_has_role(session_user, 'ar_control', 'MEMBER'),
                       pg_catalog.pg_has_role(session_user, 'ar_identity', 'MEMBER'),
                       array(SELECT parent.rolname::text FROM pg_catalog.pg_auth_members membership
                             JOIN pg_catalog.pg_roles parent ON parent.oid=membership.roleid
                             WHERE membership.member=login_role.oid ORDER BY parent.rolname::text),
                       (SELECT coalesce(bool_and(NOT admin_option AND NOT inherit_option AND set_option), false)
                          FROM pg_catalog.pg_auth_members WHERE member=login_role.oid)
                FROM pg_catalog.pg_roles login_role WHERE login_role.rolname=session_user
            """).fetchone()
            _require_metadata(
                actual, (binding.database, user, "on", binding.system_identifier,
                         False, True, True, ["ar_control", "ar_identity"], True),
                stage="role_metadata", fields=("database", "principal", "read_only", "cluster_identity",
                                               "role_privileges", "control_membership", "identity_membership",
                                               "role_set", "membership_options"),
            )
            # Reattest head and the actual runtime revisions table owner before
            # the caller can read anything, not merely the cached bind facts.
            stage = "schema_query"
            schema = connection.execute("""
                SELECT ARRAY(SELECT version_num::text FROM migration_meta.alembic_version ORDER BY version_num),
                       owner.rolname::text, owner.rolsuper, owner.rolbypassrls
                FROM pg_catalog.pg_class runtime_catalog
                JOIN pg_catalog.pg_roles owner ON owner.oid=runtime_catalog.relowner
                JOIN pg_catalog.pg_namespace runtime_schema ON runtime_schema.oid=runtime_catalog.relnamespace
                WHERE runtime_schema.nspname='ar' AND runtime_catalog.relname='runtime_revisions'
                  AND runtime_catalog.relkind='r'
            """).fetchone()
            _require_metadata(
                schema, ([binding.schema], binding.runtime_owner, False, False), stage="schema_metadata",
                fields=("migration_head", "runtime_owner", "owner_superuser", "owner_bypass_rls"),
            )
        except psycopg.Error as error:
            connection.close()
            raise DisposableSessionError(f"{stage}:" + _sql_reason(error)) from None
        except BaseException:
            connection.close()
            raise
        return connection

    return connect


class _ReadOnlyFixtureCatalog(PostgresReportCatalog):
    def __init__(self, connect, *, scope, issuer):
        super().__init__(connect)
        self._fixture_scope = scope
        self._fixture_issuer = issuer

    def register_account(self, who):
        # The real /users/me endpoint calls this hook. Verify the synthetic
        # account already exists; never run the ordinary INSERT.
        if (who.issuer, who.subject) != (self._fixture_issuer, _SUBJECT):
            raise Problem(403, "DISPOSABLE_UI_ACTOR_UNAVAILABLE", "Forbidden", "Fixture actor unavailable.")
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_identity")
            if self._actor(cursor, who) is None:
                raise Problem(403, "DISPOSABLE_UI_ACTOR_UNAVAILABLE", "Forbidden", "Fixture actor unavailable.")

    def workspaces(self, who, **kwargs):
        rows = super().workspaces(who, **kwargs)
        if any(workspace.id != self._fixture_scope.workspace_id or role != "viewer" for workspace, role in rows):
            raise Problem(403, "DISPOSABLE_UI_SCOPE_MISMATCH", "Forbidden", "Unexpected fixture workspace.")
        return rows

    def projects(self, workspace_id, who, **kwargs):
        if workspace_id != self._fixture_scope.workspace_id:
            raise Problem(403, "DISPOSABLE_UI_SCOPE_MISMATCH", "Forbidden", "Unexpected fixture workspace.")
        rows = super().projects(workspace_id, who, **kwargs)
        if rows is not None and any(project.id != self._fixture_scope.project_id for project in rows):
            raise Problem(403, "DISPOSABLE_UI_SCOPE_MISMATCH", "Forbidden", "Unexpected fixture project.")
        return rows


def assemble_disposable_read_only_ui(binding, *, scope: Scope, plan_id: UUID, password: str) -> DisposableReadOnlyUi:
    """Use the real API with its normal membership checks and synthetic JWT."""
    if (type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int
            or type(plan_id) is not UUID or not plan_id.int):
        raise PermissionError("Expected one exact synthetic workspace, project and plan.")
    connect = _scratch_connector(binding, password=password)
    issuer = f"recursion-disposable-ui:{binding.nonce}"
    secret = token_hex(32)
    verifier = Hs256Verifier(secret, issuer, _AUDIENCE)
    catalog = _ReadOnlyFixtureCatalog(connect, scope=scope, issuer=issuer)
    app = create_app(verifier, report_catalog=catalog, runtime_mode=ApiMode.DURABLE)
    workspace_path = f"/api/v1/workspaces/{scope.workspace_id}"
    project_path = f"{workspace_path}/projects/{scope.project_id}"
    plan_path = f"{project_path}/research/intakes/{plan_id}"
    allowed = frozenset({"/health/live", "/health/ready", "/api/v1/users/me", "/api/v1/workspaces",
                         workspace_path, workspace_path + "/projects", project_path, plan_path,
                         project_path + "/research/capabilities", project_path + "/worker-capabilities",
                         plan_path + "/run", plan_path + "/activity", plan_path + "/python-review",
                         plan_path + "/objective-report"})

    @app.middleware("http")
    async def enforce_disposable_reads(request: Request, call_next):
        if (request.client is None or request.client.host != "127.0.0.1"
                or request.method != "GET" or request.url.path not in allowed):
            return JSONResponse({"code": "DISPOSABLE_UI_READ_ONLY"}, status_code=403)
        return await call_next(request)

    bearer = sign_hs256_token(secret, {"iss": issuer, "aud": _AUDIENCE, "sub": _SUBJECT, "exp": time() + 600})
    return DisposableReadOnlyUi(app, issuer, _SUBJECT, bearer)
