"""Controlled Python provider tests use only fake SDK/runtime calls."""

import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from research.experiments.microsandbox_local import MicrosandboxLocal
from research.experiments.python_workspace import (
    PYTHON_ARGV, PYTHON_EXECUTABLE, PYTHON_PROFILE,
    build_python_workspace_packet, python_workspace_provenance, validate_python_image,
)
from research.experiments.sandbox import Output
from research.experiments.workspace import ExperimentalWorkspace


DIGEST = "sha256:" + "a" * 64
IMAGE_REF = "docker.io/library/python@" + DIGEST
FEATURES = b"2 4\n3 5\n"


class MissingImage(Exception):
    pass


def manifest(extra=None):
    files = [
        {"path": "main.py", "kind": "source", "content": "from helpers import classify\n# candidate content marker"},
        {"path": "helpers.py", "kind": "source", "content": "def classify():\n    return True"},
    ]
    if extra:
        files.append(extra)
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "main.py", "files": files, "metric": "Pass the comparison",
        "baseline": "Control version", "acceptance_criterion": "Exact matches", "representative_inputs": "Public rows",
    }).manifest()


class PythonWorkspacePacketTests(TestCase):
    def test_canonical_packet_and_provenance_are_reproducible(self):
        pinned = manifest()
        kwargs = dict(expected_version=pinned["version_sha256"], input_bytes=FEATURES)
        packet = build_python_workspace_packet(pinned, **kwargs)
        self.assertEqual(json.loads(packet)["feature_input"], FEATURES.decode("ascii"))
        self.assertEqual([path for path, _ in json.loads(packet)["files"]], ["helpers.py", "main.py"])
        proof = python_workspace_provenance(pinned, **kwargs)
        self.assertEqual(proof["profile"], PYTHON_PROFILE)
        self.assertEqual(proof["workspace_version_sha256"], pinned["version_sha256"])
        self.assertEqual(len(proof["launcher_sha256"]), 64)
        self.assertNotEqual(proof["packet_sha256"], proof["input_sha256"])

    def test_candidate_dependencies_config_and_noncanonical_input_fail_closed(self):
        pinned = manifest({"path": "requirements.txt", "kind": "dependencies", "content": "any"})
        with self.assertRaisesRegex(ValueError, "bounded inert"):
            build_python_workspace_packet(pinned, expected_version=pinned["version_sha256"], input_bytes=FEATURES)
        pinned = manifest()
        with self.assertRaisesRegex(ValueError, "pinned version"):
            build_python_workspace_packet(pinned, expected_version="f" * 64, input_bytes=FEATURES)
        with self.assertRaisesRegex(ValueError, "integer feature"):
            build_python_workspace_packet(pinned, expected_version=pinned["version_sha256"], input_bytes=b"wrong\n")

    def test_image_requires_unambiguous_immutable_reference(self):
        self.assertEqual(validate_python_image(IMAGE_REF), DIGEST)
        for invalid in ("python:latest", "docker.io/library/python:3.13", "file:C:/workspace", "python@"+DIGEST):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_python_image(invalid)


class PythonWorkspaceProviderTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.provider = MicrosandboxLocal.__new__(MicrosandboxLocal)
        self.provider._python_image_ref = IMAGE_REF
        self.provider._sdk = SimpleNamespace(
            Image=SimpleNamespace(
                get=AsyncMock(return_value=SimpleNamespace(os="linux", architecture="amd64", manifest_digest=DIGEST)),
                oci=Mock(return_value="docker-image"),
            ),
            ImageNotFoundError=MissingImage,
            Network=SimpleNamespace(none=Mock(return_value="no-network")),
            Sandbox=SimpleNamespace(create=AsyncMock(return_value="guest")),
        )
        self.provider.destroy = AsyncMock()
        self.provider._capture = AsyncMock(return_value=(0, Output.capture(b"1\n0\n"), Output.capture(b"")))
        self.manifest = manifest()
        self.attempt = uuid4()

    async def run_sample(self, **overrides):
        return await self.provider.run_python_workspace(self.attempt, **({
            "manifest": self.manifest, "expected_version": self.manifest["version_sha256"],
            "image_ref": IMAGE_REF, "input_bytes": FEATURES,
        } | overrides))

    async def test_fixed_argv_no_network_and_bounded_guest(self):
        result = await self.run_sample()
        self.provider._sdk.Image.get.assert_awaited_once_with(IMAGE_REF)
        self.provider._sdk.Image.oci.assert_called_once_with(IMAGE_REF, upper_size_mib=128)
        options = self.provider._sdk.Sandbox.create.await_args.kwargs
        self.assertEqual({k: options[k] for k in ("cpus", "memory", "network", "max_duration", "nested_virt", "ephemeral")},
                         dict(cpus=1, memory=256, network="no-network", max_duration=45, nested_virt=False, ephemeral=True))
        capture_call = self.provider._capture.await_args
        self.assertEqual(capture_call.args, ("guest", PYTHON_EXECUTABLE, list(PYTHON_ARGV)))
        self.assertNotIn("candidate content marker", " ".join(PYTHON_ARGV))
        self.assertIn(b"candidate content marker", capture_call.kwargs["stdin"])
        self.assertTrue(capture_call.kwargs["clean_env"])
        self.assertEqual(result.image_digest, DIGEST)
        self.assertEqual(json.loads(result.artifact.text)["profile"], PYTHON_PROFILE)
        self.provider.destroy.assert_awaited_once_with(self.attempt)

    async def test_unapproved_uncached_or_wrong_architecture_never_boots(self):
        with self.assertRaisesRegex(PermissionError, "operator-approved"):
            await self.run_sample(image_ref="docker.io/library/python@sha256:" + "b" * 64)
        self.provider._sdk.Image.get.side_effect = MissingImage
        with self.assertRaisesRegex(RuntimeError, "not ready"):
            await self.run_sample()
        self.provider._sdk.Image.get.side_effect = None
        self.provider._sdk.Image.get.return_value.architecture = "arm64"
        with self.assertRaisesRegex(RuntimeError, "not ready"):
            await self.run_sample()
        self.provider._sdk.Sandbox.create.assert_not_awaited()
        self.provider.destroy.assert_not_awaited()

    async def test_failed_command_still_destroys_guest(self):
        self.provider._capture.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            await self.run_sample()
        self.provider.destroy.assert_awaited_once_with(self.attempt)
