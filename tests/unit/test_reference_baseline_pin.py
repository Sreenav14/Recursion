"""Scope and byte-identity checks for a reference source pinned into a plan."""
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from research.kernel import Problem, Scope
from research.persistence.research_intake import _pin_python_reference_baseline


class ReferenceBaselinePinTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.artifact = uuid4()
        self.cursor = Mock()
        self.prefix = ("ar-artifacts", f"{self.scope.workspace_id}/{self.scope.project_id}/manual/" + "a" * 64)

    def test_pins_exact_ready_json_without_exposing_object_location(self):
        self.cursor.fetchone.return_value = (*self.prefix, "immutable-version", "a" * 64, 515)
        pin = _pin_python_reference_baseline(self.cursor, self.scope, self.artifact)
        self.assertEqual(pin.artifact_id, self.artifact)
        self.assertEqual(pin.artifact_sha256, "a" * 64)
        self.assertEqual(pin.object_version, "immutable-version")
        statement, parameters = self.cursor.execute.call_args.args
        self.assertEqual(parameters, (self.scope.workspace_id, self.scope.project_id, self.artifact))
        self.assertIn("status='ready'", statement)
        self.assertIn("retention_until>clock_timestamp()", statement)
        self.assertIn("media_type='application/json'", statement)
        self.assertNotIn("object_key", pin.model_dump())

    def test_missing_or_unversioned_reference_stops_at_scope_boundary(self):
        for row in (None, (None, "a" * 64, 2), ("null", "a" * 64, 2),
                    (" unknown ", "a" * 64, 2), ("x" * 257, "a" * 64, 2)):
            with self.subTest(row=row), self.assertRaises(Problem):
                self.cursor.fetchone.return_value = (*self.prefix, *row) if row else None
                _pin_python_reference_baseline(self.cursor, self.scope, self.artifact)
