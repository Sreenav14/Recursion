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

    def experiments(self, scope, who, campaign, experiment=None, *, after=None, limit=101):
        identity = scope.workspace_id, scope.project_id, campaign
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None or not self._exists(authorized[0], identity):
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT e.id, e.kind, e.configuration, a.id, a.status
                FROM ar.experiments e
                LEFT JOIN LATERAL (
                    SELECT t.id, t.status FROM ar.experiment_attempts t
                    WHERE (t.workspace_id, t.project_id, t.campaign_id, t.experiment_id) =
                        (e.workspace_id, e.project_id, e.campaign_id, e.id) AND t.purpose = 'validation'
                    ORDER BY t.attempt_no DESC, t.id LIMIT 1
                ) a ON true
                WHERE (e.workspace_id, e.project_id, e.campaign_id) = (%s, %s, %s)
                    AND (%s::uuid IS NULL OR e.id = %s) AND (%s::uuid IS NULL OR e.id >= %s)
                ORDER BY e.id LIMIT %s
            """, (*identity, experiment, experiment, after, after, limit))
            experiments = cursor.fetchall()
            if not experiments:
                return []
            evaluations = self._evaluations(cursor, identity, [row[0] for row in experiments])
            return [
                ExperimentView(
                    id=ident, kind=kind, config=config,
                    latest_validation_attempt=AttemptView(id=attempt, purpose="validation", status=status)
                    if attempt else None,
                    status=("failed" if status == "failed" else "succeeded" if evaluation else "planned"),
                    validation=evaluation,
                )
                for ident, kind, config, attempt, status in experiments
                for evaluation in [next((view for key, view in evaluations
                                         if ident == key and view.attempt_id == attempt and view.stage == "validation"), None)]
            ]

    @staticmethod
    def _evaluations(cursor, identity, experiments):
        cursor.execute("""
            SELECT e.experiment_id, e.id, e.attempt_id, e.stage, e.evaluator_build, e.passed,
                coalesce(jsonb_agg(jsonb_build_array(m.metric_name, m.value, m.unit, m.sample_count)
                    ORDER BY m.metric_name) FILTER (WHERE m.metric_name IS NOT NULL), '[]'::jsonb)
            FROM ar.evaluations e
            LEFT JOIN ar.metrics m ON (m.workspace_id, m.project_id, m.campaign_id, m.evaluation_id) =
                (e.workspace_id, e.project_id, e.campaign_id, e.id)
            WHERE (e.workspace_id, e.project_id, e.campaign_id) = (%s, %s, %s)
                AND e.experiment_id = ANY(%s::uuid[]) AND e.stage IN ('development', 'validation')
            GROUP BY e.experiment_id, e.id, e.attempt_id, e.stage, e.evaluator_build, e.passed ORDER BY e.id
        """, (*identity, experiments))
        return [(experiment, EvaluationView(id=ident, attempt_id=attempt, stage=stage, evaluator_build=build,
                                             passed=passed, metrics=[MetricView(name=name, value=value, unit=unit,
                                                                                 sample_count=count)
                                                                     for name, value, unit, count in metrics]))
                for experiment, ident, attempt, stage, build, passed, metrics in cursor.fetchall()]

    def experiment_history(self, scope, who, campaign, experiment, *, attempts=False):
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
                return [view for _, view in self._evaluations(cursor, identity, [experiment])]
            cursor.execute("""
                SELECT id, purpose, status FROM ar.experiment_attempts
                WHERE (workspace_id, project_id, campaign_id, experiment_id) = (%s, %s, %s, %s)
                    AND purpose IN ('development', 'validation') ORDER BY id
            """, (*identity, experiment))
            return [AttemptView(id=ident, purpose=purpose, status=status) for ident, purpose, status in cursor.fetchall()]
