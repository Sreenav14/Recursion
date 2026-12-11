"""Exclude overlapping registered measurements on the local PostgreSQL stack."""

from contextlib import contextmanager


_EXPERIMENT_SLOT = int.from_bytes(b"RCRSTIME", "big")


@contextmanager
def experiment_slot(connection):
    acquired = connection.execute("SELECT pg_try_advisory_lock(%s)", (_EXPERIMENT_SLOT,)).fetchone() == (True,)
    try:
        yield acquired
    finally:
        if acquired:
            connection.execute("SELECT pg_advisory_unlock(%s)", (_EXPERIMENT_SLOT,))
