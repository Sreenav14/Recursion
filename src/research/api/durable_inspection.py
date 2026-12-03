"""Read scoped campaign evidence without returning protected confirmation inputs."""

from .contracts import AttemptView, EvaluationView, ExperimentView, MetricView


_ACTIVITY = {
    "agents": "SELECT id, role, objective, model_profile, status FROM ar.agents",
    "tasks": "SELECT id, agent_id, objective, status, result_summary->>'summary' AS summary FROM ar.tasks",
    "findings": "SELECT id, agent_id, kind, title, body, status, created_at FROM ar.research_findings",
}


class PostgresInspection:
    def __init__(self, authorize):
        self._authorize = authorize

    @staticmethod
    def _exists(cursor, identity):
        cursor.execute("SELECT 1 FROM ar.campaigns WHERE (workspace_id, project_id, id) = (%s, %s, %s)", identity)
        return cursor.fetchone() is not None

    def activity(self, scope, who, campaign, kind, *, after=None, limit=51, status=None, agent_id=None):
        identity = scope.workspace_id, scope.project_id, campaign
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None or not self._exists(authorized[0], identity):
                return None
            cursor, _ = authorized
            task_filter = "AND agent_id = %s" if kind == "tasks" and agent_id is not None else ""
            cursor.execute(_ACTIVITY[kind] + """
                WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                    AND (%s::uuid IS NULL OR id >= %s) AND (%s::text IS NULL OR status = %s)
            """ + task_filter + " ORDER BY id LIMIT %s",
                           (*identity, after, after, status, status, *((agent_id,) if task_filter else ()), limit))
            names = [column.name for column in cursor.description]
            return [{name: str(value) if name in ("id", "agent_id") and value is not None else value
                     for name, value in zip(names, row, strict=True)} for row in cursor.fetchall()]

    def experiments(self, scope, who, campaign, experiment=None, *, after=None, limit=101,
                    status=None, kind=None):
        identity = scope.workspace_id, scope.project_id, campaign
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None or not self._exists(authorized[0], identity):
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT e.id, e.kind, e.configuration, a.id, a.status,
                    state.public_status
                FROM ar.experiments e
                LEFT JOIN LATERAL (
                    SELECT t.id, t.status FROM ar.experiment_attempts t
                    WHERE (t.workspace_id, t.project_id, t.campaign_id, t.experiment_id) =
                        (e.workspace_id, e.project_id, e.campaign_id, e.id) AND t.purpose = 'validation'
                    ORDER BY t.attempt_no DESC, t.id LIMIT 1
                ) a ON true
                LEFT JOIN ar.validation_claims scoring
                    ON (scoring.workspace_id, scoring.project_id, scoring.campaign_id, scoring.attempt_id) =
                       (e.workspace_id, e.project_id, e.campaign_id, a.id)
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN a.status = 'failed' OR scoring.status = 'failed' THEN 'failed' WHEN EXISTS (
                        SELECT FROM ar.evaluations score
                        WHERE (score.workspace_id, score.project_id, score.campaign_id, score.attempt_id) =
                              (e.workspace_id, e.project_id, e.campaign_id, a.id) AND score.stage = 'validation'
                    ) THEN 'succeeded' ELSE 'planned' END AS public_status
                ) state
                WHERE (e.workspace_id, e.project_id, e.campaign_id) = (%s, %s, %s)
                    AND (%s::uuid IS NULL OR e.id = %s) AND (%s::uuid IS NULL OR e.id >= %s)
                    AND (%s::text IS NULL OR e.kind = %s)
                    AND (%s::text IS NULL OR state.public_status = %s)
                ORDER BY e.id LIMIT %s
            """, (*identity, experiment, experiment, after, after, kind, kind, status, status, limit))
            experiments = cursor.fetchall()
            if not experiments:
                return []
            evaluations = self._evaluations(cursor, identity, [row[0] for row in experiments])
            return [
                ExperimentView(
                    id=ident, kind=kind, config=config,
                    latest_validation_attempt=AttemptView(id=attempt, purpose="validation", status=status)
                    if attempt else None,
                    status=public_status,
                    validation=evaluation,
                )
                for ident, kind, config, attempt, status, public_status in experiments
                for evaluation in [next((view for key, view in evaluations
                                         if ident == key and view.attempt_id == attempt and view.stage == "validation"), None)]
            ]

    @staticmethod
    def _evaluations(cursor, identity, experiments, *, after=None, limit=None):
        cursor.execute("""
            SELECT e.experiment_id, e.id, e.attempt_id, e.stage, e.evaluator_build, e.passed,
                e.constraint_results->'minimum_queries', e.constraint_results->'maximum_p95_query_ms',
                e.constraint_results->'maximum_query_error_rate', e.constraint_results->'maximum_query_provider_cost_micros',
                coalesce(jsonb_agg(jsonb_build_array(m.metric_name, m.value, m.unit, m.sample_count)
                    ORDER BY m.metric_name) FILTER (WHERE m.metric_name IS NOT NULL), '[]'::jsonb)
            FROM ar.evaluations e
            LEFT JOIN ar.metrics m ON (m.workspace_id, m.project_id, m.campaign_id, m.evaluation_id) =
                (e.workspace_id, e.project_id, e.campaign_id, e.id)
            WHERE (e.workspace_id, e.project_id, e.campaign_id) = (%s, %s, %s)
                AND e.experiment_id = ANY(%s::uuid[]) AND e.stage IN ('development', 'validation')
                AND (%s::uuid IS NULL OR e.id >= %s)
            GROUP BY e.experiment_id, e.id, e.attempt_id, e.stage, e.evaluator_build, e.passed, e.constraint_results
            ORDER BY e.id LIMIT %s
        """, (*identity, experiments, after, after, limit))
        return [(experiment, EvaluationView(id=ident, attempt_id=attempt, stage=stage, evaluator_build=build,
                                             passed=passed, minimum_query_result=minimum_query_result,
                                             p95_query_result=p95_query_result,
                                             query_error_result=query_error_result,
                                             query_provider_cost_result=query_provider_cost_result,
                                             metrics=[MetricView(name=name, value=value, unit=unit,
                                                                                 sample_count=count)
                                                                     for name, value, unit, count in metrics]))
                for experiment, ident, attempt, stage, build, passed, minimum_query_result,
                p95_query_result, query_error_result, query_provider_cost_result, metrics in cursor.fetchall()]

    def experiment_history(self, scope, who, campaign, experiment, *, attempts=False, after=None, limit=101):
        identity = scope.workspace_id, scope.project_id, campaign
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT 1 FROM ar.experiments WHERE (workspace_id, project_id, campaign_id, id) = (%s, %s, %s, %s)
            """, (*identity, experiment))
            if cursor.fetchone() is None:
                return None
            if not attempts:
                return [view for _, view in self._evaluations(cursor, identity, [experiment], after=after, limit=limit)]
            cursor.execute("""
                SELECT id, purpose, status FROM ar.experiment_attempts
                WHERE (workspace_id, project_id, campaign_id, experiment_id) = (%s, %s, %s, %s)
                    AND purpose IN ('development', 'validation') AND (%s::uuid IS NULL OR id >= %s)
                ORDER BY id LIMIT %s
            """, (*identity, experiment, after, after, limit))
            return [AttemptView(id=ident, purpose=purpose, status=status) for ident, purpose, status in cursor.fetchall()]
