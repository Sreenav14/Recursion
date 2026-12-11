"""Independent approval remains a separate evaluator and control admission boundary."""

from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import research.api
from research.kernel import Scope
from research.persistence.object_result_transport import ObjectResearchExecutions, ObjectResultTransport
from research.persistence.restricted_execution import RestrictedAdmissionError


class ReviewedObjectAdmissionTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.cursor = Mock()
        self.plan, self.comparison, self.actor = uuid4(), uuid4(), uuid4()

    def test_dispatch_only_uses_durable_user_and_independent_approval(self):
        admission = ObjectResearchExecutions(None)
        deadline = datetime.now(timezone.utc)
        self.cursor.fetchone.side_effect = [(True,), (self.plan, self.comparison, self.actor, 60, deadline)]
        with patch.object(admission, "admit", return_value={"status": "queued"}) as admit:
            self.assertTrue(admission.admit_next_approved(self.cursor, self.scope))
        admit.assert_called_once_with(self.cursor, self.scope, self.plan, self.comparison,
                                     actor_id=self.actor, execution_seconds=60, runtime_ready=True,
                                     approval_deadline=deadline)
        self.assertEqual(self.cursor.execute.call_args.args[1], (self.scope.workspace_id, self.scope.project_id))

    def test_absent_migration_and_missing_approval_do_not_fall_back(self):
        service = ObjectResearchExecutions(None)
        with patch.object(service, "admit") as admit:
            for answers in ([(False,)], [(True,), None]):
                self.cursor.fetchone.side_effect = answers
                self.assertFalse(service.admit_next_approved(self.cursor, self.scope))
        admit.assert_not_called()

    def test_lost_profile_readiness_does_not_dispatch(self):
        service = ObjectResearchExecutions(None)
        self.cursor.fetchone.side_effect = [(True,), (self.plan, self.comparison, self.actor, 75, None)]
        with patch.object(service, "admit", side_effect=RestrictedAdmissionError("object_runtime_not_ready")):
            self.assertFalse(service.admit_next_approved(self.cursor, self.scope))

    def test_catalog_rejection_rolls_back_a_claim_before_exposure(self):
        image_ref = "docker.io/library/python@sha256:" + "1"*64
        approved = Mock(return_value=False)
        transport = ObjectResultTransport(None, self.scope, expected_image_ref=image_ref, approved_environment=approved)
        environment = Mock(image_ref=image_ref)
        self.cursor.fetchone.side_effect = [(True,), ({"execution_profile": "research-python-v2"},)]
        with (patch.object(transport, "_transaction", return_value=nullcontext(self.cursor)),
              patch.object(transport, "_native_busy", return_value=False),
              patch("research.persistence.object_result_transport._scoped_environment", return_value=environment),
              self.assertRaises(PermissionError)):
            transport.claim_execution("runner")
        approved.assert_called_once_with(self.cursor, self.scope, environment)

    def test_migration_preserves_role_scope_and_comparison_and_deadline_pins(self):
        sql = Path("migrations/versions/0091_reviewed_object_admission.py").read_text(encoding="utf-8")
        for pin in (
            "TO ar_evaluator", "TO ar_control", "REVOKE ALL ON TABLE", "python_evaluation_draft",
            "NOT ar.sandbox_scope_active(w,p)", "draft IS DISTINCT FROM proposal",
            "ar.object_runtime_ready", "NEW.deadline<=a.deadline", "a.approved_by=NEW.approved_by",
            "FOR UPDATE OF r SKIP LOCKED", "ar.reject_mutation()",
        ):
            if pin == "REVOKE ALL ON TABLE":
                self.assertIn("REVOKE ALL ON ar.object_evaluation_approvals FROM PUBLIC", sql)
            else:
                self.assertIn(pin, sql)

    def test_external_baseline_never_exempts_generated_candidate_completeness(self):
        base, candidate = "a"*64, "b"*64
        check = {"workspace_version_sha256": candidate, "status": "ready_for_admission_review"}
        evidence = {"objective_completeness": {"version": 1, "workspaces": [check]}}
        is_complete = ObjectResearchExecutions._workspace_complete
        self.cursor.fetchone.side_effect = [(evidence, base, candidate), (True,), (True,)]
        self.assertTrue(is_complete(self.cursor, self.scope, self.plan, self.comparison))
        self.cursor.fetchone.side_effect = [(evidence, base, candidate), (True,), (False,)]
        self.assertFalse(is_complete(self.cursor, self.scope, self.plan, self.comparison))
        altered = {"objective_completeness": {"version": 1, "workspaces": [dict(check, status="blocked")]}}
        self.cursor.fetchone.side_effect = [(altered, base, candidate), (True,), (True,)]
        self.assertFalse(is_complete(self.cursor, self.scope, self.plan, self.comparison))

    def test_required_image_claim_does_not_fall_back_to_unfiltered_work(self):
        image_ref = "docker.io/library/python@sha256:" + "1"*64
        transport = ObjectResultTransport(None, self.scope, expected_image_ref=image_ref,
                                          approved_environment=Mock(), require_image_claim=True)
        with patch.object(transport, "_transaction", return_value=nullcontext(self.cursor)):
            self.cursor.fetchone.side_effect = [(False,)]
            self.assertIsNone(transport.claim_evaluation("evaluator"))
            self.assertNotIn("SELECT ar.claim_object_research", str(self.cursor.execute.call_args_list))
            self.cursor.fetchone.side_effect = [(True,), (None,)]
            self.assertIsNone(transport.claim_evaluation("evaluator"))
        self.assertIn("SELECT ar.claim_object_research_for_image", self.cursor.execute.call_args.args[0])
        self.assertEqual(self.cursor.execute.call_args.args[1][-1], image_ref)
