"""Registered catalog checks and evaluator-only atomic enrollment plumbing."""

from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5

from research.evaluation import restricted_contract_binding as binder
from research.experiments.workspace import ExperimentalWorkspace


def candidate(content):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "candidate.py",
        "files": [{"path": "candidate.py", "kind": "source", "content": content}],
        "metric": "accuracy",
        "baseline": "registered queue rule",
        "acceptance_criterion": "independent development comparison",
        "representative_inputs": "integer features",
    }).manifest()


class _Transport:
    def __init__(self, evidence):
        self.scope = SimpleNamespace(workspace_id=UUID(binder.LAB_WORKSPACE_ID), project_id=uuid4())
        self.plan = uuid4()
        self.evidence = evidence
        self.statements = []
        self.bound = False
        self.calls = 0

    @contextmanager
    def _transaction(self, *, evaluating):
        assert evaluating
        self.calls += 1
        yield self

    def execute(self, sql, params=()):
        self.statements.append((sql, params))
        if "INSERT INTO ar.restricted_cohorts" in sql:
            self.bound = True

    def fetchone(self):
        return (True,)

    def fetchall(self):
        return [] if self.bound else [(self.plan, "a" * 64, self.evidence, 75)]


def study(*manifests):
    return {"execution_status": "blocked", "experimental_workspaces": list(manifests)}


class RegisteredBindingTests(unittest.TestCase):
    def setUp(self):
        self.base = binder.baseline_manifest()
        self.candidate = candidate("queue_length >= 3 and wait_minutes > 1")

    def test_binds_exact_versions_and_private_labels_once(self):
        transport = _Transport(study(self.base, self.candidate))
        self.assertTrue(binder.bind_initial_registered_comparison(transport))
        self.assertFalse(binder.bind_initial_registered_comparison(transport))
        inserts = [(sql, args) for sql, args in transport.statements if "INSERT INTO" in sql]
        self.assertEqual(len(inserts), 2)
        binding, cohort = [params for _, params in inserts]
        self.assertEqual(binding[:4], cohort[:4])
        self.assertEqual(binding[3], uuid5(transport.plan, binder.CONTRACT_ID))
        self.assertEqual(binding[5:7], (self.base["version_sha256"], self.candidate["version_sha256"]))
        self.assertEqual(binding[8], binder.public_descriptor()["dataset_sha256"])
        self.assertNotEqual(binding[8], binding[9])
        self.assertEqual(binding[-2:], (75, binder.PROFILE))
        _, rows, labels = binder.development_cohort()
        self.assertEqual(cohort[4].obj, rows)
        self.assertEqual(cohort[5].obj, labels)

    def test_fails_closed_for_missing_or_duplicated_baseline_or_invalid_candidate(self):
        scenarios = (
            study(self.candidate),
            study(self.base, self.base, self.candidate),
            study(self.base, candidate("print(queue_length)")),
            study(self.base, candidate("queue_length >= 4")),
            {**study(self.base, self.candidate), "objective_completeness": {"version": 1, "workspaces": []}},
        )
        for evidence in scenarios:
            with self.subTest(evidence=evidence):
                transport = _Transport(evidence)
                self.assertFalse(binder.bind_initial_registered_comparison(transport))
                self.assertFalse(any("INSERT INTO" in sql for sql, _ in transport.statements))

    def test_lab_scope_runtime_and_input_pin_before_database_access(self):
        evidence = study(self.base, self.candidate)
        outside = _Transport(evidence)
        outside.scope.workspace_id = uuid4()
        self.assertFalse(binder.bind_initial_registered_comparison(outside))
        self.assertEqual(outside.calls, 0)
        transport = _Transport(evidence)
        self.assertFalse(binder.bind_initial_registered_comparison(transport, image_digest="invalid"))
        with patch.object(binder, "public_descriptor",
                          return_value={**binder.public_descriptor(), "dataset_sha256": "0" * 64}):
            self.assertFalse(binder.bind_initial_registered_comparison(transport))
        self.assertEqual(transport.calls, 0)
