"""Reserve private holdouts before releasing their query references."""

import logging

from .private_validation import evaluator_cursor, frozen_inputs, read_frozen_inputs

logger = logging.getLogger(__name__)


def reserve_pending_holdouts(connection, s3, *, scope):
    ids = scope.workspace_id, scope.project_id
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("""
            SELECT c.id, f.id, s.id, d.corpus_version_id, s.split_sha256, s.query_count
            FROM ar.campaigns c
            JOIN ar.finalizations f ON (f.workspace_id, f.project_id, f.campaign_id) =
                                        (c.workspace_id, c.project_id, c.id)
            JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                                               (c.workspace_id, c.project_id, c.protocol_id)
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
                                           (p.workspace_id, p.project_id, p.dataset_version_id)
            JOIN ar.benchmark_splits s ON (s.workspace_id, s.project_id, s.dataset_version_id, s.id) =
                                           (d.workspace_id, d.project_id, d.id, f.holdout_split_id)
            WHERE (c.workspace_id, c.project_id) = (%s, %s)
                AND c.status = 'finalizing' AND f.status = 'sealed' AND s.split = 'holdout'
                AND d.status = 'frozen' AND p.constraints = '{}'::jsonb
                AND f.baseline_experiment_id = c.baseline_experiment_id
                AND f.candidate_experiment_id = c.best_experiment_id
                AND NOT EXISTS (SELECT FROM vault.holdout_consumptions r WHERE
                    (r.workspace_id, r.project_id, r.campaign_id, r.finalization_id) =
                    (f.workspace_id, f.project_id, f.campaign_id, f.id))
            ORDER BY c.updated_at, c.id
        """, ids)
        pending = cursor.fetchall()
    advanced = False
    for campaign, finalization, split, corpus, digest, count in pending:
        try:
            with evaluator_cursor(connection, scope) as cursor:
                ref, document_ids = frozen_inputs(cursor, scope, split, corpus, "holdout")
            benchmark = read_frozen_inputs(s3, ref, document_ids, digest, count)
            with evaluator_cursor(connection, scope) as cursor:
                cursor.execute("""
                    INSERT INTO vault.holdout_consumptions
                      (workspace_id, project_id, campaign_id, finalization_id, holdout_sha256)
                    SELECT f.workspace_id, f.project_id, f.campaign_id, f.id, %s
                    FROM ar.finalizations f JOIN ar.campaigns c
                      ON (c.workspace_id, c.project_id, c.id) = (f.workspace_id, f.project_id, f.campaign_id)
                    WHERE (f.workspace_id, f.project_id, f.campaign_id, f.id) = (%s, %s, %s, %s)
                      AND f.status = 'sealed' AND c.status = 'finalizing'
                    ON CONFLICT DO NOTHING RETURNING id
                """, (benchmark.exposure_digest, *ids, campaign, finalization))
                if cursor.fetchone() is None:
                    cursor.execute("SELECT ar.mark_holdout_unavailable(%s, %s, %s, %s)", (*ids, campaign, finalization))
        except ValueError:
            with evaluator_cursor(connection, scope) as cursor:
                cursor.execute("SELECT ar.mark_holdout_unavailable(%s, %s, %s, %s)", (*ids, campaign, finalization))
            advanced = True
        except Exception as error:
            logger.warning("Finalization %s reservation deferred (%s).", finalization, type(error).__name__)
        else:
            advanced = True
    return advanced
