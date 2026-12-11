"""Assemble bounded, selected public inputs for independent Python evaluation."""

from hashlib import sha256
import json

from .python_workspace import MAX_PYTHON_PACKET_BYTES, PYTHON_LAUNCHER
from .research_environment import PROFILE, ResearchEnvironment
from .workspace import ExperimentalWorkspace

RESEARCH_PYTHON_PROFILE = "research-python-v1"


def research_python_packet(manifest, *, expected_version, environment, approved_environment_sha256,
                           input_bytes, dataset_id, version_id, schema_sha256):
    if not isinstance(environment, ResearchEnvironment) or environment.environment_sha256 != approved_environment_sha256:
        raise ValueError("Research environment is not approved")
    if environment.profile != PROFILE:
        raise PermissionError("Object-backed resources require an explicitly capable runner")
    if type(input_bytes) is not bytes or not 1 <= len(input_bytes) <= environment.resources.max_input_bytes:
        raise ValueError("Research dataset exceeds the approved input budget")
    dataset = next((d for d in environment.datasets if (d.dataset_id,d.version_id)==(dataset_id,version_id)),None)
    if (len(environment.datasets) != 1 or dataset is None or dataset.media_type != "application/json"
            or dataset.schema_sha256 != schema_sha256 or dataset.byte_count != len(input_bytes)
            or sha256(input_bytes).hexdigest() != dataset.content_sha256):
        raise ValueError("Research dataset scope, version, size, schema, or digest did not match")
    try:
        public = json.loads(input_bytes.decode("ascii"))
        canonical = json.dumps(public, allow_nan=False, ensure_ascii=True, sort_keys=True,
                               separators=(",", ":")).encode("ascii")
    except (ValueError, RecursionError) as exc:
        raise ValueError("Research dataset must be bounded canonical public JSON") from exc
    if not isinstance(public, dict) or canonical != input_bytes:
        raise ValueError("Research dataset must be bounded canonical public JSON")
    workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=expected_version)
    # Files marked as test are pinned as inert analysis, never staged. Only scoped
    # externally approved datasets are delivered as stdin. No package or config files.
    files = []
    for path in sorted(workspace.files, key=lambda f: f.path):
        if path.kind == "test":
            continue
        if path.kind != "source" or not path.path.endswith(".py"):
            raise ValueError("Research execution stages only approved Python source and the pinned public dataset")
        files.append([path.path,path.content])
    packet = json.dumps({"entrypoint":workspace.entrypoint,"feature_input":canonical.decode("ascii"),"files":files},
                        ensure_ascii=False,sort_keys=True,separators=(",", ":")).encode("utf-8")
    if len(packet)>MAX_PYTHON_PACKET_BYTES:
        raise ValueError("Research Python packet exceeds the native transport budget")
    proof = {
        "profile": RESEARCH_PYTHON_PROFILE, "workspace_version_sha256": expected_version,
        "input_sha256": dataset.content_sha256, "input_schema_sha256":schema_sha256,
        "dataset_id":str(dataset_id), "dataset_version_id":str(version_id),
        "environment_sha256":approved_environment_sha256, "image_digest":environment.image_digest,
        "launcher_sha256":sha256(PYTHON_LAUNCHER.encode()).hexdigest(),
        "packet_sha256":sha256(packet).hexdigest(),
    }
    return packet, proof


def check_approved_research_launch(profile, *, manifest, environment, runtime_version):
    """Verify the narrow ar_execution startup envelope before opening any guest."""
    from ..kernel import fingerprint

    if not isinstance(profile, dict) or not isinstance(environment, ResearchEnvironment):
        raise PermissionError("Approved execution profile is required")
    if environment.profile != PROFILE:
        raise PermissionError("Legacy worker cannot launch object-backed research")
    if (not isinstance(profile.get("contract_sha256"), str) or len(profile["contract_sha256"]) != 64
            or profile.get("execution_adapter") != RESEARCH_PYTHON_PROFILE
            or profile.get("runtime_version") != runtime_version
            or profile.get("image_digest") != environment.image_digest
            or profile.get("environment_sha256") != environment.environment_sha256
            or profile.get("workspace_manifest_sha256") != fingerprint(manifest)):
        raise PermissionError("Approved research startup pins do not match")
    resources = environment.resources
    actual = (resources.wall_seconds, resources.memory_bytes, resources.overlay_bytes,
              resources.vcpus, resources.max_capture_bytes)
    mib = 1024**2
    approved = (profile.get("max_seconds"), (profile.get("max_memory_mib") or 0) * mib,
                (profile.get("max_disk_mib") or 0) * mib, profile.get("max_cpus"), profile.get("max_output_bytes"))
    if actual != approved:
        raise PermissionError("Research resource requirements differ from the approved profile")
    return profile["contract_sha256"]

