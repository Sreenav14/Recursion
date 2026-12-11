"""Offline durable publication and existing registration seam tests."""

from contextlib import contextmanager
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope
from research.persistence.execution_manifest_publisher import (
    ExecutionManifestPublisher, PublishedExecutionManifest, build_candidate_manifest_publisher,
    build_candidate_manifest_control_registrar,
)


MODULE = "research.persistence.execution_manifest_publisher"


class ExecutionManifestPublisherTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.artifact, self.plan = uuid4(), uuid4()
        self.manifest = ExperimentalWorkspace.model_validate({
            "entrypoint": "main.py",
            "files": [{"path": "main.py", "kind": "source", "content": "pass"}],
            "metric": "Regression", "baseline": "Registered reference", "acceptance_criterion": "Independent score",
            "representative_inputs": "Public features",
        }).manifest()
        self.digest = "a" * 64
        self.payload = json.dumps(self.manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        digest = sha256(self.payload).hexdigest()
        self.version = self.manifest["version_sha256"]
        self.reservation = {"artifact_id": str(self.artifact),
                            "key": f"{self.scope.workspace_id}/{self.scope.project_id}/execution-manifests/"
                                   f"{self.plan}/{self.version}/{digest}.json",
                            "sha256": digest, "size_bytes": len(self.payload), "object_version": None, "ready": False}
        self.cursor, self.store = Mock(), Mock()
        self.store.put_stream.return_value = "verified-version"
        self.store.copy_verified.side_effect = lambda _ref, sink, **kw: sink.write(self.payload)
        self.publisher = ExecutionManifestPublisher(lambda: None, self.scope, self.store)

    @contextmanager
    def tx(self, _connect, scope, *, evaluator):
        self.assertEqual(scope, self.scope)
        yield self.cursor

    def publish(self):
        with patch(MODULE + "._transaction", self.tx):
            return self.publisher.publish(plan_id=self.plan, plan_sha256=self.digest, manifest=self.manifest)

    def test_exact_bytes_are_verified_before_finalization(self):
        self.cursor.fetchone.side_effect = [(True,), (self.reservation,), (True,)]
        result = self.publish()
        self.assertIsInstance(result, PublishedExecutionManifest)
        self.assertEqual((result.artifact_id, result.version_sha256), (self.artifact, self.version))
        self.assertEqual(result.reference.version_id, "verified-version")
        self.assertEqual(self.cursor.execute.call_args_list[1].args[1][-1], self.payload)
        self.assertEqual(self.cursor.execute.call_args_list[-1].args[1][-2:], (self.artifact, "verified-version"))
        self.store.put_stream.assert_called_once()
        self.store.copy_verified.assert_called_once_with(result.reference, self.store.copy_verified.call_args.args[1],
                                                        max_bytes=len(self.payload))

    def test_replay_uses_old_exact_version_without_second_upload(self):
        prior = self.reservation | {"object_version": "stored-first-version", "ready": True}
        self.cursor.fetchone.side_effect = [(True,), (prior,), (True,)]
        result = self.publish()
        self.assertEqual(result.reference.version_id, "stored-first-version")
        self.store.put_stream.assert_not_called()
        self.store.copy_verified.assert_called_once()

    def test_declined_or_missing_reservation_has_no_storage_side_effect(self):
        self.cursor.fetchone.side_effect = [(False,)]
        self.assertIsNone(self.publish())
        self.cursor.fetchone.side_effect = [(True,), (None,)]
        self.assertIsNone(self.publish())
        self.store.put_stream.assert_not_called()

    def test_changed_key_or_readback_prevents_ready_metadata(self):
        self.cursor.fetchone.side_effect = [(True,), (self.reservation | {"key": "other/project"},)]
        with self.assertRaises(PermissionError):
            self.publish()
        self.store.put_stream.assert_not_called()
        self.cursor.reset_mock()
        self.cursor.fetchone.side_effect = [(True,), (self.reservation,)]
        self.store.copy_verified.side_effect = lambda ref, sink, **kw: sink.write(b"not the retained workspace")
        with self.assertRaises(PermissionError):
            self.publish()
        self.assertEqual(self.cursor.execute.call_count, 2)

    def test_authorization_lost_after_upload_does_not_claim_ready(self):
        self.cursor.fetchone.side_effect = [(True,), (self.reservation,), (False,)]
        self.assertIsNone(self.publish())
        self.store.copy_verified.assert_called_once()

    def test_publisher_adapter_fails_closed_if_enrollment_missing(self):
        self.assertIsNone(build_candidate_manifest_publisher(
            evaluator_connect=None, resolve_manifest_store=lambda _scope: self.store))
        publish = build_candidate_manifest_publisher(
            evaluator_connect=lambda: None, resolve_manifest_store=lambda _scope: None)
        self.assertIsNone(publish(self.scope, plan_id=self.plan, plan_sha256=self.digest,
                                  manifest=self.manifest))
        self.store.put_stream.assert_not_called()

    def test_control_adapter_sees_only_ready_exact_artifact_then_drafts(self):
        register = build_candidate_manifest_control_registrar(
            control_connect=lambda: None, resolve_manifest_reader=lambda _scope: self.store)
        baseline = ("approved-reference", 1, "b"*64)
        self.cursor.fetchone.side_effect = [(True,), (self.artifact,)]
        with (patch(MODULE + "._transaction", self.tx),
              patch(MODULE + ".ExecutionProfiles.register_object_candidate", return_value={"draft": True}) as draft):
            answer = register(self.scope, plan_id=self.plan, plan_sha256=self.digest,
                              version_sha256=self.version, baseline_profile=baseline)
        self.assertEqual(answer, {"draft": True})
        self.assertEqual(draft.call_args.kwargs["retained_artifact_id"], self.artifact)
        self.assertEqual(draft.call_args.kwargs["retained_version_sha256"], self.version)
        self.assertRegex(draft.call_args.kwargs["candidate_profile"], r"^candidate-[a-f0-9]{40}$")
        self.store.put_stream.assert_not_called()

    def test_unavailable_ready_artifact_does_not_draft(self):
        register = build_candidate_manifest_control_registrar(
            control_connect=lambda: None, resolve_manifest_reader=lambda _scope: self.store)
        self.cursor.fetchone.side_effect = [(True,), (None,)]
        with (patch(MODULE + "._transaction", self.tx),
              patch(MODULE + ".ExecutionProfiles.register_object_candidate") as draft):
            self.assertIsNone(register(self.scope, plan_id=self.plan, plan_sha256=self.digest,
                                       version_sha256=self.version, baseline_profile=("reference", 1, "b"*64)))
        draft.assert_not_called()
