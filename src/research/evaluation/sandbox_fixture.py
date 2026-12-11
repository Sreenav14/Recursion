"""Independently verify the built-in fixture's immutable execution receipt."""

from hashlib import sha256
import json

from ..api.object_storage import ObjectRef
from ..experiments.sandbox import Output, fixture_artifact_key
from ..kernel.research_contracts import SandboxReceipt
from .private_validation import evaluator_cursor


def verify_receipt(payload):
    receipt = SandboxReceipt.model_validate(payload)
    expected = (Output.capture(b"fixture stdout\n"), Output.capture(b"fixture stderr\n"),
                Output.capture(b"trusted fixture\n"))
    actual = (receipt.stdout, receipt.stderr, receipt.artifact)
    passed = receipt.exit_code == 0 and all(
        output.model_dump() == vars(known) for output, known in zip(actual, expected, strict=True)
    )
    digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    return passed, digest


def verify_attempt(connection, scope, plan, attempt, *, artifact_store=None):
    with evaluator_cursor(connection, scope) as cursor:
        identity = (scope.workspace_id, scope.project_id, plan, attempt)
        cursor.execute("""
            SELECT fence, receipt FROM ar.sandbox_fixture_attempts
            WHERE (workspace_id, project_id, plan_id, id) = (%s, %s, %s, %s) AND status = 'succeeded'
        """, identity)
        row = cursor.fetchone()
        if row is None:
            raise LookupError("No completed sandbox fixture receipt in the requested scope")
        fence, receipt = row
        passed, digest = verify_receipt(receipt)
        retained = SandboxReceipt.model_validate(receipt).retained_artifact
        if retained is not None:
            if artifact_store is None:
                raise ValueError("A retained fixture requires independent artifact access")
            artifact_store.verify(ObjectRef(
                "ar-artifacts", fixture_artifact_key(attempt, retained.sha256), retained.version_id,
                retained.sha256, retained.size_bytes,
            ))
            expected_size = 256 * 1024
            passed = passed and retained.size_bytes == expected_size and retained.sha256 == sha256(bytes(expected_size)).hexdigest()
        cursor.execute("""
            INSERT INTO ar.sandbox_fixture_verifications
                (workspace_id, project_id, plan_id, attempt_id, fence, receipt_sha256, evaluator_version, passed)
            VALUES (%s, %s, %s, %s, %s, %s, 'sandbox-fixture-v1', %s) ON CONFLICT (attempt_id) DO NOTHING
        """, (*identity, fence, digest, passed))
        cursor.execute("""
            SELECT fence, receipt_sha256, passed FROM ar.sandbox_fixture_verifications
            WHERE (workspace_id, project_id, plan_id, attempt_id) = (%s, %s, %s, %s)
        """, identity)
        if cursor.fetchone() != (fence, digest, passed):
            raise RuntimeError("Stored verification does not match the pinned receipt")
        return passed
