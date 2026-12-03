"""Allow explicitly lexical knowledge generations without embedding metadata."""

from alembic import op

revision = "0040_lexical_knowledge"
down_revision = "0039_holdout_claims"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.search_builds ALTER COLUMN embedding_model DROP NOT NULL,
            ALTER COLUMN embedding_dimension DROP NOT NULL,
            ADD CONSTRAINT search_build_embedding_metadata CHECK ((embedding_model IS NULL) = (embedding_dimension IS NULL))
    """)


def downgrade():
    op.execute("""
        ALTER TABLE ar.search_builds DROP CONSTRAINT search_build_embedding_metadata,
            ALTER COLUMN embedding_model SET NOT NULL, ALTER COLUMN embedding_dimension SET NOT NULL
    """)
