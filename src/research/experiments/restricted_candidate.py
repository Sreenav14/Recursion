"""Explicitly approved dispatch for the restricted decision profile only."""

from dataclasses import dataclass
from hashlib import sha256
from copy import deepcopy
from uuid import UUID, uuid5

from ..kernel import Scope
from .restricted_decision import compile_guest_decision, decision_packet, restricted_workspace_source
from .sandbox import ExecutionReceipt
from .python_workspace import build_python_workspace_packet, validate_python_image


@dataclass(frozen=True)
class RestrictedCandidateApproval:
    """Pins supplied by a trusted caller, not derived from a proposed workspace."""

    scope: Scope
    plan_id: UUID
    evaluation_id: UUID
    baseline_version: str
    candidate_version: str
    feature_names: tuple[str, ...]
    input_sha256: str
    runtime_version: str
    image_digest: str
    execution_profile: str = "integer-decision-v1"

    def attempt_id(self, name: str) -> UUID:
        if name not in ("baseline", "candidate"):
            raise ValueError("Unknown comparison lane")
        key = f"{self.execution_profile}:{self.scope.workspace_id}:{self.scope.project_id}:{self.plan_id}:{name}"
        if self.execution_profile == "research-python-v2":
            digest = bytearray(sha256(self.evaluation_id.bytes + key.encode("utf-8")).digest()[:16])
            digest[6] = (digest[6] & 15) | 128
            digest[8] = (digest[8] & 63) | 128
            return UUID(bytes=bytes(digest))
        return uuid5(self.evaluation_id, key)


@dataclass(frozen=True)
class RestrictedCandidateReceipts:
    baseline: ExecutionReceipt
    candidate: ExecutionReceipt


async def dispatch_restricted_candidate(*, approval, baseline, candidate, rows, provider, is_active, python_image_ref=None):
    """Run two pinned workspaces with feature-only inputs under an explicit scope check.

    The caller must obtain a durable, fenced lease first. This function does not
    authorize a scope, claim a job, or persist a result itself.
    """
    if not is_active(approval):
        raise PermissionError("Comparison does not have an active approved lease")
    baseline, candidate, rows = deepcopy((baseline, candidate, rows))
    if approval.baseline_version == approval.candidate_version:
        raise ValueError("The candidate must be distinct from the baseline")
    packet = decision_packet(approval.feature_names, rows)
    if sha256(packet).hexdigest() != approval.input_sha256:
        raise ValueError("Inputs do not match the approved comparison")
    lanes = (
        ("baseline", baseline, approval.baseline_version),
        ("candidate", candidate, approval.candidate_version),
    )
    # Reject malformed or unapproved code in both lanes before creating any guest.
    profile = approval.execution_profile
    if profile == "python-decision-v1":
        if not python_image_ref or validate_python_image(python_image_ref) != approval.image_digest:
            raise ValueError("The approved Python environment is not configured")
        for _, manifest, version in lanes:
            build_python_workspace_packet(manifest, expected_version=version, input_bytes=packet)
    elif profile == "integer-decision-v1":
        for _, manifest, version in lanes:
            compile_guest_decision(restricted_workspace_source(manifest, expected_version=version),
                                   approval.feature_names)
    else:
        raise ValueError("Unknown execution profile")

    receipts = {}
    for name, manifest, version in lanes:
        if not is_active(approval):
            raise PermissionError("Comparison lease is no longer active")
        if profile == "python-decision-v1":
            receipt = await provider.run_python_workspace(
                approval.attempt_id(name), manifest=manifest, expected_version=version,
                image_ref=python_image_ref, input_bytes=packet,
            )
        else:
            receipt = await provider.run_restricted_workspace(
                approval.attempt_id(name), manifest=manifest, expected_version=version,
                feature_names=approval.feature_names, rows=deepcopy(rows),
            )
        if (receipt.runtime_version, receipt.image_digest) != (approval.runtime_version, approval.image_digest):
            raise ValueError("Receipt does not match the approved runtime or image")
        if receipt.exit_code or receipt.stderr.text:
            raise ValueError("Restricted guest did not finish cleanly")
        receipts[name] = receipt
    if not is_active(approval):
        raise PermissionError("Comparison lease is no longer active")
    return RestrictedCandidateReceipts(**receipts)
