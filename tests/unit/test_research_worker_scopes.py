"""Scope discovery and checkpoint replay regression coverage."""

import json
from threading import Event
from unittest import TestCase
from unittest.mock import MagicMock
from uuid import UUID, uuid4

from langgraph.graph import END, START, StateGraph
from typing import TypedDict

from research.orchestration.checkpoints import invoke_or_resume, new_checkpointer, thread_config
from research.persistence.research_notifications import wake_research_worker
from research.persistence.research_worker_scopes import active_project_scopes, shared_research_scopes


class State(TypedDict):
    first: bool
    second: bool


class ResearchCoordinationTest(TestCase):
    def test_kafka_replay_coalesces_and_cannot_wake_another_workspace(self):
        workspace, event = uuid4(), uuid4()
        payload = json.dumps({"version": 1, "event": str(event), "workspace": str(workspace),
                              "project": str(uuid4()), "plan": str(uuid4()), "revision": 1}).encode()
        key = str(event).encode()
        readiness = Event()
        self.assertFalse(wake_research_worker(key, payload, uuid4(), readiness))
        self.assertFalse(wake_research_worker(b"unrelated-key", payload, workspace, readiness))
        self.assertFalse(readiness.is_set())
        for _ in range(2):
            self.assertTrue(wake_research_worker(key, payload, workspace, readiness))
        self.assertTrue(readiness.is_set())
        readiness.clear()
        self.assertFalse(readiness.is_set())

    def test_projects_are_keyset_paged_under_the_assigned_workspace(self):
        workspace, first, second = uuid4(), UUID(int=1), UUID(int=2)
        connect = MagicMock()
        cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [[(first,)], [(second,)], []]
        scopes = list(active_project_scopes(connect, workspace, page_size=1))
        self.assertEqual([(scope.workspace_id, scope.project_id) for scope in scopes],
                         [(workspace, first), (workspace, second)])
        transactions = cursor.execute.call_args_list
        self.assertEqual([call.args[1] for call in transactions[::2]], [(str(workspace),)] * 3)
        self.assertEqual([call.args[1] for call in transactions[1::2]],
                         [(workspace, None, None, None, None, 1), (workspace, None, None, first, first, 1), (workspace, None, None, second, second, 1)])

    def test_regular_worker_projects_have_the_explicit_cutover(self):
        workspace = uuid4()
        since = "2026-12-06T19:33:00Z"
        connect = MagicMock()
        cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        self.assertEqual(list(active_project_scopes(connect, workspace, created_since=since)), [])
        self.assertIn("p.created_at >=", cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1], (workspace, since, since, None, None, 32))

    def test_shared_discovery_pages_across_workspaces_without_pinning_scope(self):
        first = [(UUID(int=1), UUID(int=i)) for i in range(32)]
        second = [(UUID(int=2), UUID(int=1))]
        connect = MagicMock()
        cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [first, second]
        self.assertEqual([(scope.workspace_id, scope.project_id) for scope in shared_research_scopes(connect)],
                         first + second)
        self.assertEqual([call.args[1] for call in cursor.execute.call_args_list], [(None, None), first[-1]])

    def test_resume_does_not_reexecute_completed_node_or_terminal_graph(self):
        saver = new_checkpointer()
        config = thread_config(uuid4())
        visited = []

        def build(*, interrupted=False):
            def first(_):
                visited.append("first")
                return {"first": True}

            def second(_):
                if interrupted:
                    raise RuntimeError("worker interrupted")
                visited.append("second")
                return {"second": True}

            graph = StateGraph(State)
            graph.add_node("planning", first)
            graph.add_node("evaluation", second)
            graph.add_edge(START, "planning").add_edge("planning", "evaluation").add_edge("evaluation", END)
            return graph.compile(checkpointer=saver)

        with self.assertRaisesRegex(RuntimeError, "worker interrupted"):
            invoke_or_resume(build(interrupted=True), config, {"first": False, "second": False})
        expected = {"first": True, "second": True}
        self.assertEqual(invoke_or_resume(build(), config, {"first": False, "second": False}), expected)
        self.assertEqual(invoke_or_resume(build(), config, {"first": False, "second": False}), expected)
        self.assertEqual(visited, ["first", "second"])
