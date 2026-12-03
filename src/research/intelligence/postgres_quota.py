"""Share provider admission windows across durable gateway processes."""

from datetime import timedelta

from .gateway import QuotaReservation, QuotaWindow
from .gateway_errors import GatewayError, QuotaExhausted, UnknownQuotaLimit

REQUEST_DIMENSIONS = ("requests", "requests_minute", "requests_day")
TOKEN_DIMENSIONS = ("tokens", "tokens_minute", "tokens_day")
SUPPLEMENTAL_DIMENSIONS = ("requests_minute", "requests_day", "tokens_minute", "tokens_day", "concurrency")


def settled_units(dimension, tokens):
    if dimension in REQUEST_DIMENSIONS:
        return 1
    if dimension in TOKEN_DIMENSIONS:
        return tokens
    if dimension == "concurrency":
        return 0
    raise ValueError("The quota receipt uses an unsupported dimension.")


class PostgresQuotaWindows:
    def __init__(self, connect):
        self._connect = connect

    def open_window(self, scope_key, dimension, start, end, limit):
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                           (f"research-quota:{scope_key}",))
            cursor.execute("""
                SELECT window_start, window_end, limit_units FROM ar.provider_quota_windows
                WHERE scope_key = %s AND dimension = %s AND window_start < %s AND window_end > %s
            """, (scope_key, dimension, end, start))
            existing = cursor.fetchall()
            if existing:
                if existing != [(start, end, limit)]:
                    raise ValueError("A provider quota window conflicts with the registered window.")
            else:
                cursor.execute("""
                    INSERT INTO ar.provider_quota_windows (scope_key, dimension, window_start, window_end, limit_units)
                    VALUES (%s, %s, %s, %s, %s)
                """, (scope_key, dimension, start, end, limit))

    def windows(self, scope_key, dimension):
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("""
                SELECT window_start, window_end, limit_units, reserved_units, used_units, cooldown_until, version
                FROM ar.provider_quota_windows WHERE scope_key = %s AND dimension = %s ORDER BY window_start
            """, (scope_key, dimension))
            return [QuotaWindow(scope_key, dimension, *row) for row in cursor.fetchall()]

    def reserve(self, scope_key, dimension, units, now):
        if units <= 0:
            raise ValueError("quota reservation units must be positive")
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("""
                SELECT window_start, window_end, limit_units, reserved_units, used_units, cooldown_until
                FROM ar.provider_quota_windows WHERE scope_key = %s AND dimension = %s
                    AND window_start <= %s AND window_end > %s
                ORDER BY window_start LIMIT 1 FOR UPDATE
            """, (scope_key, dimension, now, now))
            row = cursor.fetchone()
            if row is None:
                future = [window.window_start for window in self.windows(scope_key, dimension)
                          if window.window_start > now]
                if future:
                    raise QuotaExhausted("Wait for the next configured provider quota window.",
                                         scope_key=scope_key, dimension=dimension, next_eligible_at=min(future))
                raise UnknownQuotaLimit("No active provider quota window.")
            start, end, limit, reserved, used, cooldown = row
            if limit is None:
                raise UnknownQuotaLimit("The provider quota limit is unknown.")
            blocked_until = [end] if used + reserved + units > limit else []
            if cooldown is not None and now < cooldown:
                blocked_until.append(cooldown)
            if blocked_until:
                raise QuotaExhausted("The provider quota is exhausted.", scope_key=scope_key, dimension=dimension,
                                     next_eligible_at=max(blocked_until))
            cursor.execute("""
                UPDATE ar.provider_quota_windows SET reserved_units = reserved_units + %s,
                    version = version + 1, updated_at = clock_timestamp()
                WHERE (scope_key, dimension, window_start) = (%s, %s, %s)
            """, (units, scope_key, dimension, start))
            return QuotaReservation(scope_key, dimension, start, units)

    def settle(self, reservation, actual_units):
        if actual_units < 0:
            raise ValueError("actual quota units must be non-negative")
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("""
                UPDATE ar.provider_quota_windows SET reserved_units = reserved_units - %s,
                    used_units = used_units + %s, version = version + 1, updated_at = clock_timestamp()
                WHERE (scope_key, dimension, window_start) = (%s, %s, %s) AND reserved_units >= %s
            """, (reservation.units, actual_units, reservation.scope_key, reservation.dimension,
                  reservation.window_start, reservation.units))
            if cursor.rowcount != 1:
                raise GatewayError("The stored provider reservation is no longer available.")

    def release(self, reservation):
        self.settle(reservation, 0)

    def cooldown(self, scope_key, dimension, until, now):
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"research-quota:{scope_key}",))
            cursor.execute("""
                UPDATE ar.provider_quota_windows SET cooldown_until = %s,
                    version = version + 1, updated_at = clock_timestamp()
                WHERE scope_key = %s AND dimension = ANY(%s) AND window_end > %s AND window_start < %s
                    AND (cooldown_until IS NULL OR cooldown_until < %s)
            """, (until, scope_key, list(REQUEST_DIMENSIONS if dimension == "requests" else (dimension,)),
                  now, until, until))

    def requires_durable_admission(self, account):
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT EXISTS (SELECT FROM ar.provider_quota_windows WHERE scope_key = %s "
                           "AND dimension = ANY(%s))", (account, list(SUPPLEMENTAL_DIMENSIONS)))
            return cursor.fetchone() == (True,)


