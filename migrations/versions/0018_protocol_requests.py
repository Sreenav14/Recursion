"""Record replayable durable protocol creation."""

from alembic import op

revision = "0018_protocol_requests"
down_revision = "0017_browser_content"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.content_requests DROP CONSTRAINT content_requests_operation_check;
        ALTER TABLE ar.content_requests ADD CONSTRAINT content_requests_operation_check
            CHECK (operation IN ('upload', 'revision', 'corpus', 'protocol'))
    """)


def downgrade():
    op.execute("""
        ALTER TABLE ar.content_requests DROP CONSTRAINT content_requests_operation_check;
        ALTER TABLE ar.content_requests ADD CONSTRAINT content_requests_operation_check
            CHECK (operation IN ('upload', 'revision', 'corpus')) NOT VALID
    """)
