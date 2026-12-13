"""No model or MinIO/DB calls: independent reuse of already sealed packages."""
from contextlib import nullcontext
from importlib import import_module
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.kernel import Scope, fingerprint
from research.persistence import python_evaluation_packages as packages


class ReusablePythonPackageTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan, self.prior = uuid4(), uuid4()
        self.plan_sha = "a"*64
        self.profile_sha = "b"*64
        self.cohort = "c"*64
        self.draft = {"sealed": "draft"}
        self.package_sha = fingerprint(self.draft)
        self.profile = Mock(profile="same-profile", revision=3)
        self.profile.model_dump.return_value = {"profile": "same-profile", "revision": 3, "proof": "frozen"}
        self.request = SimpleNamespace(profile=self.profile, proposal=SimpleNamespace(runtime_request=None),
                                       approved_baseline_contract_sha256=None)
        self.env = SimpleNamespace(image_ref="approved-image", datasets=(SimpleNamespace(),))
        self.row = (self.prior, self.package_sha, self.cohort, self.profile.profile,
                    self.profile.revision, self.profile_sha, self.draft)

    def test_only_one_exact_same_scope_package_can_reuse(self):
        cursor = Mock()
        # Each lookup starts with the reuse function probe. An ordinary plan
        # then has a present generated-reference function but no reference pin.
        cursor.fetchone.side_effect = [(True,), (True,), (True,), (True,), (True,), (True,), (None,), (True,)]
        with (patch.object(packages, "_restore_request", return_value=self.request),
              patch.object(packages, "_packet", return_value=(self.env, self.draft)),
              patch.object(packages, "read_numeric_development_feature", return_value=None),
              patch.object(packages.RuntimeCatalog, "match_environment", return_value=True) as runtime,
              patch.object(packages.ExecutionProfiles, "resolve", return_value=
                  self.profile.model_dump() | {"contract_sha256": self.profile_sha})):
            for rows in ([], [self.row, self.row], [tuple(["foreign-plan", "f"*64, *self.row[2:]])]):
                cursor.fetchall.return_value = rows
                self.assertIsNone(packages._approved_reusable_package(cursor, self.scope, self.plan, self.plan_sha,
                                                                      expected_image=self.env.image_ref))
            cursor.fetchall.return_value = [self.row]
            self.assertIsNone(packages._approved_reusable_package(cursor, self.scope, self.plan, self.plan_sha,
                                                                  expected_image="wrong-runtime"))
            self.assertEqual(packages._approved_reusable_package(cursor, self.scope, self.plan, self.plan_sha,
                                                                 expected_image=self.env.image_ref),
                             (self.prior, self.package_sha))
            runtime.return_value = False
            self.assertIsNone(packages._approved_reusable_package(cursor, self.scope, self.plan, self.plan_sha))

    def test_worker_probe_is_read_only_and_actual_reuse_calls_independent_function(self):
        cursor = Mock()
        cursor.fetchone.return_value = (True,)
        transport = Mock(scope=self.scope, has_pinned_runtime_policy=True, expected_image_ref=self.env.image_ref)
        transport._transaction.return_value = nullcontext(cursor)
        with (patch("research.persistence.python_plan_review.pending_reviews",
                    return_value=((self.plan,self.plan_sha,{"objective":"immutable"}),)),
              patch.object(packages, "_approved_reusable_package", return_value=(self.prior,self.package_sha))):
            self.assertTrue(packages.work_reusable_python_package(transport, storage_probe=True))
            cursor.execute.assert_not_called()
            self.assertTrue(packages.work_reusable_python_package(transport))
        self.assertIn("SELECT ar.reuse_python_evaluation_package", cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1],
                         (self.scope.workspace_id,self.scope.project_id,self.plan,self.plan_sha,self.prior,self.package_sha))

    def test_binding_revalidates_reviewed_runtime_and_every_baseline_pin(self):
        cursor = Mock()
        row = (self.plan, self.plan_sha, self.profile.profile, self.profile.revision,
               self.profile_sha, self.draft, self.cohort)
        self.request.proposal.runtime_request = object()
        profile = self.profile.model_dump() | {"contract_sha256": self.profile_sha}
        for matches, current in ((False, profile), (True, None), (True, profile | {"proof": "changed"})):
            cursor.fetchone.side_effect = [(True,), row]
            with (patch.object(packages, "_restore_request", return_value=self.request),
                  patch.object(packages, "_packet", return_value=(self.env, self.draft)),
                  patch.object(packages.RuntimeCatalog, "match_environment", return_value=matches) as runtime,
                  patch.object(packages.ExecutionProfiles, "resolve", return_value=current) as registry):
                resolved = packages.resolve_approved_package_policy(cursor, self.scope, self.plan, self.plan_sha)
                self.assertEqual(resolved, packages.ApprovedPackageResolution("invalid"))
                runtime.assert_called_once_with(cursor, self.scope, self.env,
                                                request=self.request.proposal.runtime_request)
                self.assertEqual(registry.call_count, int(matches))

    def test_resolver_keeps_genuinely_absent_and_unusable_policy_distinct(self):
        cursor = Mock()
        cursor.fetchone.side_effect = [(True,), None, (True,), (uuid4(), self.plan_sha)]
        self.assertEqual(packages.resolve_approved_package_policy(cursor, self.scope, self.plan, self.plan_sha),
                         packages.ApprovedPackageResolution("missing"))
        self.assertEqual(packages.resolve_approved_package_policy(cursor, self.scope, self.plan, self.plan_sha),
                         packages.ApprovedPackageResolution("invalid"))

    def test_resolver_returns_only_exact_approved_baseline_and_runtime(self):
        cursor = Mock()
        cursor.fetchone.side_effect = [(True,), (
            self.plan, self.plan_sha, self.profile.profile, self.profile.revision,
            self.profile_sha, self.draft, self.cohort), (True,), (None,)]
        self.request.proposal = SimpleNamespace(runtime_request=None, dataset="source", reference_baseline="naive",
                                               resource_profile="bounded", metric="mae", k=None,
                                               minimum_improvement=0.0)
        self.request.baseline_manifest = {"version_sha256": "e" * 64}
        self.request.feature_object = packages.PythonFeatureObjectPins(
            bucket="ar-sources", key="checked-feature", version_id="checked-1", sha256="f" * 64, size_bytes=1)
        profile = self.profile.model_dump() | {"contract_sha256": self.profile_sha}
        with (patch.object(packages, "_restore_request", return_value=self.request),
              patch.object(packages, "_packet", return_value=(self.env, self.draft)),
              patch.object(packages, "read_numeric_development_feature", return_value=None),
              patch.object(packages.RuntimeCatalog, "match_environment", return_value=True),
              patch.object(packages.ExecutionProfiles, "resolve", return_value=profile)):
            resolved = packages.resolve_approved_package_policy(cursor, self.scope, self.plan, self.plan_sha)
        self.assertEqual(resolved.status, "ready")
        self.assertEqual(resolved.policy.baseline_profile, (self.profile.profile, self.profile.revision, self.profile_sha))
        self.assertEqual(resolved.policy.cohort_sha256, self.cohort)
        self.assertIs(resolved.policy.environment, self.env)

    def test_designated_baseline_cannot_be_substituted_or_implicitly_approved(self):
        cursor = Mock()
        self.request.approved_baseline_contract_sha256 = self.profile_sha
        registered = self.profile.model_dump() | {"contract_sha256": self.profile_sha}
        with patch.object(packages.ExecutionProfiles, "resolve") as lookup:
            for resolved in (None, registered | {"contract_sha256": "f" * 64},
                             registered | {"proof": "different profile contents"}):
                lookup.return_value = resolved
                self.assertIsNone(packages._resolve_designated_baseline(cursor, self.scope, self.request))
            lookup.return_value = registered
            self.assertEqual(packages._resolve_designated_baseline(cursor, self.scope, self.request), registered)
            lookup.assert_called_with(cursor, self.scope, self.profile.profile, self.profile.revision)

    def test_sql_locks_current_owner_plan_and_reuses_only_matching_independent_receipts(self):
        migration = import_module("migrations.versions.0101_python_evaluation_package")
        with patch.object(migration.op, "execute") as command:
            migration.upgrade()
        sql = command.call_args.args[0]
        reuse = sql.split("CREATE FUNCTION ar.reusable_python_evaluation_package",1)[1].split(
             "CREATE FUNCTION ar.approved_python_package_selector",1)[0]
        for requirement in (
            "i.plan->>'objective'=target.plan->>'objective'",
            "coalesce(i.plan->'constraints','[]'::jsonb)=coalesce(target.plan->'constraints','[]'::jsonb)",
            "i.plan->'work_limits' IS NOT DISTINCT FROM target.plan->'work_limits'",
            "(old.workspace_id,old.project_id)=(w,p)",
            "(SELECT count(*) FROM compatible)=1", "FOR UPDATE", "ar.decide_python_plan_review",
            "TO ar_evaluator", "reused_source_plan_id",
        ):
            self.assertIn(requirement, reuse)
        self.assertNotIn("vault.",reuse)
