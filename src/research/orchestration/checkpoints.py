"""Graph checkpoint wiring for research runs.

Local runs use LangGraph's in-memory saver, keyed by one stable thread id per
research run. The durable deployment swaps in the PostgreSQL checkpointer
(langgraph-checkpoint-postgres) behind this same thread-id scheme; that package
is not a local dependency, so Postgres checkpointing stays an integration gate
and is never faked here.
"""

from uuid import UUID

from langgraph.checkpoint.memory import InMemorySaver


def new_checkpointer() -> InMemorySaver:
    return InMemorySaver()


def thread_config(run_id: UUID) -> dict:
    return {"configurable": {"thread_id": f"research-v1:{run_id}"}}
