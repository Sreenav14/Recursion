"""Separate evaluator vault objects from the ranker's released query objects."""

from alembic import op

revision = "0034_holdout_release"
down_revision = "0033_research_receipts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE vault.holdout_query_releases (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            finalization_id uuid NOT NULL,
            object_version text NOT NULL CHECK (btrim(object_version) <> '' AND object_version <> 'null'),
            sha256 ar.sha256 NOT NULL,
            size_bytes bigint NOT NULL CHECK (size_bytes BETWEEN 1 AND 2097152),
            PRIMARY KEY (workspace_id, project_id, campaign_id, finalization_id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id)
                REFERENCES vault.holdout_consumptions (workspace_id, project_id, campaign_id, finalization_id)
        );
        ALTER TABLE vault.holdout_query_releases ENABLE ROW LEVEL SECURITY;
        ALTER TABLE vault.holdout_query_releases FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON vault.holdout_query_releases
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT, INSERT ON vault.holdout_query_releases TO ar_evaluator;

        CREATE FUNCTION ar.released_holdout_queries(w uuid, p uuid, c uuid)
        RETURNS TABLE(corpus_id uuid, question_count integer, bucket text, object_key text,
                      object_version text, sha256 text, size_bytes bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT d.corpus_version_id, s.query_count, 'ar-holdout-queries'::text,
                   w::text || '/' || p::text || '/' || c::text || '/' || f.id::text || '/' || released.sha256 || '.json',
                   released.object_version, released.sha256::text, released.size_bytes
            FROM ar.campaigns campaign
            JOIN ar.finalizations f ON (f.workspace_id, f.project_id, f.campaign_id) =
                                       (campaign.workspace_id, campaign.project_id, campaign.id)
            JOIN vault.holdout_consumptions reservation ON
                (reservation.workspace_id, reservation.project_id, reservation.campaign_id, reservation.finalization_id) =
                (f.workspace_id, f.project_id, f.campaign_id, f.id)
            JOIN vault.holdout_query_releases released ON
                (released.workspace_id, released.project_id, released.campaign_id, released.finalization_id) =
                (f.workspace_id, f.project_id, f.campaign_id, f.id)
            JOIN ar.evaluation_protocols protocol ON (protocol.workspace_id, protocol.project_id, protocol.id) =
                (campaign.workspace_id, campaign.project_id, campaign.protocol_id)
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
                (protocol.workspace_id, protocol.project_id, protocol.dataset_version_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id, s.id) =
                (d.workspace_id, d.project_id, d.id, f.holdout_split_id)
            WHERE (campaign.workspace_id, campaign.project_id, campaign.id) = (w, p, c)
                AND w = ar.workspace_context() AND campaign.status = 'finalizing'
                AND f.status IN ('sealed', 'running') AND d.status = 'frozen'
                AND f.baseline_experiment_id = campaign.baseline_experiment_id
                AND f.candidate_experiment_id = campaign.best_experiment_id AND s.split = 'holdout'
        $$;
        REVOKE ALL ON FUNCTION ar.released_holdout_queries(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.released_holdout_queries(uuid, uuid, uuid) TO ar_control;
        REVOKE EXECUTE ON FUNCTION ar.campaign_holdout_queries(uuid, uuid, uuid) FROM ar_control;

        CREATE FUNCTION ar.mark_holdout_release_failed(w uuid, p uuid, c uuid, finalization uuid)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            UPDATE ar.finalizations f SET status = 'inconclusive'
            WHERE (f.workspace_id, f.project_id, f.campaign_id, f.id) = (w, p, c, finalization)
                AND w = ar.workspace_context() AND f.status = 'sealed'
                AND NOT EXISTS (SELECT FROM vault.holdout_query_releases r WHERE
                    (r.workspace_id, r.project_id, r.campaign_id, r.finalization_id) = (w, p, c, finalization))
        $$;
        REVOKE ALL ON FUNCTION ar.mark_holdout_release_failed(uuid, uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.mark_holdout_release_failed(uuid, uuid, uuid, uuid) TO ar_evaluator
    """)


def downgrade():
    op.execute("""
        GRANT EXECUTE ON FUNCTION ar.campaign_holdout_queries(uuid, uuid, uuid) TO ar_control;
        DROP FUNCTION ar.released_holdout_queries(uuid, uuid, uuid);
        DROP FUNCTION ar.mark_holdout_release_failed(uuid, uuid, uuid, uuid);
        DROP TABLE vault.holdout_query_releases
    """)
