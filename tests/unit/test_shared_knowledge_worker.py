"""Shared ingestion discovers fresh projects without widening the worker's CLI scope."""

from contextlib import redirect_stderr
from io import StringIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from workers.api.main import _poll_knowledge_projects, main


class StopAfterWaits:
    def __init__(self, max_waits):
        self.delays = []
        self.max_waits = max_waits

    def is_set(self):
        return len(self.delays) >= self.max_waits

    def wait(self, delay):
        self.delays.append(delay)


class SharedKnowledgeWorkerTest(TestCase):
    def test_discovers_fresh_projects_next_sweep_and_waits_even_when_busy(self):
        first, second = uuid4(), uuid4()
        sweeps = iter([(first,), (first, second)])
        handled = []
        stop = StopAfterWaits(2)

        def process(project):
            handled.append(project)
            return True

        _poll_knowledge_projects(stop, lambda: next(sweeps), process, shared=True)
        self.assertEqual(handled, [first, first, second])
        self.assertEqual(stop.delays, [2, 2])

    def test_failed_project_does_not_starve_second_project(self):
        first = SimpleNamespace(project_id=uuid4())
        second = SimpleNamespace(project_id=uuid4())
        seen = []

        def process(scope):
            if scope == first:
                raise RuntimeError("scope-local test failure")
            seen.append(scope.project_id)

        with self.assertLogs(level="WARNING") as logs:
            _poll_knowledge_projects(StopAfterWaits(1), lambda: (first, second), process, shared=True)
        self.assertEqual(seen, [second.project_id])
        self.assertIn("Knowledge project", logs.output[0])

    def test_fixed_project_drains_work_before_sleeping(self):
        project = uuid4()
        seen = []
        stop = StopAfterWaits(1)

        def process(scope):
            seen.append(scope)
            return len(seen) == 1

        _poll_knowledge_projects(stop, lambda: (project,), process, shared=False)
        self.assertEqual(seen, [project, project])
        self.assertEqual(stop.delays, [2])

    def test_shared_reconciliation_and_mixed_scope_are_refused_before_connecting(self):
        workspace = str(uuid4())
        for args in (
            ["--reconcile-embedding", "0" * 64],
            ["--knowledge-worker", "--project-id", str(uuid4())],
        ):
            argv = ["worker", *args, "--shared-projects", "--workspace-id", workspace]
            with self.subTest(args=args), patch("sys.argv", argv), redirect_stderr(StringIO()) as err:
                with self.assertRaises(SystemExit) as raised:
                    main()
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("Shared project discovery requires", err.getvalue())

