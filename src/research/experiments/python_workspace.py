"""Pinned, bounded input to the controlled Python microVM profile."""

from hashlib import sha256
import json
import re

from .workspace import ExperimentalWorkspace


PYTHON_PROFILE = "python-decision-v1"
PYTHON_EXECUTABLE = "/usr/local/bin/python3"
MAX_PYTHON_INPUT_BYTES = 4096
MAX_PYTHON_PACKET_BYTES = 64 * 1024
_IMAGE_REF = re.compile(
    r"[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]+)?/"
    r"(?:[a-z0-9]+(?:[._-][a-z0-9]+)*/)*[a-z0-9]+(?:[._-][a-z0-9]+)*"
    r"@(sha256:[a-f0-9]{64})"
)
# Fixed launcher from the host, not generated source. The SDK invokes this only
# in a fresh, networkless VM. Every workspace path is canonical-checked first.
PYTHON_LAUNCHER = f"""import io, json, os, pathlib, runpy, sys, tempfile
payload = sys.stdin.buffer.read({MAX_PYTHON_PACKET_BYTES + 1})
if len(payload) > {MAX_PYTHON_PACKET_BYTES}:
    raise ValueError("workspace packet too large")
work = json.loads(payload)
os.umask(0o077)
os.environ.clear()
root = pathlib.Path(tempfile.mkdtemp(prefix="recursion-workspace-", dir="/tmp"))
for relative, content in work["files"]:
    parts = relative.split("/")
    if not all(part and part not in (".", "..") and not part.startswith(".") for part in parts):
        raise ValueError("invalid workspace path")
    target = root.joinpath(*parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as output:
        output.write(content.encode("utf-8"))
entry = root.joinpath(*work["entrypoint"].split("/"))
with tempfile.TemporaryFile(mode="w+b", dir="/tmp") as feature_input:
    feature_input.write(work["feature_input"].encode("ascii"))
    feature_input.seek(0)
    os.dup2(feature_input.fileno(), 0, inheritable=False)
    sys.stdin = sys.__stdin__ = io.TextIOWrapper(io.FileIO(0, "r", closefd=False), encoding="ascii")
    sys.path.append(str(root))
    if entry.parent != root:
        sys.path.append(str(entry.parent))
    sys.argv = [str(entry)]
    os.chdir(root)
    runpy.run_path(str(entry), run_name="__main__")
"""
PYTHON_ARGV = ("-I", "-B", "-c", PYTHON_LAUNCHER)


def validate_python_image(image_ref: str) -> str:
    """Return the digest from a fully qualified, immutable OCI image reference."""
    match = _IMAGE_REF.fullmatch(image_ref) if isinstance(image_ref, str) and len(image_ref) <= 240 else None
    if match is None:
        raise ValueError("Controlled Python needs a fully qualified digest-pinned image")
    return match[1]


def build_python_workspace_packet(manifest: dict, *, expected_version: str, input_bytes: bytes) -> bytes:
    """Package canonical workspace text and bounded public features only."""
    if type(input_bytes) is not bytes or not 1 <= len(input_bytes) <= MAX_PYTHON_INPUT_BYTES:
        raise ValueError("Invalid Python development input length")
    try:
        features = input_bytes.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("Python development input must be ASCII feature bytes") from exc
    if not re.fullmatch(r"(?:-?[0-9]+(?: -?[0-9]+)*\n){1,200}", features):
        raise ValueError("Python development input must contain integer feature rows")
    workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=expected_version)
    staged = [file for file in workspace.files if file.kind != "test"]
    for file in staged:
        if not (
            file.kind == "source" and file.path.endswith(".py")
            or file.kind == "development_data" and file.path.endswith((".csv", ".json", ".txt"))
        ):
            raise ValueError("Controlled Python permits source and bounded inert development data only")
    packet = json.dumps(
        {"entrypoint": workspace.entrypoint, "feature_input": features,
         "files": [[file.path, file.content] for file in sorted(staged, key=lambda f: f.path)]},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    if len(packet) > MAX_PYTHON_PACKET_BYTES:
        raise ValueError("Controlled Python packet is too large")
    return packet


def python_workspace_provenance(manifest: dict, *, expected_version: str, input_bytes: bytes) -> dict:
    packet = build_python_workspace_packet(manifest, expected_version=expected_version, input_bytes=input_bytes)
    return {
        "profile": PYTHON_PROFILE,
        "workspace_version_sha256": expected_version,
        "input_sha256": sha256(input_bytes).hexdigest(),
        "launcher_sha256": sha256(PYTHON_LAUNCHER.encode()).hexdigest(),
        "packet_sha256": sha256(packet).hexdigest(),
    }
