"""Pin the exact evaluation inputs on each holdout consumption."""

from alembic import op

revision = "0010_holdout_input"
down_revision = "0009_private_importer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE vault.holdout_consumptions ADD COLUMN input_sha256 ar.sha256")


def downgrade() -> None:
    op.execute("ALTER TABLE vault.holdout_consumptions DROP COLUMN input_sha256")
