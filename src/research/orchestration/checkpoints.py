"""Open configured graph checkpoint storage and resume stable research threads."""

from contextlib import contextmanager
from uuid import UUID

from langgraph.checkpoint.memory import InMemorySaver


def new_checkpointer() -> InMemorySaver:
    return InMemorySaver()


def thread_config(run_id: UUID) -> dict:
    return {"configurable": {"thread_id": f"research-v1:{run_id}"}}


@contextmanager
def postgres_checkpointer(dsn: str):
    """Open the pre-provisioned checkpoint database with strict serialization."""
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from psycopg import connect
    from psycopg.rows import dict_row

    with connect(dsn, connect_timeout=5, autocommit=True, row_factory=dict_row) as connection:
        saver = PostgresSaver(connection, serde=JsonPlusSerializer(allowed_msgpack_modules=[]))
        # Schema setup is an explicit operator step. A missing schema must fail.
        connection.execute("SELECT 1 FROM checkpoints LIMIT 0")
        yield saver


def invoke_or_resume(graph, config, initial):
    """Resume a pending checkpoint or return the completed graph's saved result."""
    config = {**config, "max_concurrency": 3}
    snapshot = graph.get_state(config)
    if not snapshot.metadata:
        return graph.invoke(initial, config, durability="sync")
    if snapshot.next:
        return graph.invoke(None, config, durability="sync")
    return snapshot.values
