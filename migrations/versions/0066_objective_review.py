"""Allow repository-free research plans to use the existing research lanes."""

from alembic import op

revision = "0066_objective_review"
down_revision = "0065_research_work_limits"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.research_runs DROP CONSTRAINT research_run_one_source,
            ADD COLUMN objective_review boolean NOT NULL DEFAULT false,
            ADD CONSTRAINT research_run_one_source CHECK (
                num_nonnulls(fixture_sha256, analysis_sha256) + objective_review::integer = 1
                AND (fixture_sha256 IS NOT NULL OR NOT confirmation_required)
            );
        GRANT INSERT (objective_review, stage_limit, work_deadline) ON ar.research_runs TO ar_control;
        ALTER TABLE ar.worker_health DROP CONSTRAINT worker_health_capability_check,
            ADD CONSTRAINT worker_health_capability_check CHECK (capability IN
                ('ranking', 'research', 'knowledge', 'evaluation', 'import', 'reports', 'objective_review'));
        ALTER POLICY control_knowledge_publish ON ar.search_builds
            WITH CHECK (purpose = 'knowledge' AND status = 'ready' AND corpus_version_id IS NOT NULL
                AND ((embedding_model IS NULL AND embedding_dimension IS NULL) OR embedding_dimension = 1536)
                AND document_count > 0 AND ready_at IS NOT NULL)
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_runs IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_runs NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.research_runs WHERE objective_review) THEN
                RAISE EXCEPTION 'retain objective reviews before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.research_runs FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.worker_health NO FORCE ROW LEVEL SECURITY;
        DELETE FROM ar.worker_health WHERE capability = 'objective_review';
        ALTER TABLE ar.worker_health FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.worker_health DROP CONSTRAINT worker_health_capability_check,
            ADD CONSTRAINT worker_health_capability_check CHECK (capability IN
                ('ranking', 'research', 'knowledge', 'evaluation', 'import', 'reports'));
        ALTER POLICY control_knowledge_publish ON ar.search_builds
            WITH CHECK (purpose = 'knowledge' AND status = 'ready' AND corpus_version_id IS NOT NULL
                AND embedding_dimension = 1536 AND document_count > 0 AND ready_at IS NOT NULL);
        ALTER TABLE ar.research_runs DROP CONSTRAINT research_run_one_source, DROP COLUMN objective_review,
            ADD CONSTRAINT research_run_one_source CHECK ((fixture_sha256 IS NULL) <> (analysis_sha256 IS NULL)
                AND (analysis_sha256 IS NULL OR NOT confirmation_required))
    """)
