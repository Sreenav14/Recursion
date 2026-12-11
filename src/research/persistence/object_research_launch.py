"""Resolve an independently approved object-backed runner envelope.

This module does not grant a lease or enable object-backed queue admission.
An execution worker must supply a transaction under the existing runner role.
"""

import re

from ..experiments.research_environment import MIB, RESOURCE_PROFILE, ResearchEnvironment
from ..experiments.workspace import ExperimentalWorkspace
from ..kernel import fingerprint
from .execution_profiles import ExecutionProfiles

OBJECT_RESEARCH_ADAPTER = "research-python-v2"


def resolve_object_research_launch(cursor, scope, *, profile, revision, contract_sha256,
                                   manifest, version_sha256, environment_provenance, runtime_version):
    """Verify the active registry approval and exact workspace and resource pins."""
    pins = ExecutionProfiles.resolve_runner(cursor, scope, profile, revision)
    if (pins is None or not isinstance(contract_sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", contract_sha256)
            or (pins.get("profile"), pins.get("revision"), pins.get("contract_sha256"))
            != (profile, revision, contract_sha256)
            or pins.get("execution_adapter") != OBJECT_RESEARCH_ADAPTER
            or pins.get("runtime_version") != runtime_version
            or pins.get("workspace_manifest_sha256") != fingerprint(manifest)):
        raise PermissionError("An active exact independent object-profile approval is required")
    workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=version_sha256)
    environment = ResearchEnvironment.verify_provenance(
        environment_provenance, expected_sha256=pins["environment_sha256"],
        workspace_id=scope.workspace_id, project_id=scope.project_id, expected_profile=RESOURCE_PROFILE,
    )
    budget = environment.resources
    if (environment.image_digest != pins["image_digest"]
            or (budget.wall_seconds, budget.memory_bytes // MIB, budget.overlay_bytes // MIB,
                budget.vcpus, budget.max_prediction_bytes) != (pins["max_seconds"], pins["max_memory_mib"],
                pins["max_disk_mib"], pins["max_cpus"], pins["max_output_bytes"])):
        raise PermissionError("Active resource limits do not match the independently approved environment")
    return workspace, environment

