"""Verify a fresh process resumes a PostgreSQL checkpoint after hard termination."""

import argparse
import os
from pathlib import Path
import time
from typing import TypedDict
from unittest.mock import patch
from uuid import UUID

from langgraph.graph import END, START, StateGraph

from research.orchestration.checkpoints import invoke_or_resume, postgres_checkpointer, thread_config
from research.orchestration.objective_research import checkpointed_objective_study


class State(TypedDict):
    completed: bool


def exercise(dsn, round_id, marker, interrupt):
    def plan(_):
        with marker.open("a", encoding="utf-8") as stream:
            stream.write("planning\n")
        return {"completed": False}

    def evaluate(_):
        if interrupt:
            print("ready-for-interruption", flush=True)
            time.sleep(60)
            raise RuntimeError("The test did not interrupt evaluation")
        return {"completed": True}

    builder = StateGraph(State)
    builder.add_node("plan", plan)
    builder.add_node("evaluate", evaluate)
    builder.add_edge(START, "plan").add_edge("plan", "evaluate").add_edge("evaluate", END)
    with postgres_checkpointer(dsn) as saver:
        graph = builder.compile(checkpointer=saver)
        config = thread_config(round_id)
        assert invoke_or_resume(graph, config, {"completed": False})["completed"] is True
        assert invoke_or_resume(graph, config, {"completed": False})["completed"] is True
    assert marker.read_text(encoding="utf-8") == "planning\n"


def exercise_objective(dsn, round_id, marker, interrupt):
    source = {"id": "pinned-checkpoint-source", "excerpt": "Verified once"}

    def collect():
        with marker.open("a", encoding="utf-8") as stream:
            stream.write("sources\n")
        return [source], []

    def investigate(*, collect_public, alive):
        assert alive()
        assert collect_public() == ([source], [])
        if interrupt:
            print("ready-for-interruption", flush=True)
            time.sleep(60)
            raise RuntimeError("The test did not interrupt investigation")
        return {"collected_public_sources": [source]}

    with postgres_checkpointer(dsn) as saver, patch(
        "research.orchestration.objective_research.conduct_objective_study", side_effect=investigate,
    ) as conduct:
        for _ in range(2):
            result = checkpointed_objective_study(saver, f"objective-recovery-qa:{round_id}",
                                                   collect_public=collect, alive=lambda: True)
            assert result["collected_public_sources"] == [source]
        assert conduct.call_count <= 1
    assert marker.read_text(encoding="utf-8") == "sources\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round_id", type=UUID)
    parser.add_argument("marker", type=Path)
    parser.add_argument("--interrupt", action="store_true")
    parser.add_argument("--objective", action="store_true")
    args = parser.parse_args()
    run = exercise_objective if args.objective else exercise
    run(os.environ["RECURSION_TEST_CHECKPOINT_DSN"], args.round_id, args.marker, args.interrupt)
