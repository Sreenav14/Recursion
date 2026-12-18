"""Bind optional public evidence access to immutable Python plan authorization."""
from alembic import op

revision = "0110_python_public_consent"
down_revision = "0109_generated_references"
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TABLE ar.python_plan_authorizations ADD COLUMN public_hosts_sha256 ar.sha256")


def downgrade():
    op.execute("ALTER TABLE ar.python_plan_authorizations DROP COLUMN public_hosts_sha256")
