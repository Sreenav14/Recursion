"""Saved requirements resolve only to unique, independently approved pins."""
from contextlib import nullcontext
from dataclasses import replace
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.development.reusable_python_policy import ReusablePythonPolicy, _COMPATIBILITY, _pair, reusable_evaluator_loader, schedule_workspace_checks
from research.evaluation.python_contract_proposal import PythonEvaluationProposal
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope, fingerprint
from research.persistence.object_result_transport import ObjectResultTransport


class ReusablePythonPolicyTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan = uuid4()
        self.selection = ("versioned-data", "baseline", "cpu", "mae", None, 0.1)
        self.proposal = dict(zip(("dataset","reference_baseline","resource_profile","metric","k","minimum_improvement"),
                                 self.selection, strict=True)) | {"workload": "Small fixed corpus"}
        self.environment = Mock(image_ref="cached-image", environment_sha256="a"*64)
        self.policy = ReusablePythonPolicy(self.scope, self.selection, self.environment, Mock(),
                                           ("baseline-profile", 1, "b"*64), "d"*64)
        pins = {key: "pinned" for key in _COMPATIBILITY}
        pins.update(dataset_id=str(uuid4()), dataset_version_id=str(uuid4()), development_split_id=str(uuid4()),
                    evaluator_adapter="numeric-metrics", output_schema_sha256="e"*64)
        self.baseline_manifest = {"version_sha256": "1"*64}
        self.candidate = {"version_sha256": "2"*64}
        self.baseline = dict(pins, contract_sha256="b"*64, workspace_manifest_sha256=fingerprint(self.baseline_manifest))
        self.profile = dict(pins, profile="candidate-profile", revision=2, contract_sha256="c"*64)
        self.cursor = Mock()

    def test_match_fails_closed_on_drift_and_duplicate_grants(self):
        with (patch.object(ExperimentalWorkspace,"verify_manifest"), patch("research.development.reusable_python_policy._lane_profile"),
              patch("research.development.reusable_python_policy.ExecutionProfiles.resolve", return_value=self.baseline),
              patch("research.development.reusable_python_policy._approved_matches") as approved):
            for matches in (
                [],
                [self.profile, dict(self.profile, revision=3)],
                [dict(self.profile, development_split_id=str(uuid4()))],
            ):
                with self.subTest(matches=matches):
                    approved.return_value = matches
                    self.assertIsNone(_pair(self.cursor, self.policy, [self.baseline_manifest, self.candidate]))
            approved.return_value = [self.profile]
            self.assertEqual(_pair(self.cursor, self.policy, [self.baseline_manifest, self.candidate]),
                             (self.baseline, self.baseline_manifest, self.candidate, self.profile, False))

    def test_exact_durable_setup_nominates_one_unbound_version_but_never_breaks_approved_ties(self):
        policy = replace(self.policy, allow_exact_generated_profiles=True)
        second = {"version_sha256": "3"*64}
        with (patch.object(ExperimentalWorkspace, "verify_manifest"),
              patch("research.development.reusable_python_policy._lane_profile"),
              patch("research.development.reusable_python_policy.ExecutionProfiles.resolve", return_value=self.baseline),
              patch("research.development.reusable_python_policy._approved_matches", return_value=[]) as approved):
            for select in (False, True):
                for inputs in ([self.candidate, second], [second, self.candidate]):
                    publishable, reasons = [], []
                    self.assertIsNone(_pair(self.cursor, policy, [self.baseline_manifest, *inputs],
                                            why=reasons, publishable=publishable, select_initial=select))
                    self.assertEqual(publishable, [self.candidate] if select else [])
                    self.assertEqual(reasons, ["object_review_candidate_unapproved" if select else
                                               "object_review_candidate_ambiguous"])
            approved.return_value = [self.profile]
            publishable, reasons = [], []
            self.assertIsNone(_pair(self.cursor, policy, [self.baseline_manifest, second, self.candidate],
                                    why=reasons, publishable=publishable, select_initial=True))
            self.assertEqual(publishable, [])
            self.assertEqual(reasons, ["object_review_candidate_ambiguous"])

    def test_pending_saved_approval_binds_with_deterministic_id_without_queue_override(self):
        worker=ObjectResultTransport(None, self.scope, expected_image_ref="cached-image", approved_environment=Mock())
        self.cursor.fetchone.return_value=(True,)
        self.cursor.fetchall.return_value=[
            (uuid4(), "f"*64, dict(self.proposal, dataset="not-approved"), []),
            (self.plan, "f"*64, self.proposal, [self.baseline_manifest,self.candidate]),
        ]
        with (patch("research.development.reusable_python_policy.reusable_policies", return_value=(self.policy,)),
              patch.object(worker, "_transaction", return_value=nullcontext(self.cursor)),
              patch("research.development.reusable_python_policy._pair",
                    return_value=(self.baseline,self.baseline_manifest,self.candidate,self.profile,True)),
              patch("research.development.reusable_python_policy._bind_approved_revision"),
              patch("research.development.reusable_python_policy.RuntimeCatalog.match_environment", return_value=True),
              patch.object(worker,"bind_reviewed_comparison",return_value=True) as bind):
            poll=reusable_evaluator_loader("from protected service configuration")
            poll(worker,self.scope)
            poll(worker,self.scope)
        self.assertEqual(bind.call_count,2)
        a,b=bind.call_args_list
        self.assertEqual(a.args,b.args)
        self.assertEqual(a.args[0],self.plan)
        self.assertTrue(a.kwargs["external_baseline"])
        self.assertEqual(a.kwargs["candidate_profile"],("candidate-profile",2,"c"*64))
        self.assertEqual(a.kwargs["review"].proposal_sha256,
                         fingerprint(PythonEvaluationProposal.model_validate(self.proposal).model_dump(mode="json")))

    def test_present_unusable_durable_package_never_falls_back_to_workspace_policy(self):
        from research.persistence.python_evaluation_packages import ApprovedPackageResolution

        worker = ObjectResultTransport(None, self.scope, expected_image_ref="cached-image", approved_environment=Mock())
        self.cursor.fetchone.return_value = (True,)
        self.cursor.fetchall.return_value = [(self.plan, "f" * 64, self.proposal, [self.candidate])]
        with (patch("research.development.reusable_python_policy.reusable_policies", return_value=(self.policy,)),
              patch.object(worker, "_transaction", return_value=nullcontext(self.cursor)),
              patch("research.development.reusable_python_policy._pair", return_value=None) as pair,
              patch("research.development.reusable_python_policy._bind_approved_revision"),
              patch("research.development.reusable_python_policy.RuntimeCatalog.match_environment", return_value=True),
              patch("research.development.reusable_python_policy.allows_baseline", return_value=True),
              patch("research.development.reusable_python_policy.note_status") as note,
              patch("research.persistence.python_evaluation_packages.resolve_approved_package_policy") as resolver):
            poll = reusable_evaluator_loader("from protected service configuration", include_durable=True)
            resolver.return_value = ApprovedPackageResolution("invalid")
            poll(worker, self.scope)
            pair.assert_not_called()
            note.assert_called_once_with(worker, self.plan, "f" * 64, "object_review_pins_invalid")
            resolver.return_value = ApprovedPackageResolution("missing")
            poll(worker, self.scope)
            self.assertEqual(pair.call_args.args[:2], (self.cursor, self.policy))

    def test_successor_does_not_use_fallback_when_durable_package_is_invalid(self):
        from research.development.reusable_python_policy import _bind_approved_revision
        from research.persistence.python_evaluation_packages import ApprovedPackageResolution

        worker = ObjectResultTransport(None, self.scope, expected_image_ref="cached-image", approved_environment=Mock())
        proof = {"baseline_profile": "baseline-profile", "baseline_revision": 1,
                 "baseline_contract_sha256": "b" * 64, "template_profile": self.baseline,
                 "manifest": self.candidate, "plan_id": str(self.plan), "plan_sha256": "f" * 64}
        with (patch("research.persistence.object_model_feedback.next_successor_review", return_value=proof),
              patch.object(worker, "_transaction", return_value=nullcontext(self.cursor)),
              patch("research.persistence.python_evaluation_packages.resolve_approved_package_policy",
                    return_value=ApprovedPackageResolution("invalid")),
              patch("research.development.reusable_python_policy._approved_matches") as matches):
            self.assertFalse(_bind_approved_revision(worker, self.scope, (self.policy,), include_durable=True))
            matches.assert_not_called()

    def test_successor_requires_a_unique_independent_profile_with_original_pins(self):
        from research.development.reusable_python_policy import _bind_approved_revision
        worker = ObjectResultTransport(None, self.scope, expected_image_ref="cached-image", approved_environment=Mock())
        proof = {"baseline_profile": "baseline-profile", "baseline_revision": 1,
                 "baseline_contract_sha256": "b"*64, "template_profile": self.baseline,
                 "manifest": self.candidate, "plan_id": str(self.plan)}
        self.environment.environment_sha256 = self.baseline["environment_sha256"]
        with (patch("research.persistence.object_model_feedback.next_successor_review", return_value=proof),
              patch.object(worker, "_transaction", return_value=nullcontext(self.cursor)),
              patch.object(ExperimentalWorkspace, "verify_manifest"),
              patch("research.development.reusable_python_policy._lane_profile"),
              patch("research.development.reusable_python_policy._approved_matches") as approved,
              patch("research.persistence.object_model_feedback.bind_reviewed_successor", return_value=True) as bind):
            approved.return_value = [self.profile, dict(self.profile, revision=3)]
            self.assertFalse(_bind_approved_revision(worker, self.scope, (self.policy,)))
            bind.assert_not_called()
            approved.return_value = [self.profile]
            self.assertTrue(_bind_approved_revision(worker, self.scope, (self.policy,)))
            bind.assert_called_once_with(worker, self.plan, profile_slug="candidate-profile", revision=2, contract_sha256="c"*64)

    def test_external_baseline_must_match_owned_bytes_and_exact_approved_profile(self):
        pin = replace(self.policy, baseline_manifest=json.dumps(self.baseline_manifest).encode())
        with (patch.object(ExperimentalWorkspace, "verify_manifest"),
              patch("research.development.reusable_python_policy._lane_profile"),
              patch("research.development.reusable_python_policy.ExecutionProfiles.resolve", return_value=self.baseline),
              patch("research.development.reusable_python_policy._approved_matches", return_value=[self.profile])):
            self.assertIsNone(_pair(self.cursor, self.policy, [self.candidate]))
            self.assertIsNone(_pair(self.cursor, replace(pin,baseline_manifest=b'{"version_sha256":"tampered"}'),
                                    [self.candidate]))
            self.assertEqual(_pair(self.cursor, pin, [self.candidate]),
                             (self.baseline, self.baseline_manifest, self.candidate, self.profile, True))


    def test_workspace_checks_reuse_approved_runtime_without_dataset_or_artifact_access(self):
        from research.experiments.research_environment import MIB, ObjectDatasetHandle, ResearchEnvironment, ResearchResourceBudget

        runtime = Mock(image_ref="registry.example.org/python@sha256:"+"a"*64,
                       digest="b"*64, capabilities=("run", "compile", "test"))
        data = ObjectDatasetHandle(self.scope.workspace_id, self.scope.project_id, uuid4(), uuid4(),
                                   "c"*64, "d"*64, 40, "application/json", "development_features")
        limits = ResearchResourceBudget(1, 96*MIB, 8*MIB, 90, 60, 45, 60*MIB, 64, 4, MIB, MIB,
                                        4096, 512, 1, 600, 8192, 10, 10, 4096)
        environment = ResearchEnvironment(self.scope.workspace_id, self.scope.project_id, runtime.image_ref,
                                          limits, datasets=(data,))
        candidate = ExperimentalWorkspace.model_validate({
            "entrypoint": "code.py",
            "files": [{"path": "code.py", "kind": "source", "content": "pass"},
                      {"path": "test_code.py", "kind": "test", "content": "pass"}],
            "metric": "Error", "baseline": "Trusted", "acceptance_criterion": "Lower",
            "representative_inputs": "Numbers",
        }).manifest()
        transport = Mock()
        schedule_workspace_checks(transport, self.scope, self.plan, candidate, environment, runtime)
        calls = transport.workspace_check_queue.return_value.enqueue.call_args_list
        self.assertEqual([c.kwargs["check"].operation for c in calls], ["python_syntax", "python_development_tests"])
        for call in calls:
            self.assertEqual(call.args, (self.plan,))
            self.assertEqual(call.kwargs["runtime_sha256"], runtime.digest)
            isolated = call.kwargs["environment"]
            self.assertEqual(isolated.image_ref, environment.image_ref)
            self.assertEqual(isolated.datasets, ())
            self.assertEqual(isolated.resources.wall_seconds, 30)
            self.assertEqual(isolated.resources.processes, 1)
            self.assertEqual(isolated.resources.max_artifacts, 0)
            self.assertEqual(call.kwargs["check"].version_sha256, candidate["version_sha256"])

        transport.reset_mock()
        runtime.image_ref = "unknown"
        schedule_workspace_checks(transport, self.scope, self.plan, candidate, environment, runtime)
        transport.workspace_check_queue.assert_not_called()


    def test_profile_approval_requires_explicit_independent_policy_and_identical_inputs(self):
        from research.development.reusable_python_policy import ProfileRegistration, review_generated_profile
        from research.persistence.execution_manifest_publisher import generated_candidate_profile
        worker = ObjectResultTransport(None, self.scope, expected_image_ref="cached-image", approved_environment=Mock())
        scoped_policy = replace(self.policy, allow_exact_generated_profiles=True)
        version = self.candidate["version_sha256"]
        slug = generated_candidate_profile(self.plan, version, scoped_policy.baseline_profile)
        template = dict.fromkeys(ProfileRegistration.model_fields, "pinned")
        template.update(workspace_manifest_id=str(uuid4()), contract_sha256="b"*64, evaluator_adapter="numeric-metrics")
        draft = template | dict(profile=slug, revision=1, workspace_manifest_id=str(uuid4()), contract_sha256="c"*64)
        with (patch.object(worker, "_transaction", return_value=nullcontext(self.cursor)),
              patch.object(ExperimentalWorkspace, "verify_manifest"),
              patch("research.development.reusable_python_policy._lane_profile"),
              patch("research.development.reusable_python_policy.RuntimeCatalog.match_environment", return_value=True),
              patch("research.development.reusable_python_policy.ExecutionProfiles.resolve", return_value=template),
              patch("research.development.reusable_python_policy.ExecutionProfiles.read_registered") as registered,
              patch("research.development.reusable_python_policy.ExecutionProfiles.approve", return_value=True) as approve):
            self.assertFalse(review_generated_profile(worker, self.policy, self.plan, self.candidate))
            registered.assert_not_called()
            registered.return_value = draft | {"development_split_id": "different"}
            self.assertFalse(review_generated_profile(worker, scoped_policy, self.plan, self.candidate))
            approve.assert_not_called()
            registered.return_value = draft
            self.assertTrue(review_generated_profile(worker, scoped_policy, self.plan, self.candidate))
            approve.assert_called_once_with(self.cursor, self.scope, slug, 1, "c"*64)
