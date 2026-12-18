"""Dry seed assertions: no DB or application process."""
from dataclasses import replace
import json
from unittest import TestCase

from research.kernel.fingerprint import fingerprint
from research.kernel.research_contracts import ResearchPlan

from tests.e2e.disposable_ui_identity import VerifiedScratchBinding
from tests.e2e.disposable_ui_seed_plan import build_disposable_ui_seed


class DisposableUiSeedTests(TestCase):
    def setUp(self):
        self.binding = VerifiedScratchBinding(
            "a" * 64, "b" * 32, "sha256:" + "c" * 64, 57842,
            "recursion_a6_fixture", "7812345678901234567",
            "0113_registered_cancel", "recursion_migrator",
        )

    def test_exact_five_parameterized_inserts_and_domain_draft(self):
        seed = build_disposable_ui_seed(self.binding)
        self.assertEqual(seed, build_disposable_ui_seed(self.binding))
        self.assertEqual(seed.issuer, "recursion-disposable-ui:" + self.binding.nonce)
        self.assertEqual(seed.subject, "synthetic-viewer")
        self.assertEqual([q.split()[2] for q, _ in seed.statements],
                         ["ar.users", "ar.workspaces", "ar.memberships", "ar.projects", "ar.research_intakes"])
        for sql, params in seed.statements:
            self.assertEqual(sql.count("%s"), len(params))
            self.assertNotIn(self.binding.nonce, sql)
            self.assertNotIn("ON CONFLICT", sql)
        actor = seed.statements[0][1][0]
        self.assertEqual(seed.statements[2][1], (seed.scope.workspace_id, actor, "viewer"))
        workspace, project, plan_id, created_by, _, digest, payload = seed.statements[-1][1]
        self.assertEqual((workspace, project, plan_id, created_by),
                         (seed.scope.workspace_id, seed.scope.project_id, seed.plan_id, actor))
        plan = ResearchPlan.model_validate_json(payload)
        data = json.loads(payload)
        self.assertEqual(data.pop("plan_sha256"), digest)
        self.assertEqual(fingerprint({"scope": seed.scope.model_dump(mode="json"), "plan": data,
                                      "manifest": None}), digest)
        self.assertEqual(plan.state, "needs_input")
        self.assertTrue(plan.objective_review_pending)
        self.assertFalse(plan.experiment_required)
        self.assertIsNone(plan.linked_campaign_id)
        self.assertIsNone(plan.budget_authorization)

    def test_cross_nonce_and_unverified_target(self):
        seed = build_disposable_ui_seed(self.binding)
        other = build_disposable_ui_seed(replace(self.binding, nonce="d" * 32))
        self.assertNotEqual(other.scope, seed.scope)
        self.assertNotEqual(other.plan_id, seed.plan_id)
        for bad in (None, replace(self.binding, database="postgres"),
                    replace(self.binding, schema="legacy"), replace(self.binding, nonce="invalid")):
            with self.assertRaises(PermissionError):
                build_disposable_ui_seed(bad)
