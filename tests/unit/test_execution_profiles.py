import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from pydantic import ValidationError

from research.persistence.execution_profiles import ExecutionProfiles, ProfileRegistration, _RUNNER_FIELDS


def registration():
    return {
        "profile": "weighted-ranking-v1", "revision": 1,
        "workspace_manifest_id": uuid4(), "workspace_manifest_sha256": "1" * 64,
        "environment_id": uuid4(), "environment_sha256": "2" * 64,
        "dataset_id": uuid4(), "dataset_version_id": uuid4(), "dataset_manifest_sha256": "3" * 64,
        "development_split_id": uuid4(), "development_split_sha256": "4" * 64,
        "execution_adapter": "bounded-evaluation", "runtime_version": "0.8.4",
        "image_digest": "sha256:" + "5" * 64, "evaluator_adapter": "weighted-count",
        "evaluator_version": "1.0.0", "output_schema_sha256": "6" * 64,
        "max_seconds": 120, "max_memory_mib": 512, "max_disk_mib": 256,
        "max_cpus": 1, "max_output_bytes": 1600,
    }


class ExecutionProfileTests(unittest.TestCase):
    def setUp(self):
        self.scope = SimpleNamespace(workspace_id=uuid4(), project_id=uuid4())
        self.cursor = Mock()

    def test_only_pinned_environment_datasets_and_typed_bounded_limits_are_accepted(self):
        spec = registration()
        self.assertEqual(ProfileRegistration(**spec).execution_adapter, "bounded-evaluation")
        samples = (
            {"image_digest": "latest"}, {"environment_sha256": "missing"}, {"dataset_version_id": "latest"},
            {"max_cpus": 5}, {"max_seconds": True}, {"max_memory_mib": 4097}, {"max_output_bytes": 0},
            {"network": True}, {"labels": [1]}, {"environment_id": spec["workspace_manifest_id"]},
        )
        for rejected in samples:
            with self.subTest(rejected=rejected), self.assertRaises(ValidationError):
                ProfileRegistration(**(spec | rejected))

    def test_registration_submits_only_typed_pins_in_existing_scope(self):
        spec = ProfileRegistration(**registration())
        stored = {"profile": spec.profile, "revision": spec.revision, "contract_sha256": "a" * 64}
        self.cursor.fetchone.return_value = (stored,)
        self.assertEqual(ExecutionProfiles.register(self.cursor, self.scope, spec), stored)
        sql, (workspace, project, payload) = self.cursor.execute.call_args.args
        self.assertIn("ar.register_execution_profile", sql)
        self.assertEqual((workspace, project), (self.scope.workspace_id, self.scope.project_id))
        self.assertEqual(payload.obj, spec.model_dump(mode="json"))
        self.assertNotIn("registered_by", payload.obj)

    def test_evaluator_approval_and_revocation_bind_exact_contract(self):
        self.cursor.fetchone.return_value = (True,)
        digest = "a" * 64
        self.assertTrue(ExecutionProfiles.approve(self.cursor, self.scope, "profile-v1", 1, digest))
        self.assertIn("ar.approve_execution_profile", self.cursor.execute.call_args.args[0])
        self.assertEqual(self.cursor.execute.call_args.args[1][-3:], ("profile-v1", 1, digest))
        self.assertTrue(ExecutionProfiles.revoke(self.cursor, self.scope, "profile-v1", 1, digest, "contract_retired"))
        self.assertEqual(self.cursor.execute.call_args.args[1][-1], "contract_retired")

    def test_runner_uses_narrow_projection_and_rejects_unexpected_fields(self):
        self.cursor.fetchone.return_value = (None,)
        self.assertIsNone(ExecutionProfiles.resolve_runner(self.cursor, self.scope, "profile-v1", 1))
        read = self.cursor.execute.call_args.args[0]
        self.assertIn("ar.approved_runner_profile", read)
        self.assertNotIn("ar.approved_execution_profile", read)
        projection = dict.fromkeys(_RUNNER_FIELDS, "placeholder")
        self.cursor.fetchone.return_value = (projection,)
        self.assertEqual(ExecutionProfiles.resolve_runner(self.cursor, self.scope, "profile-v1", 1), projection)
        for leaked in ("dataset_id", "labels", "registered_by", "object_key"):
            with self.subTest(leaked=leaked), self.assertRaises(PermissionError):
                self.cursor.fetchone.return_value = (projection | {leaked: "private"},)
                ExecutionProfiles.resolve_runner(self.cursor, self.scope, "profile-v1", 1)
    def retained_candidate(self):
        from hashlib import sha256
        import json

        from research.experiments.workspace import ExperimentalWorkspace
        from research.kernel import Scope

        scope = Scope.parse(uuid4(), uuid4())
        manifest = ExperimentalWorkspace.model_validate({
            "entrypoint": "candidate.py",
            "files": [{"path": "candidate.py", "kind": "source", "content": "pass\n"}],
            "metric": "Independent metric", "baseline": "Existing comparator",
            "acceptance_criterion": "Independent checks", "representative_inputs": "Public feature fixture",
        }).manifest() | {"specialist_id": "assigned-candidate"}
        content = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        checksum = sha256(content).hexdigest()
        reader = Mock()
        reader.copy_verified.side_effect = lambda ref, sink, max_bytes: sink.write(content)
        location = ("ar-artifacts", f"{scope.workspace_id}/{scope.project_id}/workspaces/{checksum}",
                    "exact-object-version", checksum, len(content))
        baseline = ProfileRegistration(**(registration() | {
            "execution_adapter": "research-python-v2", "evaluator_adapter": "numeric-metrics",
        })).model_dump(mode="json") | {"contract_sha256": "a"*64, "approved_by": "independent-reviewer"}
        args = dict(plan_id=uuid4(), plan_sha256="b"*64, baseline_profile=baseline["profile"],
                    baseline_revision=baseline["revision"], baseline_contract_sha256=baseline["contract_sha256"],
                    candidate_profile="draft-candidate", candidate_revision=1,
                    retained_version_sha256=manifest["version_sha256"], retained_artifact_id=uuid4(),
                    artifact_reader=reader)
        return scope, manifest, location, baseline, args

    def test_candidate_is_draft_only_and_baseline_pins_are_copied_exactly(self):
        scope, manifest, location, baseline, args = self.retained_candidate()
        self.cursor.fetchall.return_value = [(manifest,)]
        stored = {"profile": "draft-candidate", "revision": 1}
        self.cursor.fetchone.side_effect = [(baseline,), location, (baseline,), (stored,)]
        self.assertEqual(ExecutionProfiles.register_object_candidate(self.cursor, scope, **args), stored)
        args["artifact_reader"].copy_verified.assert_called_once()
        sql, (_, _, payload) = self.cursor.execute.call_args.args
        self.assertIn("ar.register_execution_profile", sql)
        self.assertFalse(any("approve_execution_profile" in call.args[0] for call in self.cursor.execute.call_args_list))
        self.assertEqual(payload.obj, {key: baseline[key] for key in ProfileRegistration.model_fields} | {
            "profile": args["candidate_profile"], "revision": args["candidate_revision"],
            "workspace_manifest_id": str(args["retained_artifact_id"]), "workspace_manifest_sha256": location[3],
        })

    def test_candidate_rejects_missing_duplicate_or_stale_retention(self):
        scope, manifest, location, baseline, args = self.retained_candidate()
        cases = (
            ([], [(baseline,)], PermissionError),
            ([(manifest,), (manifest,)], [(baseline,)], PermissionError),
            ([(manifest,)], [(baseline,), None], PermissionError),
            ([(manifest,)], [(baseline,), (*location[:1], "other-scope/key", *location[2:])], PermissionError),
            ([(manifest,)], [(baseline,), (*location[:2], "null", *location[3:])], PermissionError),
            ([(manifest,)], [(baseline,), location, (None,)], PermissionError),
            ([(manifest,)], [(None,)], PermissionError),
        )
        for retained, reads, error in cases:
            with self.subTest(retained=len(retained), reads=len(reads)):
                cursor = Mock()
                cursor.fetchall.return_value = retained
                cursor.fetchone.side_effect = reads
                with self.assertRaises(error):
                    ExecutionProfiles.register_object_candidate(cursor, scope, **args)
                self.assertFalse(any("ar.register_execution_profile" in call.args[0]
                                     for call in cursor.execute.call_args_list))

    def test_candidate_reader_must_return_exact_reviewed_bytes(self):
        scope, manifest, location, baseline, args = self.retained_candidate()
        self.cursor.fetchall.return_value = [(manifest,)]
        self.cursor.fetchone.side_effect = [(baseline,), location]
        args["artifact_reader"].copy_verified.side_effect = lambda ref, dest, max_bytes: dest.write(b"changed")
        with self.assertRaisesRegex(PermissionError, "bytes do not match"):
            ExecutionProfiles.register_object_candidate(self.cursor, scope, **args)



    def test_successor_requires_separate_measured_parent_proof_and_only_drafts(self):
        from hashlib import sha256
        import json

        from research.experiments.workspace import ExperimentalWorkspace

        scope, parent, _, baseline, args = self.retained_candidate()
        old = ExperimentalWorkspace.verify_manifest(parent, expected_version=parent["version_sha256"])
        data = old.model_dump()
        data["files"][0]["content"] = "# revised candidate\npass\n"
        child = ExperimentalWorkspace.model_validate(data).manifest(parent_sha256=parent["version_sha256"])
        payload = json.dumps(child, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        checksum = sha256(payload).hexdigest()
        args["artifact_reader"].copy_verified.side_effect = lambda ref, dest, max_bytes: dest.write(payload)
        args["retained_version_sha256"] = child["version_sha256"]
        location = ("ar-artifacts", f"{scope.workspace_id}/{scope.project_id}/execution-manifests/{checksum}",
                    "exact-revised-version", checksum, len(payload))
        stored = {"profile": "draft-candidate", "revision": 1}
        self.cursor.fetchone.side_effect = [(baseline,), (True,), (child,), location, (baseline,), (stored,)]
        self.assertEqual(ExecutionProfiles.register_object_candidate(self.cursor, scope, successor=True, **args), stored)
        reads = [call.args for call in self.cursor.execute.call_args_list]
        _, pins = next(call for call in reads if call[0].startswith("SELECT ar.control_retained_successor_manifest"))
        self.assertEqual(pins[-4:], (args["retained_artifact_id"], args["baseline_profile"],
                                    args["baseline_revision"], args["baseline_contract_sha256"]))
        self.assertFalse(any("approve_execution_profile" in statement for statement, *_ in reads))
        self.cursor.fetchall.assert_not_called()

    def test_successor_unavailable_or_not_independently_evaluated_never_reads_storage(self):
        scope, _, _, baseline, args = self.retained_candidate()
        for readings in ([(baseline,), (False,)], [(baseline,), (True,), (None,)]):
            self.cursor.fetchone.side_effect = readings
            with self.assertRaises(PermissionError):
                ExecutionProfiles.register_object_candidate(self.cursor, scope, successor=True, **args)
        args["artifact_reader"].copy_verified.assert_not_called()
