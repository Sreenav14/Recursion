"""Allow the isolated benchmark importer to validate corpus document IDs."""

from alembic import op

revision = "0009_private_importer"
down_revision = "0008_gateway_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT SELECT (workspace_id, project_id, corpus_version_id, source_id) "
               "ON ar.corpus_documents TO ar_benchmark_importer")


def downgrade() -> None:
    op.execute("REVOKE SELECT (workspace_id, project_id, corpus_version_id, source_id) "
               "ON ar.corpus_documents FROM ar_benchmark_importer")
