"""Fence exact asset cleanup and check authoritative published references."""

from alembic import op

revision = "0052_staging_cleanup"
down_revision = "0051_research_cancel_fence"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.staged_assets DROP CONSTRAINT staged_assets_state_check,
            ADD COLUMN cleanup_token uuid,
            ADD CONSTRAINT staged_assets_state_check CHECK (state IN ('staging', 'registered', 'removed', 'deleting')),
            ADD CONSTRAINT staged_assets_cleanup_check CHECK ((state = 'deleting') = (cleanup_token IS NOT NULL));
        GRANT UPDATE (cleanup_token) ON ar.staged_assets TO ar_control, ar_evaluator, ar_benchmark_importer;

        CREATE FUNCTION ar.staged_asset_referenced(w uuid, p uuid, kind text, key text)
        RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF w IS NULL OR w IS DISTINCT FROM ar.workspace_context() THEN RETURN true; END IF;
            IF kind = 'ar-final-evidence' THEN
                IF NOT pg_has_role(session_user, 'ar_evaluator', 'MEMBER') THEN RETURN true; END IF;
                RETURN EXISTS (SELECT FROM vault.final_scores f
                    WHERE (f.workspace_id, f.project_id, f.private_object_key) = (w, p, key));
            ELSIF kind = 'ar-holdout-queries' THEN
                IF NOT pg_has_role(session_user, 'ar_evaluator', 'MEMBER') THEN RETURN true; END IF;
                RETURN EXISTS (SELECT FROM vault.holdout_query_releases r
                    WHERE (r.workspace_id, r.project_id) = (w, p)
                        AND w::text || '/' || p::text || '/' || r.campaign_id::text || '/' ||
                            r.finalization_id::text || '/' || r.sha256 || '.json' = key);
            ELSIF kind = 'ar-benchmarks' THEN
                IF NOT pg_has_role(session_user, 'ar_benchmark_importer', 'MEMBER') THEN RETURN true; END IF;
                RETURN EXISTS (SELECT FROM vault.split_objects o
                    WHERE (o.workspace_id, o.project_id, o.object_key) = (w, p, key));
            ELSIF kind = 'opensearch' THEN
                RETURN EXISTS (SELECT FROM ar.search_builds b WHERE (b.workspace_id, b.project_id, b.index_name) = (w, p, key));
            END IF;
            RETURN EXISTS (SELECT FROM ar.artifacts art WHERE
                (art.workspace_id, art.project_id, art.bucket, art.object_key) = (w, p, kind, key));
        END $$;
        REVOKE ALL ON FUNCTION ar.staged_asset_referenced(uuid, uuid, text, text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.staged_asset_referenced(uuid, uuid, text, text)
            TO ar_control, ar_evaluator, ar_benchmark_importer
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.staged_asset_referenced(uuid, uuid, text, text);
        ALTER TABLE ar.staged_assets DROP CONSTRAINT staged_assets_cleanup_check,
            DROP CONSTRAINT staged_assets_state_check,
            ADD CONSTRAINT staged_assets_state_check CHECK (state IN ('staging', 'registered', 'removed')),
            DROP COLUMN cleanup_token
    """)
