"""Budget and replay embedding work across API and worker processes."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite
from struct import pack, unpack
from uuid import uuid4
from zlib import compress, decompressobj, error as CompressionError

from ..intelligence.gateway_errors import GatewayError, QuotaExhausted
from ..intelligence.postgres_quota import REQUEST_DIMENSIONS, lock_request_token_windows, settled_units
from ..intelligence.provider_approval import require_verified_zero_rate
from ..kernel import Scope, fingerprint
from .embeddings import EmbeddingError, EmbeddingRateLimit, LiteLLMEmbedder, UnexpectedEmbeddingCharge


class EmbeddingAdmissionError(EmbeddingError):
    def __init__(self, code: str, message: str, *, retry_at=None):
        super().__init__(message)
        self.code = code
        self.retry_at = retry_at


def _cached_vectors(blob, count, dimension):
    expected = count * dimension * 4
    decoder = decompressobj()
    try:
        data = decoder.decompress(blob, expected + 1)
    except CompressionError as error:
        raise EmbeddingAdmissionError("embedding_cache_invalid", "Saved embedding data is invalid.") from error
    if len(data) != expected or not decoder.eof or decoder.unused_data:
        raise EmbeddingAdmissionError("embedding_cache_invalid", "Saved embedding data has the wrong shape.")
    values = unpack(f"!{count * dimension}f", data)
    if not all(isfinite(value) for value in values):
        raise EmbeddingAdmissionError("embedding_cache_invalid", "Saved embedding data contains a non-finite value.")
    return [values[offset:offset + dimension] for offset in range(0, len(values), dimension)]


@dataclass(frozen=True)
class EmbeddingLimits:
    requests_per_day: int
    tokens_per_day: int
    budget_micros_per_day: int
    input_micros_per_million: int

    def __post_init__(self):
        if not (
            0 < self.requests_per_day <= 10**12
            and 0 < self.tokens_per_day <= 10**12
            and 0 <= self.budget_micros_per_day <= 10**12
            and 0 <= self.input_micros_per_million <= 10**9
        ):
            raise ValueError("Configure finite daily request, token and spend limits and an approved embedding rate.")

    def charge(self, tokens: int) -> int:
        return (tokens * self.input_micros_per_million + 999_999) // 1_000_000

    @classmethod
    def from_environment(cls, environ):
        return cls(*(int(environ[f"RECURSION_EMBEDDING_{name}"]) for name in (
            "DAILY_REQUEST_LIMIT", "DAILY_TOKEN_LIMIT", "DAILY_BUDGET_MICROS", "INPUT_MICROS_PER_MILLION",
        )))


@dataclass(frozen=True)
class ApprovedEmbeddingRoute:
    scope: Scope
    account: str
    route_id: str
    pricing_version: str
    expires_at: datetime
    data_policy_ref: str
    eligibility_ref: str
    response_model: str

    @classmethod
    def from_environment(cls, env):
        def setting(name):
            value = env[f"RECURSION_EMBEDDING_{name}"].strip()
            if not value:
                raise ValueError("Embedding approval settings must be nonempty.")
            return value

        expires = datetime.fromisoformat(setting("APPROVAL_EXPIRES_AT"))
        if expires.utcoffset() is None:
            raise ValueError("Embedding approval expiry must use an explicit timezone.")
        return cls(Scope.parse(setting("APPROVED_WORKSPACE_ID"), setting("APPROVED_PROJECT_ID")),
                   setting("ACCOUNT_ALIAS"), setting("ROUTE_ID"), setting("PRICING_VERSION"), expires,
                   setting("DATA_POLICY_REF"), setting("ELIGIBILITY_REF"), setting("RESPONSE_MODEL"))


class PostgresEmbeddingMeter:
    def __init__(self, connect, embedder, limits: EmbeddingLimits, *, approval: ApprovedEmbeddingRoute | None = None):
        self._connect = connect
        self._embedder = embedder
        self._limits = limits
        self._approval = approval
        if approval is not None and (limits.input_micros_per_million != 0 or limits.budget_micros_per_day != 0):
            raise ValueError("Hosted embeddings require zero price and a zero monetary budget.")
        if approval is not None and embedder.response_model != approval.response_model:
            raise ValueError("The embedding adapter must verify the approved response model.")

    @contextmanager
    def _operation(self, scope, key):
        lock = f"embedding:{scope.workspace_id}:{scope.project_id}:{key}"
        with self._connect() as connection:
            connection.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (lock,))
            # The connection closes at exit and releases the session lock even on failure.
            yield connection

    @staticmethod
    def _cursor(connection, scope):
        cursor = connection.cursor()
        cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(scope.workspace_id),))
        return cursor

    def embed(self, scope, texts: list[str], *, build: str | None = None, record=None):
        if not texts:
            return []
        approval = self._approval
        if (approval is not None and approval.scope != scope) or (
            approval is None and isinstance(self._embedder, LiteLLMEmbedder)
        ):
            raise EmbeddingAdmissionError("embedding_route_unapproved", "No hosted embedding approval covers this project.")
        ids = scope.workspace_id, scope.project_id
        key = fingerprint([build, texts]) if build else fingerprint(str(uuid4()))
        dimension = self._embedder.dimension
        vector_format = f"!{len(texts) * dimension}f"
        tokens_reserved = sum(len(text.encode("utf-8")) for text in texts)
        with self._operation(scope, key) as connection:
            logical_key = key
            attempt = 1
            with connection.transaction(), self._cursor(connection, scope) as cursor:
                cursor.execute("""
                    SELECT settled_tokens, vectors, route, attempt_no, declined_retry_at,
                        declined_retry_at > clock_timestamp()
                    FROM ar.embedding_operations WHERE (workspace_id, project_id) = (%s, %s)
                        AND (operation_key = %s OR retry_parent = %s)
                    ORDER BY attempt_no DESC LIMIT 1
                """, (*ids, key, logical_key))
                if row := cursor.fetchone():
                    if len(row) > 2 and row[2] != self._embedder.route_fingerprint:
                        raise EmbeddingAdmissionError("embedding_route_unapproved", "Saved embeddings use another profile.")
                    retry_at = row[4] if len(row) > 4 else None
                    if retry_at is not None:
                        if row[3] >= 3:
                            raise EmbeddingAdmissionError("embedding_retry_exhausted",
                                                          "The hosted embedding provider declined three attempts.")
                        if row[5]:
                            raise EmbeddingAdmissionError("embedding_quota_exhausted",
                                                          "The hosted embedding route is cooling down.", retry_at=retry_at)
                        attempt = row[3] + 1
                        key = fingerprint([logical_key, attempt])
                    elif row[0] is None or row[1] is None:
                        raise EmbeddingAdmissionError("embedding_outcome_uncertain",
                                                      "A previous embedding request needs reconciliation.")
                    else:
                        return _cached_vectors(row[1], len(texts), dimension)
                limits = self._limits
                if approval is not None:
                    rate, windows = self._admit(cursor, tokens_reserved)
                cursor.execute("SELECT ar.reserve_embedding(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", (
                    *ids, key, build, self._embedder.route_fingerprint, tokens_reserved, limits.charge(tokens_reserved),
                    limits.input_micros_per_million, limits.requests_per_day, limits.tokens_per_day,
                    limits.budget_micros_per_day,
                ))
                if cursor.fetchone() != (True,):
                    raise EmbeddingAdmissionError("embedding_quota_exhausted",
                                                  "The configured embedding route reached a daily limit.")
                if attempt > 1:
                    cursor.execute("""
                        UPDATE ar.embedding_operations SET retry_parent = %s, attempt_no = %s
                        WHERE (workspace_id, project_id, operation_key) = (%s, %s, %s)
                    """, (logical_key, attempt, *ids, key))
                if approval is not None:
                    self._reserve_account(cursor, (*ids, key), rate, windows, tokens_reserved)
            try:
                vectors, provider_tokens = self._embedder.embed_with_usage(texts)
            except EmbeddingRateLimit as error:
                now = datetime.now(timezone.utc)
                # Long provider waits remain explicit and consume no additional attempt while cooling down.
                delay = error.retry_after_seconds or (15 * 2 ** (attempt - 1) + int(logical_key[:4], 16) % 5)
                try:
                    due = error.cooldown_until or now + timedelta(seconds=delay)
                except OverflowError:
                    due = datetime.max.replace(tzinfo=timezone.utc)
                due = max(due, now + timedelta(seconds=1))
                with connection.transaction(), self._cursor(connection, scope) as cursor:
                    if approval is not None:
                        self._settle_account(cursor, (*ids, key), 0, require=True)
                        cursor.execute("""
                            UPDATE ar.provider_quota_windows SET cooldown_until = %s, version = version + 1,
                                updated_at = clock_timestamp()
                            WHERE scope_key = %s AND dimension = ANY(%s) AND window_end > clock_timestamp()
                              AND window_start < %s AND (cooldown_until IS NULL OR cooldown_until < %s)
                        """, (due, approval.account, list(REQUEST_DIMENSIONS), due, due))
                    cursor.execute("SELECT ar.settle_embedding(%s, %s, %s, 0, 0, 'provider', NULL, NULL)", (*ids, key))
                    if cursor.fetchone() != (True,):
                        raise EmbeddingAdmissionError("embedding_outcome_uncertain",
                                                      "The declined embedding receipt could not be confirmed.") from None
                    cursor.execute("""
                        UPDATE ar.embedding_operations SET declined_retry_at = %s
                        WHERE (workspace_id, project_id, operation_key) = (%s, %s, %s)
                    """, (due, *ids, key))
                if attempt >= 3:
                    raise EmbeddingAdmissionError("embedding_retry_exhausted",
                                                  "The hosted embedding provider declined three attempts.") from None
                raise EmbeddingAdmissionError("embedding_quota_exhausted",
                                              "The hosted embedding route is cooling down.", retry_at=due) from None
            except UnexpectedEmbeddingCharge:
                if approval is not None:
                    with connection.transaction(), self._cursor(connection, scope) as cursor:
                        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                                       (f"research-quota:{approval.account}",))
                        self._suspend(cursor, approval.account, approval.route_id)
                raise EmbeddingAdmissionError("embedding_outcome_uncertain",
                                              "A charged embedding request needs reconciliation.") from None
            except EmbeddingError:
                raise EmbeddingAdmissionError("embedding_outcome_uncertain",
                                              "The embedding request needs reconciliation.") from None
            actual = provider_tokens if provider_tokens is not None else tokens_reserved
            source = "provider" if provider_tokens is not None else "reservation"
            cached = compress(pack(vector_format, *(value for vector in vectors for value in vector))) if build else None
            with connection.transaction(), self._cursor(connection, scope) as cursor:
                if approval is not None:
                    self._settle_account(cursor, (*ids, key), actual, require=True)
                cursor.execute("SELECT ar.settle_embedding(%s, %s, %s, %s, %s, %s, %s, NULL)",
                               (*ids, key, actual, limits.charge(actual), source, cached))
                if cursor.fetchone() != (True,):
                    raise EmbeddingAdmissionError("embedding_outcome_uncertain",
                                                  "The embedding settlement could not be confirmed.")
            if record is not None:
                record(limits.charge(actual))
            return vectors

    def reconcile(self, scope, key, tokens, cost_micros):
        if not 0 <= tokens <= 10**12 or not 0 <= cost_micros <= 10**12:
            raise ValueError("Use confirmed nonnegative tokens and cost within the supported range.")
        with self._operation(scope, key) as connection:
            with connection.transaction(), self._cursor(connection, scope) as cursor:
                receipt = self._settle_account(cursor, (scope.workspace_id, scope.project_id, key), tokens)
                if receipt is not None and cost_micros:
                    self._suspend(cursor, *receipt)
                cursor.execute("SELECT ar.settle_embedding(%s, %s, %s, %s, %s, 'operator', NULL, %s)", (
                    scope.workspace_id, scope.project_id, key, tokens, cost_micros,
                    fingerprint([key, str(uuid4())]),
                ))
                settled = cursor.fetchone() == (True,)
                if receipt is not None and not settled:
                    raise EmbeddingAdmissionError("embedding_outcome_uncertain",
                                                  "The project settlement could not be confirmed.")
                return settled

    def _admit(self, cursor, estimated_tokens):
        approval = self._approval
        try:
            rate = require_verified_zero_rate(
                cursor, account=approval.account, route=approval.route_id, model=self._embedder.model_version,
                feature="embedding", pricing_version=approval.pricing_version, expires_at=approval.expires_at,
                data_policy_ref=approval.data_policy_ref, eligibility_ref=approval.eligibility_ref,
                approved_contract={"embedding_profile": self._embedder.route_fingerprint,
                                   "embedding_workspace": str(approval.scope.workspace_id),
                                   "embedding_project": str(approval.scope.project_id)},
            )
            return rate, lock_request_token_windows(cursor, approval.account, estimated_tokens)
        except QuotaExhausted as error:
            raise EmbeddingAdmissionError("embedding_quota_exhausted", "The provider account quota is exhausted.",
                                          retry_at=error.next_eligible_at) from None
        except GatewayError:
            raise EmbeddingAdmissionError("embedding_route_unapproved",
                                          "The embedding route or its quota has no active approval.") from None

    def _reserve_account(self, cursor, identity, rate, windows, tokens):
        approval = self._approval
        cursor.execute("""
            INSERT INTO ar.embedding_account_receipts (workspace_id, project_id, operation_key, account_alias,
                route_id, rate_card_id, request_window, token_window, reserved_tokens)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (*identity, approval.account, approval.route_id, rate, windows[0][1], windows[1][1], tokens))
        for dimension, window, units in windows:
            if dimension not in ("requests", "tokens"):
                cursor.execute("""
                    INSERT INTO ar.embedding_quota_windows
                        (workspace_id, project_id, operation_key, dimension, quota_window_id, reserved_units)
                    VALUES (%s, %s, %s, %s, %s, %s)
                """, (*identity, dimension, window, units))
            cursor.execute("""
                UPDATE ar.provider_quota_windows SET reserved_units = reserved_units + %s,
                    version = version + 1, updated_at = clock_timestamp() WHERE id = %s
            """, (units, window))

    @staticmethod
    def _settle_account(cursor, identity, tokens, *, require=False):
        cursor.execute("""
            SELECT account_alias, route_id, request_window, token_window, reserved_tokens, used_tokens
            FROM ar.embedding_account_receipts WHERE (workspace_id, project_id, operation_key) = (%s, %s, %s)
            FOR UPDATE
        """, identity)
        row = cursor.fetchone()
        if row is None and not require:
            return None
        if row is None or row[5] is not None:
            raise EmbeddingAdmissionError("embedding_outcome_uncertain", "The provider quota receipt is unavailable.")
        account, route, request_window, token_window, reserved, _ = row
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"research-quota:{account}",))
        cursor.execute("""
            SELECT dimension, quota_window_id, reserved_units FROM ar.embedding_quota_windows
            WHERE (workspace_id, project_id, operation_key) = (%s, %s, %s)
            ORDER BY dimension
        """, identity)
        windows = [("requests", request_window, 1), ("tokens", token_window, reserved), *cursor.fetchall()]
        for dimension, window, previous in windows:
            actual = settled_units(dimension, tokens)
            cursor.execute("""
                UPDATE ar.provider_quota_windows SET reserved_units = reserved_units - %s,
                    used_units = used_units + %s, version = version + 1, updated_at = clock_timestamp()
                WHERE id = %s AND reserved_units >= %s
            """, (previous, actual, window, previous))
            if cursor.rowcount != 1:
                raise EmbeddingAdmissionError("embedding_outcome_uncertain", "The provider quota counters changed.")
        cursor.execute("""
            UPDATE ar.embedding_account_receipts SET used_tokens = %s
            WHERE (workspace_id, project_id, operation_key) = (%s, %s, %s)
        """, (tokens, *identity))
        return account, route

    @staticmethod
    def _suspend(cursor, account, route):
        cursor.execute("""
            INSERT INTO ar.provider_route_suspensions (provider_account_alias, route_id)
            VALUES (%s, %s) ON CONFLICT DO NOTHING
        """, (account, route))