def lock_request_token_windows(cursor, account, estimated_tokens):
    cursor.execute("""
        SELECT DISTINCT dimension FROM ar.provider_quota_windows
        WHERE scope_key = %s AND dimension = ANY(%s) ORDER BY dimension
    """, (account, list(SUPPLEMENTAL_DIMENSIONS)))
    configured = [row[0] for row in cursor.fetchall()]
    windows = []
    for dimension in ("requests", "tokens", *configured):
        units = 1 if dimension == "concurrency" else settled_units(dimension, estimated_tokens)
        cursor.execute("""
            SELECT id, limit_units, reserved_units, used_units, window_end, cooldown_until, clock_timestamp()
            FROM ar.provider_quota_windows WHERE scope_key = %s AND dimension = %s
                AND window_start <= clock_timestamp() AND window_end > clock_timestamp()
            ORDER BY window_start, id LIMIT 2 FOR UPDATE
        """, (account, dimension))
        current = cursor.fetchall()
        if not current:
            cursor.execute("""
                SELECT min(window_start) FROM ar.provider_quota_windows WHERE scope_key = %s AND dimension = %s
                    AND window_start > clock_timestamp() AND limit_units IS NOT NULL
            """, (account, dimension))
            next_window = cursor.fetchone()[0]
            if next_window is not None:
                raise QuotaExhausted("Wait for the next configured quota window.",
                                     scope_key=account, dimension=dimension, next_eligible_at=next_window)
        if len(current) != 1 or current[0][1] is None:
            raise UnknownQuotaLimit("A unique configured provider quota window is required.")
        ident, limit, reserved, used, end, cooldown, now = current[0]
        if dimension == "concurrency":
            cursor.execute("""
                SELECT EXISTS (SELECT FROM ar.provider_quota_windows
                    WHERE scope_key = %s AND dimension = 'concurrency' AND id <> %s
                        AND reserved_units > 0 AND window_end <= %s)
            """, (account, ident, now))
            if cursor.fetchone() == (True,):
                raise QuotaExhausted("An earlier concurrency window requires reconciliation.",
                                     scope_key=account, dimension=dimension, next_eligible_at=None)
        blocked = [end] if used + reserved + units > limit else []
        if blocked and dimension == "concurrency":
            # A full concurrency window may free a slot before its end.
            blocked = [min(end, now + timedelta(seconds=15))]
        if cooldown is not None and cooldown > now:
            blocked.append(cooldown)
        if blocked:
            raise QuotaExhausted("The provider quota is exhausted.", scope_key=account, dimension=dimension,
                                 next_eligible_at=max(blocked))
        windows.append((dimension, ident, units))
    return windows
