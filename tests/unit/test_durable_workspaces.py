from unittest import TestCase
from unittest.mock import MagicMock
from uuid import uuid4

from research.api.auth import Principal
from research.api.durable_reports import PostgresReportCatalog


class TestDurableWorkspaces(TestCase):
    def setUp(self):
        self.connection = MagicMock()
        self.connection.__enter__.return_value = self.connection
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.catalog = PostgresReportCatalog(lambda: self.connection)
        self.actor = uuid4()
        self.subject = Principal(subject="researcher", issuer="verified")

    def test_discovery_sets_verified_account_context(self):
        workspace_id = uuid4()
        self.cursor.fetchone.return_value = (self.actor,)
        self.cursor.fetchall.return_value = [(workspace_id, "Research", "viewer")]
        views = self.catalog.workspaces(self.subject)
        self.assertEqual([(view.id, role) for view, role in views], [(workspace_id, "viewer")])
        self.assertEqual(self.cursor.execute.call_args_list[1].args[1], ("verified", "researcher"))
        self.assertEqual(self.cursor.execute.call_args_list[2].args[1], (str(self.actor),))

    def test_workspace_creation_records_owner_in_the_same_transaction(self):
        self.cursor.fetchone.side_effect = [(self.actor,), (uuid4(),)]
        workspace = self.catalog.create_workspace(self.subject, "Research", "create-1")
        self.assertEqual(self.cursor.execute.call_args.args[1], (workspace.id, self.actor))
        self.connection.transaction.assert_called_once()
        self.cursor.fetchone.side_effect = [(self.actor,), None, ("Research",)]
        self.assertEqual(self.catalog.create_workspace(self.subject, "Research", "create-1"), workspace)

    def test_viewer_cannot_create_project(self):
        self.cursor.fetchone.return_value = (self.actor, "viewer")
        self.assertIsNone(self.catalog.create_project(uuid4(), self.subject, "Project", "create-1"))
        self.assertEqual(self.cursor.execute.call_count, 3)
