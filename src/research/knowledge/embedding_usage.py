"""Budget and replay embedding work across API and worker processes."""

from contextlib import contextmanager
from dataclasses import dataclass
from struct import pack, unpack
from uuid import uuid4
from zlib import compress, decompress

from ..kernel import fingerprint
from .embeddings import EmbeddingError


class EmbeddingAdmissionError(EmbeddingError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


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


class PostgresEmbeddingMeter:
    def __init__(self, connect, embedder, limits: EmbeddingLimits):
        self._connect = connect
        self._embedder = embedder
        self._limits = limits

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
        ids = scope.workspace_id, scope.project_id
        key = fingerprint([build, texts]) if build else fingerprint(str(uuid4()))
        dimension = self._embedder.dimension
        vector_format = f"!{len(texts) * dimension}f"
        tokens_reserved = sum(len(text.encode("utf-8")) for text in texts)
        with self._operation(scope, key) as connection:
            with connection.transaction(), self._cursor(connection, scope) as cursor:
                cursor.execute("""
                    SELECT settled_tokens, vectors FROM ar.embedding_operations
                    WHERE (workspace_id, project_id, operation_key) = (%s, %s, %s)
                """, (*ids, key))
                if row := cursor.fetchone():
                    if row[0] is None or row[1] is None:
                        raise EmbeddingAdmissionError("embedding_outcome_uncertain",
                                                      "A previous embedding request needs reconciliation.")
                    values = unpack(vector_format, decompress(row[1]))
                    return [values[offset:offset + dimension] for offset in range(0, len(values), dimension)]
                limits = self._limits
                cursor.execute("SELECT ar.reserve_embedding(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", (
                    *ids, key, build, self._embedder.route_fingerprint, tokens_reserved, limits.charge(tokens_reserved),
                    limits.input_micros_per_million, limits.requests_per_day, limits.tokens_per_day,
                    limits.budget_micros_per_day,
                ))
                if cursor.fetchone() != (True,):
                    raise EmbeddingAdmissionError("embedding_quota_exhausted",
                                                  "The configured embedding route reached a daily limit.")
            try:
                vectors, provider_tokens = self._embedder.embed_with_usage(texts)
            except EmbeddingError:
                raise EmbeddingAdmissionError("embedding_outcome_uncertain",
                                              "The embedding request needs reconciliation.") from None
            actual = provider_tokens if provider_tokens is not None else tokens_reserved
            source = "provider" if provider_tokens is not None else "reservation"
            cached = compress(pack(vector_format, *(value for vector in vectors for value in vector))) if build else None
            with connection.transaction(), self._cursor(connection, scope) as cursor:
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
                cursor.execute("SELECT ar.settle_embedding(%s, %s, %s, %s, %s, 'operator', NULL, %s)", (
                    scope.workspace_id, scope.project_id, key, tokens, cost_micros,
                    fingerprint([key, str(uuid4())]),
                ))
                return cursor.fetchone() == (True,)
