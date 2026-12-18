from contextlib import nullcontext
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from research.api.object_storage import ObjectRef
from research.evaluation.python_contract_proposal import PythonEvaluationProposal
from research.experiments.research_environment import MIB, ResearchResourceBudget
from research.experiments.runtime_catalog import RuntimeManifest
from research.experiments.workspace import ExperimentalWorkspace, WorkspaceFile
from research.kernel import Scope, fingerprint
from research.persistence.python_evaluation_packages import prepare_python_baseline
from research.persistence.python_baseline_publication import (
    publish_python_baseline, read_python_baseline_source, settle_python_baseline_package,
)


class PythonBaselinePreparationTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.plan_id, self.dataset_id, self.version, self.split = (uuid4() for _ in range(4))
        self.runtime = RuntimeManifest(
            image_ref="docker.io/library/python@sha256:" + "a" * 64, language="python", version="3.13.2",
            platform="linux/amd64", abi="cp313", adapter="research-python-v2", capabilities=("run",),
        )
        self.workspace = ExperimentalWorkspace(entrypoint="ref.py", files=[
            WorkspaceFile(path="ref.py", kind="source", content="# référence owner-provided"),
        ], metric="MAE", baseline="Comparator selected by research owner", acceptance_criterion="Lower MAE",
            representative_inputs="Only exact public feature object")
        self.manifest = self.workspace.manifest()
        self.receipt = {
            "bucket": "ar-sources", "version_id": "verified-v1", "sha256": "e" * 64, "size_bytes": 400,
            "schema_sha256": "f" * 64, "media_type": "application/json",
            "key": f"research-features/{self.scope.workspace_id}/{self.scope.project_id}/"
                   f"{self.dataset_id}/{self.version}/" + "e" * 64,
        }
        self.cursor = Mock()
        self.cursor.fetchone.side_effect = [(1,), (True,), (self.receipt,), (True,), (None,)]
        self.cursor.fetchall.return_value = [(self.split, "c" * 64)]
        self.transport = SimpleNamespace(
            scope=self.scope, expected_image_ref=self.runtime.image_ref,
            _transaction=Mock(return_value=nullcontext(self.cursor)),
        )
        approval = patch("research.persistence.python_evaluation_packages.RuntimeCatalog.approved",
                         return_value={self.runtime.digest: self.runtime})
        self.runtime_approval = approval.start()
        self.addCleanup(approval.stop)
        self.proposal = PythonEvaluationProposal.model_validate({
            "dataset": "development", "reference_baseline": "reference", "resource_profile": "bounded",
            "metric": "mae", "k": None, "minimum_improvement": 0.0, "workload": "Bounded comparator fixture",
            "runtime_request": dict(language="python", version="3.13.2", platform="linux/amd64", abi="cp313",
                                    capabilities=["run"]),
        })
        self.resources = ResearchResourceBudget(1,256*MIB,128*MIB,40,4,2,128*MIB,64,32,64*1024,
                                                4096,4096,0,0,0,4096,100,250,65536)

    def prepare(self, **kwargs):
        return prepare_python_baseline(**({
            "transport": self.transport, "plan_id": self.plan_id, "plan_sha256": "b" * 64,
            "selected_dataset": {"dataset_id": str(self.dataset_id), "version_id": str(self.version),
                                 "manifest_sha256": "d" * 64},
            "baseline_manifest": self.manifest, "baseline_version_sha256": self.manifest["version_sha256"],
            "baseline_manifest_sha256": fingerprint(self.manifest), "runtime_sha256": self.runtime.digest,
            "proposal": self.proposal, "resources": self.resources,
        } | kwargs))

    def test_separate_canonical_artifacts_and_exact_scoped_feature_receipt(self):
        prepared = self.prepare()
        self.assertEqual((prepared.scope, prepared.plan_id, prepared.development_split_id),
                         (self.scope, self.plan_id, self.split))
        manifest, environment = prepared.artifacts
        self.assertEqual((manifest.kind, environment.kind), ("execution_manifest", "execution_environment"))
        self.assertEqual(manifest.sha256, fingerprint(self.manifest))
        self.assertEqual(json.loads(manifest.body), self.manifest)
        self.assertEqual(environment.sha256, prepared.environment.environment_sha256)
        self.assertEqual(json.loads(environment.body) | {"environment_sha256": environment.sha256},
                         prepared.environment.provenance())
        for artifact in prepared.artifacts:
            self.assertEqual(sha256(artifact.body).hexdigest(), artifact.sha256)
        self.assertEqual(prepared.feature_object.version_id, self.receipt["version_id"])
        self.assertEqual(prepared.environment.datasets[0].content_sha256, self.receipt["sha256"])
        self.transport._transaction.assert_called_once_with(evaluating=True)
        sql = " ".join(c.args[0] for c in self.cursor.execute.call_args_list)
        self.assertIn("ar.pending_python_plan_reviews", sql)
        self.assertNotIn("vault.", sql)
        self.assertNotIn("INSERT", sql)

    def test_generated_reference_requires_exact_canonical_manifest_and_feature_pins(self):
        from research.evaluation.reference_manifests import PERSISTENCE, reference_manifest_from_pins
        from research.evaluation.research_metrics import ResearchMetricSpec

        reference = reference_manifest_from_pins(
            method=PERSISTENCE, feature_sha256=self.receipt["sha256"],
            training_sha256="1" * 64, metric=ResearchMetricSpec("mae"),
        )
        recipe = {
            "method": PERSISTENCE, "metric": "mae", "k": None, "period": None,
            "feature_sha256": reference.feature_sha256,
            "training_sha256": reference.training_sha256,
            "schema_sha256": self.receipt["schema_sha256"],
            "workspace_version_sha256": reference.workspace_version_sha256,
            "manifest_sha256": reference.manifest_sha256,
        }
        pins = {
            "baseline_manifest": json.loads(reference.manifest_bytes),
            "baseline_version_sha256": reference.workspace_version_sha256,
            "baseline_manifest_sha256": reference.manifest_sha256,
        }
        self.cursor.fetchone.side_effect = [(1,), (True,), (self.receipt,), (True,), (recipe,)]
        prepared = self.prepare(**pins)
        self.assertEqual(prepared.workspace_version_sha256, reference.workspace_version_sha256)
        self.assertEqual(prepared.artifacts[0].sha256, reference.manifest_sha256)
        for changed in ({"feature_sha256": "0" * 64}, {"schema_sha256": "0" * 64},
                        {"training_sha256": "0" * 64}, {"manifest_sha256": "0" * 64}):
            with self.subTest(changed=changed):
                self.cursor.fetchone.side_effect = [
                    (1,), (True,), (self.receipt,), (True,), (recipe | changed,),
                ]
                with self.assertRaises(PermissionError):
                    self.prepare(**pins)

    def test_legacy_reference_preparation_without_generated_reference_function(self):
        self.cursor.fetchone.side_effect = [(1,), (True,), (self.receipt,), (False,)]
        self.assertIsNotNone(self.prepare())

    def test_no_current_pending_plan_or_verified_import_receipt_never_prepares(self):
        for values in ((None,), ((1,), (False,)), ((1,), (True,), (None,))):
            with self.subTest(values=values):
                self.cursor.fetchone.side_effect = values
                self.assertIsNone(self.prepare())
        self.runtime_approval.assert_not_called()

    def test_foreign_feature_receipt_and_limits_fail_closed(self):
        self.cursor.fetchone.side_effect = [(1,), (True,), (self.receipt | {"key":
            self.receipt["key"].replace(str(self.scope.project_id), str(uuid4()))},)]
        with self.assertRaises(PermissionError):
            self.prepare()
        self.cursor.fetchone.side_effect = [(1,), (True,), (self.receipt,), (True,), (None,)]
        with self.assertRaises(ValueError):
            self.prepare(resources=replace(self.resources, max_dataset_bytes=399))

    def test_unapproved_runtime_or_incompatible_requested_version_not_substituted(self):
        self.assertIsNone(self.prepare(runtime_sha256="0" * 64))
        self.cursor.fetchone.side_effect = [(1,), (True,), (self.receipt,), (True,), (None,)]
        request = self.proposal.runtime_request.model_copy(update={"version": "9.0"})
        self.assertIsNone(self.prepare(proposal=self.proposal.model_copy(update={"runtime_request": request})))

    def test_unpinned_or_noncanonical_source_rejected_before_evaluator_queries(self):
        with self.assertRaises(ValueError):
            self.prepare(baseline_manifest_sha256="0" * 64)
        altered = self.manifest | {"runtime_override": "new"}
        with self.assertRaises(ValueError):
            self.prepare(baseline_manifest=altered, baseline_manifest_sha256=fingerprint(altered))
        self.transport._transaction.assert_not_called()

    def _publication(self, *, stages=("staging", "staging"), versions=(None, None)):
        self.prepared = self.prepare()
        self.handoff = sha256(":".join([self.prepared.plan_sha256,
                          *(a.sha256 for a in self.prepared.artifacts)]).encode("ascii")).hexdigest()
        self.ids = {entry.kind: str(uuid4()) for entry in self.prepared.artifacts}
        prefix = (f"{self.scope.workspace_id}/{self.scope.project_id}/execution-manifests/"
                  f"{self.plan_id}/baseline-v1/{self.handoff}/")
        self.reservations = [
            {"kind": entry.kind, "key": prefix + f"{entry.kind}/{entry.sha256}.json",
             "sha256": entry.sha256, "size_bytes": len(entry.body), "object_version": version, "state": stage}
            for entry, stage, version in zip(self.prepared.artifacts, stages, versions)
        ]
        self.cursor.fetchone.side_effect = [(True,), (self.reservations,), (True,), (True,), (self.ids,)]
        self.cursor.execute.reset_mock()
        self.storage = Mock()
        self.storage.put_stream.side_effect = ["asset-object-one", "asset-object-two"]
        payloads = {entry.sha256: entry.body for entry in self.prepared.artifacts}
        self.storage.copy_verified.side_effect = lambda ref, dest, max_bytes: dest.write(payloads[ref.sha256])

    def _publish(self, **kwargs):
        return publish_python_baseline(**({
            "transport": self.transport, "prepared": self.prepared,
            "manifest_store": self.storage,
        } | kwargs))

    def test_publisher_settles_only_after_both_exact_version_readbacks(self):
        self._publication()
        self.assertEqual(self._publish(), tuple(UUID(self.ids[a.kind]) for a in self.prepared.artifacts))
        self.assertEqual(self.storage.put_stream.call_count, 2)
        self.assertEqual(self.storage.copy_verified.call_count, 2)
        queries = self.cursor.execute.call_args_list
        self.assertIn("ar.reserve_python_baseline", queries[1].args[0])
        self.assertIn("ar.record_python_baseline_version", queries[2].args[0])
        self.assertIn("ar.record_python_baseline_version", queries[3].args[0])
        self.assertIn("ar.finish_python_baseline", queries[4].args[0])
        self.assertEqual(tuple(q.args[1][-1] for q in queries[2:4]), ("asset-object-one", "asset-object-two"))

    def test_known_versions_are_reverified_and_never_uploaded_again(self):
        self._publication(stages=("registered", "registered"), versions=("v1", "v2"))
        self.assertIsNotNone(self._publish())
        self.storage.put_stream.assert_not_called()
        self.assertEqual([call.args[0].version_id for call in self.storage.copy_verified.call_args_list], ["v1", "v2"])

    def test_foreign_key_or_unconfirmed_version_never_writes_either_payload(self):
        self._publication()
        row = self.reservations[1]
        key = row["key"]
        for bad in ({"key": key.replace(str(self.scope.project_id), str(uuid4()))},
                    {"state": "registered", "object_version": None}, {"size_bytes": True},
                    {"object_version": " null "}):
            with self.subTest(bad=bad):
                self.cursor.fetchone.side_effect = [(True,), ([self.reservations[0], row | bad],)]
                with self.assertRaises((PermissionError, ValueError)):
                    self._publish()
        self.storage.put_stream.assert_not_called()
        self.storage.copy_verified.assert_not_called()

    def test_missing_reservation_migration_or_review_writes_nothing(self):
        self._publication()
        for rows in ([(False,)], [(True,), (None,)]):
            self.cursor.fetchone.side_effect = rows
            self.assertIsNone(self._publish())
        self.storage.put_stream.assert_not_called()

    def test_bad_readback_or_denied_version_leaves_unsettled_stage(self):
        self._publication()
        self.storage.copy_verified.side_effect = lambda ref, dest, max_bytes: dest.write(b"other")
        with self.assertRaises(PermissionError):
            self._publish()
        self.assertEqual(self.cursor.execute.call_count, 2)
        self.assertEqual(self.storage.put_stream.call_count, 1)
        self._publication_retry_declined()

    def _publication_retry_declined(self):
        self.cursor.execute.reset_mock()
        self.cursor.fetchone.side_effect = [(True,), (self.reservations,), (False,)]
        self.storage.reset_mock()
        self.storage.put_stream.side_effect = ["known-object"]
        payloads = {entry.sha256: entry.body for entry in self.prepared.artifacts}
        self.storage.copy_verified.side_effect = lambda ref, dest, max_bytes: dest.write(payloads[ref.sha256])
        self.assertIsNone(self._publish())
        self.assertEqual(self.storage.put_stream.call_count, 1)
        self.assertNotIn("ar.finish_python_baseline", " ".join(q.args[0] for q in self.cursor.execute.call_args_list))

    def _read_source(self, raw, **kwargs):
        ref = ObjectRef("ar-artifacts",
                        f"{self.scope.workspace_id}/{self.scope.project_id}/manual/" + "4" * 64,
                        "selected-immutable-version", sha256(raw).hexdigest(), len(raw))
        self.source = Mock()
        self.source.copy_verified.side_effect = lambda _, stream, max_bytes: stream.write(raw)
        return read_python_baseline_source(**({
            "scope": self.scope, "ref": ref, "media_type": "application/json", "source_store": self.source,
        } | kwargs))

    def test_source_reader_uses_only_owner_pinned_canonical_bytes(self):
        raw = json.dumps(self.manifest, sort_keys=True, separators=(",", ":")).encode("ascii")
        self.assertEqual(self._read_source(raw), (self.manifest, self.manifest["version_sha256"]))
        self.source.copy_verified.assert_called_once()
        args, kwargs = self.source.copy_verified.call_args
        self.assertEqual((args[0].version_id, kwargs["max_bytes"]), ("selected-immutable-version", len(raw)))

    def test_reference_staging_uses_only_exact_versioned_dedicated_read(self):
        raw = json.dumps(self.manifest, sort_keys=True, separators=(",", ":")).encode("ascii")
        digest = sha256(raw).hexdigest()
        prefix = f"{self.scope.workspace_id}/{self.scope.project_id}/reference-workspaces/"
        ref = ObjectRef("ar-artifacts", prefix + digest, "immutable", digest, len(raw))
        dedicated = Mock()
        dedicated.copy_verified.side_effect = lambda _, stream, max_bytes: stream.write(raw)
        resolve = Mock(return_value=dedicated)
        self.assertEqual(self._read_source(raw, ref=ref, reference_source_reader=resolve),
                         (self.manifest, self.manifest["version_sha256"]))
        resolve.assert_called_once_with(self.scope)
        dedicated.copy_verified.assert_called_once()
        self.assertEqual(dedicated.copy_verified.call_args.args[0], ref)
        self.source.copy_verified.assert_not_called()

        with self.assertRaises(PermissionError):
            self._read_source(raw, ref=ref)
        self.source.copy_verified.assert_not_called()
        with self.assertRaises(PermissionError):
            self._read_source(raw, ref=ref, reference_source_reader=lambda _: None)
        self.source.copy_verified.assert_not_called()

        for key in (prefix + "0" * 64, prefix + digest + ".json",
                    f"{self.scope.workspace_id}/{uuid4()}/reference-workspaces/{digest}"):
            resolve.reset_mock()
            bad = ObjectRef("ar-artifacts", key, "immutable", digest, len(raw))
            with self.assertRaises(PermissionError):
                self._read_source(raw, ref=bad, reference_source_reader=resolve)
            resolve.assert_not_called()
            self.source.copy_verified.assert_not_called()

    def test_source_reader_rejects_pretty_json_raw_source_and_malformed_manifest(self):
        for raw in (json.dumps(self.manifest, indent=2).encode("ascii"), b"import math\n",
                    b'{"version_sha256":"duplicate","version_sha256":"value"}', b"{}"):
            with self.subTest(raw=raw[:32]), self.assertRaisesRegex(ValueError, "canonical Recursion"):
                self._read_source(raw)

    def test_source_reader_denies_cross_project_before_storage(self):
        ref = ObjectRef("ar-artifacts", f"{self.scope.workspace_id}/{uuid4()}/manual/" + "4" * 64,
                        "selected-immutable-version", "a" * 64, 2)
        with self.assertRaises(PermissionError):
            self._read_source(b"{}", ref=ref)
        self.source.copy_verified.assert_not_called()

    def test_source_reader_rejects_readback_without_exact_immutable_checksum(self):
        ref = ObjectRef("ar-artifacts", f"{self.scope.workspace_id}/{self.scope.project_id}/manual/" + "4" * 64,
                        "selected-immutable-version", "a" * 64, 2)
        with self.assertRaisesRegex(PermissionError, "no longer matches"):
            self._read_source(b"{}", ref=ref)

    def _settlement(self):
        self._publication(stages=("registered", "registered"), versions=("v1", "v2"))
        self.owner = uuid4()
        self.profile_ids = tuple(UUID(self.ids[a.kind]) for a in self.prepared.artifacts)
        selected = {"dataset_id": str(self.dataset_id), "version_id": str(self.version), "manifest_sha256": "d" * 64}
        self.review = (self.owner, 1, "Predict a numeric value using MAE", selected,
                       self.prepared.environment.provenance()["resources"])
        self.cursor.fetchone.side_effect = [
            (True,), (1,), self.review, (True,), (True,), ("v1",), ("v2",),
        ]

    def _settle(self):
        return settle_python_baseline_package(
            Mock(), prepared=self.prepared, artifacts=self.profile_ids, manifest_reader=self.storage,
        )

    def test_control_uses_current_owner_to_register_draft_pair_for_existing_package(self):
        self._settlement()
        module = "research.persistence.python_baseline_publication."

        def saved(_cursor, _identity):
            inserts = [c.args[1] for c in self.cursor.execute.call_args_list
                       if "INSERT INTO ar.python_evaluation_packages" in c.args[0]]
            return SimpleNamespace(package_sha256=inserts[0][4]) if inserts else None

        with (
            patch(module + "_transaction", return_value=nullcontext(self.cursor)) as tx,
            patch(module + "PythonEvaluationPackages._read", side_effect=saved),
            patch(module + "ExecutionProfiles.register", side_effect=lambda cursor, scope, profile:
                  profile.model_dump(mode="json") | {"contract_sha256": "8" * 64}) as register,
        ):
            self.assertIsNotNone(self._settle())
        self.assertFalse(tx.call_args.kwargs["evaluator"])
        profile = register.call_args.args[2]
        self.assertEqual((profile.workspace_manifest_id, profile.environment_id), self.profile_ids)
        self.assertEqual(profile.environment_sha256, self.prepared.environment.environment_sha256)
        self.assertEqual(profile.runtime_version, "0.8.4")
        self.assertEqual(profile.evaluator_version, "object-numeric-v1")
        self.assertEqual(self.storage.copy_verified.call_count, 2)
        self.storage.put_stream.assert_not_called()
        queries = self.cursor.execute.call_args_list
        self.assertEqual(queries[-2].args[1], (str(self.owner),))
        self.assertEqual(queries[-1].args[1][-1], self.owner)
        sql = " ".join(q.args[0] for q in queries)
        for forbidden in ("vault.", "approve_execution_profile", "finish_python_evaluation_package", "INSERT INTO ar.jobs"):
            self.assertNotIn(forbidden, sql)

    def test_stale_missing_resource_or_unsettled_pair_never_registers(self):
        self._settlement()
        module = "research.persistence.python_baseline_publication."
        for rows in ([(True,), (1,), None],
                     [(True,), (1,), (*self.review[:-1], None)],
                     [(True,), (1,), self.review, (True,), (True,), ("v1",), None]):
            with (
                self.subTest(rows=rows),
                patch(module + "_transaction", return_value=nullcontext(self.cursor)),
                patch(module + "ExecutionProfiles.register") as register,
            ):
                self.cursor.fetchone.side_effect = rows
                self.assertIsNone(self._settle())
            register.assert_not_called()
