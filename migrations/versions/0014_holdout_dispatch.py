"""Release holdout queries for sealed pairs after evaluator reservation."""

from alembic import op

revision = "0014_holdout_dispatch"
down_revision = "0013_ranking_inputs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION vault.pin_consumption_inputs() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND OLD.input_sha256 IS NULL AND NEW.input_sha256 IS NOT NULL
              AND (to_jsonb(OLD) - 'input_sha256') = (to_jsonb(NEW) - 'input_sha256') THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'holdout consumption is immutable';
        END;
        $$;
        REVOKE ALL ON FUNCTION vault.pin_consumption_inputs() FROM PUBLIC;
        DROP TRIGGER immutable_record ON vault.holdout_consumptions;
        CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON vault.holdout_consumptions
            FOR EACH ROW EXECUTE FUNCTION vault.pin_consumption_inputs();
        GRANT UPDATE (input_sha256) ON vault.holdout_consumptions TO ar_evaluator;

        CREATE FUNCTION ar.campaign_holdout_queries(w uuid, p uuid, c uuid)
        RETURNS TABLE(corpus_id uuid, question_count integer, bucket text, object_key text,
                      object_version text, sha256 text, size_bytes bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT d.corpus_version_id, s.query_count, obj.bucket, obj.object_key,
                   obj.object_version, obj.sha256::text, obj.size_bytes
            FROM ar.campaigns campaign
            JOIN ar.finalizations f ON (f.workspace_id, f.project_id, f.campaign_id) =
                (campaign.workspace_id, campaign.project_id, campaign.id)
            JOIN vault.holdout_consumptions reservation ON
                (reservation.workspace_id, reservation.project_id, reservation.campaign_id, reservation.finalization_id) =
                (f.workspace_id, f.project_id, f.campaign_id, f.id)
            JOIN ar.evaluation_protocols protocol ON (protocol.workspace_id, protocol.project_id, protocol.id) =
                (campaign.workspace_id, campaign.project_id, campaign.protocol_id)
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
                (protocol.workspace_id, protocol.project_id, protocol.dataset_version_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id, s.id) =
                (d.workspace_id, d.project_id, d.id, f.holdout_split_id)
            JOIN vault.split_objects obj ON (obj.workspace_id, obj.project_id, obj.split_id) =
                (s.workspace_id, s.project_id, s.id)
            WHERE (campaign.workspace_id, campaign.project_id, campaign.id) = (w, p, c)
                AND w = ar.workspace_context() AND campaign.status = 'finalizing'
                AND f.status IN ('sealed', 'running') AND d.status = 'frozen'
                AND f.baseline_experiment_id = campaign.baseline_experiment_id
                AND f.candidate_experiment_id = campaign.best_experiment_id
                AND s.split = 'holdout' AND obj.kind = 'queries'
        $$;
        REVOKE ALL ON FUNCTION ar.campaign_holdout_queries(uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.campaign_holdout_queries(uuid, uuid, uuid) TO ar_control;

        CREATE FUNCTION ar.recover_holdout_ranking_jobs(w uuid, p uuid)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            WITH expired AS (
                SELECT j.id FROM ar.jobs j WHERE (j.workspace_id, j.project_id) = (w, p)
                  AND w = ar.workspace_context() AND j.job_type = 'holdout_rank'
                  AND j.status = 'running' AND j.lease_until <= clock_timestamp()
                ORDER BY j.lease_until, j.id LIMIT 100 FOR UPDATE SKIP LOCKED
            )
            UPDATE ar.jobs j SET
                status = CASE WHEN j.attempt_count < j.max_attempts THEN 'queued' ELSE 'failed' END,
                lease_owner = NULL, lease_until = NULL, fencing_token = j.fencing_token + 1,
                last_error_code = 'lease_expired', updated_at = clock_timestamp()
            FROM expired WHERE (j.workspace_id, j.project_id, j.id) = (w, p, expired.id)
        $$;
        REVOKE ALL ON FUNCTION ar.recover_holdout_ranking_jobs(uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.recover_holdout_ranking_jobs(uuid, uuid) TO ar_control;

        CREATE FUNCTION ar.mark_holdout_unavailable(w uuid, p uuid, c uuid, finalization uuid)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            UPDATE ar.finalizations f SET status = 'inconclusive'
            WHERE (f.workspace_id, f.project_id, f.campaign_id, f.id) = (w, p, c, finalization)
                AND w = ar.workspace_context() AND f.status = 'sealed'
                AND NOT EXISTS (SELECT FROM vault.holdout_consumptions reservation
                    WHERE (reservation.workspace_id, reservation.project_id, reservation.campaign_id,
                           reservation.finalization_id) = (w, p, c, finalization))
        $$;
        REVOKE ALL ON FUNCTION ar.mark_holdout_unavailable(uuid, uuid, uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.mark_holdout_unavailable(uuid, uuid, uuid, uuid) TO ar_evaluator
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.mark_holdout_unavailable(uuid, uuid, uuid, uuid);
        DROP FUNCTION ar.recover_holdout_ranking_jobs(uuid, uuid);
        DROP FUNCTION ar.campaign_holdout_queries(uuid, uuid, uuid);
        REVOKE UPDATE (input_sha256) ON vault.holdout_consumptions FROM ar_evaluator;
        DROP TRIGGER immutable_record ON vault.holdout_consumptions;
        CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON vault.holdout_consumptions
            FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
        DROP FUNCTION vault.pin_consumption_inputs()
    """)
