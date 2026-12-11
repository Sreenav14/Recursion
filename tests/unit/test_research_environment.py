"""Offline immutable environment provenance and admission bounds."""

from dataclasses import FrozenInstanceError, replace
from unittest import TestCase
from uuid import UUID, uuid4

from research.experiments.research_environment import (
    MIB, PROFILE, RESOURCE_POLICY, RESOURCE_PROFILE, DatasetHandle, ExecutionBudget,
    ObjectDatasetHandle, ResearchEnvironment, ResearchResourceBudget, WheelPin,
)


class ResearchEnvironmentTests(TestCase):
    def setUp(self):
        self.workspace, self.project = uuid4(), uuid4()
        self.image = "docker.io/library/python@sha256:" + "a" * 64
        self.library = WheelPin("dep-lib", "1.0", "dep_lib-1.0-py3-none-any.whl", "c" * 64)
        self.root = WheelPin("main", "2.0", "main-2.0-py3-none-any.whl", "b" * 64, ("dep-lib",))
        self.dataset = DatasetHandle(self.workspace, self.project, uuid4(), uuid4(), "d" * 64, "e" * 64, 128,
                                     "text/csv", "development_features")

    def make(self, **changes):
        return ResearchEnvironment(**({
            "workspace_id": self.workspace, "project_id": self.project, "image_ref": self.image,
            "wheel_roots": ("main",), "wheels": (self.root, self.library), "datasets": (self.dataset,),
        } | changes))

    def load(self, payload, expected):
        return ResearchEnvironment.verify_provenance(
            payload, expected_sha256=expected, workspace_id=self.workspace, project_id=self.project)

    def test_roundtrip_and_order_independent_canonical_provenance(self):
        env = self.make()
        same = self.make(wheels=(self.library, self.root))
        self.assertEqual(env, same)
        self.assertEqual(env.environment_sha256, same.environment_sha256)
        self.assertEqual(self.load(env.provenance(), env.environment_sha256), env)
        self.assertEqual(env.provenance()["network"], "none")
        self.assertEqual(env.provenance()["image_digest"], "sha256:" + "a" * 64)
        with self.assertRaises(FrozenInstanceError):
            env.image_ref = "override"

    def test_provenance_copy_and_tampering(self):
        env = self.make()
        data = env.provenance()
        data["wheels"][0]["sha256"] = "9" * 64
        self.assertNotEqual(data, env.provenance())
        with self.assertRaisesRegex(ValueError, "approved pin"):
            self.load(data, env.environment_sha256)
        data = env.provenance() | {"workspace_id": str(uuid4())}
        with self.assertRaisesRegex(PermissionError, "outside"):
            self.load(data, env.environment_sha256)
        data = env.provenance() | {"extra": True}
        with self.assertRaisesRegex(ValueError, "approved pin"):
            self.load(data, env.environment_sha256)

    def test_wheel_graph_must_be_closed_and_pinned(self):
        with self.assertRaisesRegex(ValueError, "Missing transitive"):
            self.make(wheels=(self.root,))
        with self.assertRaisesRegex(ValueError, "Duplicate wheel"):
            self.make(wheels=(self.root, self.library, self.library))
        with self.assertRaisesRegex(ValueError, "Unreferenced"):
            self.make(wheel_roots=("dep-lib",))
        with self.assertRaisesRegex(ValueError, "canonical wheel"):
            replace(self.library, filename="/tmp/dep_lib-1.0-py3-none-any.whl")
        with self.assertRaisesRegex(ValueError, "distribution and version"):
            replace(self.library, filename="dep_lib-2.0-py3-none-any.whl")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            replace(self.library, sha256="unverified")

    def test_dataset_scope_role_sizes_and_version_are_checked(self):
        wrong = replace(self.dataset, project_id=uuid4())
        with self.assertRaisesRegex(PermissionError, "outside"):
            self.make(datasets=(wrong,))
        with self.assertRaisesRegex(ValueError, "only have one pinned version"):
            self.make(datasets=(self.dataset, replace(self.dataset, version_id=uuid4())))
        with self.assertRaisesRegex(ValueError, "execution input budget"):
            self.make(resources=ExecutionBudget(max_input_bytes=127))
        with self.assertRaisesRegex(ValueError, "feature datasets"):
            replace(self.dataset, purpose="holdout_labels")

    def test_no_larger_provider_limit_or_mutable_alias(self):
        with self.assertRaisesRegex(ValueError, "native provider"):
            ExecutionBudget(wall_seconds=41)
        with self.assertRaisesRegex(ValueError, "native provider"):
            ExecutionBudget(processes=True)
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            ExecutionBudget(command_seconds=1)
        for image in ("docker.io/library/python:latest", "python@" + "a" * 64, "file:///python"):
            with self.subTest(image=image), self.assertRaisesRegex(ValueError, "digest-pinned"):
                self.make(image_ref=image)


    def capacity(self, **changes):
        return ResearchResourceBudget(**({
            "vcpus": 2, "memory_bytes": 512 * MIB, "overlay_bytes": 256 * MIB,
            "wall_seconds": 120, "command_seconds": 60, "cpu_seconds": 30,
            "address_space_bytes": 256 * MIB, "open_files": 64, "processes": 32,
            "max_file_bytes": 4 * MIB, "max_dataset_bytes": 8 * MIB, "max_prediction_bytes": 64 * 1024,
            "max_artifact_bytes": 4 * MIB, "max_artifacts": 1, "artifact_retention_seconds": 86_400,
            "max_log_bytes": 8192, "max_evaluation_samples": 512, "max_candidates_per_sample": 1000,
            "max_evaluation_bytes": 4 * MIB,
        } | changes))

    def object_dataset(self, *, byte_count=64 * 1024):
        return ObjectDatasetHandle(
            self.workspace, self.project, uuid4(), uuid4(), "d" * 64, "e" * 64,
            byte_count, "application/json", "development_features",
        )

    def load_capacity(self, data, expected):
        return ResearchEnvironment.verify_provenance(
            data, expected_sha256=expected, workspace_id=self.workspace, project_id=self.project,
            expected_profile=RESOURCE_PROFILE,
        )

    def test_legacy_sha_is_unchanged(self):
        known = ResearchEnvironment(
            UUID("00000000-0000-0000-0000-000000000001"), UUID("00000000-0000-0000-0000-000000000002"),
            self.image,
        )
        self.assertEqual(known.provenance()["profile"], PROFILE)
        self.assertNotIn("resource_policy", known.provenance())
        self.assertEqual(known.environment_sha256, "3c422f91115b085313fa99e90beac43d5b41046e4d8f9ce9ad2aa8c623bf4089")

    def test_large_object_pins_use_an_explicit_profile(self):
        data = self.object_dataset()
        env = self.make(resources=self.capacity(), datasets=(data,))
        self.assertEqual(env.profile, RESOURCE_PROFILE)
        self.assertEqual(env.provenance()["resource_policy"], RESOURCE_POLICY)
        self.assertEqual(env.provenance()["network"], "none")
        self.assertEqual(self.load_capacity(env.provenance(), env.environment_sha256), env)
        with self.assertRaisesRegex(ValueError, "approved pin"):
            self.load(env.provenance(), env.environment_sha256)
        self.assertNotIn("bucket", env.provenance()["datasets"][0])
        self.assertNotIn("path", env.provenance()["datasets"][0])

    def test_v2_caps_pin_independent_channels_and_scope(self):
        env = self.make(resources=self.capacity(), datasets=(self.object_dataset(),))
        for field in ("max_dataset_bytes", "max_prediction_bytes", "max_artifact_bytes", "max_log_bytes",
                      "artifact_retention_seconds", "max_evaluation_samples"):
            with self.subTest(field=field):
                data = env.provenance()
                data["resources"][field] -= 1
                with self.assertRaisesRegex(ValueError, "approved pin"):
                    self.load_capacity(data, env.environment_sha256)
        data = env.provenance() | {"resource_policy": "unknown"}
        with self.assertRaisesRegex(ValueError, "approved pin"):
            self.load_capacity(data, env.environment_sha256)
        wrong_scope = replace(env.datasets[0], project_id=uuid4())
        with self.assertRaisesRegex(PermissionError, "outside"):
            self.make(resources=self.capacity(), datasets=(wrong_scope,))
        with self.assertRaisesRegex(ValueError, "feature datasets"):
            replace(env.datasets[0], purpose="holdout_labels")
        with self.assertRaisesRegex(ValueError, "validated dataset"):
            self.make(datasets=env.datasets)
        with self.assertRaisesRegex(ValueError, "validated dataset"):
            self.make(resources=self.capacity())

    def test_v2_refuses_over_budget_or_inconsistent_channels(self):
        for caps in (
            {"vcpus": True}, {"vcpus": 3}, {"max_dataset_bytes": 17 * MIB}, {"max_prediction_bytes": 600 * 1024},
            {"max_evaluation_samples": 1001}, {"command_seconds": 121}, {"memory_bytes": 512 * MIB + 1},
            {"max_artifact_bytes": 0}, {"artifact_retention_seconds": 0}, {"max_artifacts": 0},
            {"max_file_bytes": 32 * 1024}, {"overlay_bytes": 8 * MIB}, {"wall_seconds": 59},
        ):
            with self.subTest(caps=caps), self.assertRaisesRegex(ValueError, "exceeds|inconsistent"):
                self.capacity(**caps)
        no_artifacts = self.capacity(
            max_artifacts=0, max_artifact_bytes=0, artifact_retention_seconds=0, max_log_bytes=0,
        )
        self.assertEqual(no_artifacts.max_artifacts, 0)
        with self.assertRaisesRegex(ValueError, "execution input budget"):
            self.make(resources=self.capacity(max_dataset_bytes=MIB), datasets=(self.object_dataset(byte_count=2*MIB),))
        with self.assertRaisesRegex(ValueError, "guest file size"):
            self.make(resources=self.capacity(), datasets=(self.object_dataset(byte_count=5*MIB),))
