"""Align the legacy runtime definer's RLS with exact-project commissioning."""
from alembic import op

revision = "0112_exact_runtime_rls"
down_revision = "0111_exact_runtime_project"
branch_labels = None
depends_on = None

# Run as the existing table owner. No table, ACL or login ownership changes.
SQL = """
ALTER POLICY local_runtime_review_revision_read ON ar.runtime_revisions TO recursion_migrator
USING (workspace_id=ar.workspace_context() AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_revisions.runtime_sha256
      AND ((k.source_workspace_id,k.source_project_id)=(runtime_revisions.workspace_id,runtime_revisions.project_id)
           OR k.target_workspace_id=runtime_revisions.workspace_id
           OR (k.additional_workspace_id,k.additional_project_id)=(runtime_revisions.workspace_id,runtime_revisions.project_id))
));
ALTER POLICY local_runtime_review_revision_lock ON ar.runtime_revisions TO recursion_migrator
USING (workspace_id=ar.workspace_context() AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_revisions.runtime_sha256
      AND ((k.source_workspace_id,k.source_project_id)=(runtime_revisions.workspace_id,runtime_revisions.project_id)
           OR k.target_workspace_id=runtime_revisions.workspace_id
           OR (k.additional_workspace_id,k.additional_project_id)=(runtime_revisions.workspace_id,runtime_revisions.project_id))
)) WITH CHECK (false);
ALTER POLICY local_runtime_review_approval_read ON ar.runtime_approvals TO recursion_migrator
USING (workspace_id=ar.workspace_context() AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_approvals.runtime_sha256
      AND ((k.source_workspace_id,k.source_project_id)=(runtime_approvals.workspace_id,runtime_approvals.project_id)
           OR k.target_workspace_id=runtime_approvals.workspace_id
           OR (k.additional_workspace_id,k.additional_project_id)=(runtime_approvals.workspace_id,runtime_approvals.project_id))
));
ALTER POLICY local_runtime_review_revocation_read ON ar.runtime_revocations TO recursion_migrator
USING (workspace_id=ar.workspace_context() AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_revocations.runtime_sha256
      AND ((k.source_workspace_id,k.source_project_id)=(runtime_revocations.workspace_id,runtime_revocations.project_id)
           OR k.target_workspace_id=runtime_revocations.workspace_id
           OR (k.additional_workspace_id,k.additional_project_id)=(runtime_revocations.workspace_id,runtime_revocations.project_id))
));
ALTER POLICY local_runtime_review_approval_write ON ar.runtime_approvals TO recursion_migrator
WITH CHECK (workspace_id=ar.workspace_context() AND approved_by=session_user AND EXISTS (
    SELECT FROM ar.local_runtime_review_policy k WHERE k.runtime_sha256=runtime_approvals.runtime_sha256
      AND (k.target_workspace_id=runtime_approvals.workspace_id
           OR (k.additional_workspace_id,k.additional_project_id)=(runtime_approvals.workspace_id,runtime_approvals.project_id))
      AND k.approver=session_user
));
"""


def upgrade():
    op.execute(SQL)


def downgrade():
    raise RuntimeError("Runtime commissioning uses immutable approval history; restore the verified backup.")
