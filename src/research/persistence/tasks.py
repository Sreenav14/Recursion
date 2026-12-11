"""PostgreSQL persistence for registered specialist plans and findings."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING
from uuid import UUID

from ..agents.contracts import AgentSpec, ResearchScope, RetrievalEvidence, SpecialistFinding, TaskSpec
from ..agents.store import TaskUnavailable
from ..knowledge.durable_findings import enqueue_finding

if TYPE_CHECKING:
    from psycopg import Connection, Cursor


def _scope_ids(scope: ResearchScope) -> tuple[UUID, UUID, UUID]:
    return scope.workspace_id, scope.project_id, scope.campaign_id


def _spec_record(spec: AgentSpec) -> str:
    return json.dumps(spec.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))


def _evidence_record(task: TaskSpec) -> str:
    return task.retrieval_evidence.model_dump_json() if task.retrieval_evidence is not None else "null"


class PostgresResearchTasks:
    def __init__(
        self, connect: Callable[[], Connection], *, model_provider: str, prompt_version: str, policy_version: str,
        durable_draft: bool = False, cited_versions=None, control_version=None,
    ):
        self._connect = connect
        self._versions = model_provider, prompt_version, policy_version
        self._campaign_state = "draft" if durable_draft else "running"
        self._durable_draft = durable_draft
        self._cited_versions = cited_versions or {}
        self._control_version = control_version

    @contextmanager
    def _transaction(self, scope: ResearchScope) -> Iterator[Cursor]:
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(scope.workspace_id),))
            yield cursor

    @staticmethod
    def _load(cursor: Cursor, scope: ResearchScope, run_id: UUID) -> list[TaskSpec]:
        cursor.execute("""
            SELECT task.id, task.agent_id, agent.model_id, agent.validated_spec,
                   task.input_payload->'retrieval_evidence', task.parent_task_id
            FROM ar.tasks AS task
            JOIN ar.agents AS agent ON (agent.workspace_id, agent.project_id, agent.campaign_id, agent.id)
                = (task.workspace_id, task.project_id, task.campaign_id, task.agent_id)
            WHERE (task.workspace_id, task.project_id, task.campaign_id) = (%s, %s, %s)
                AND task.task_type = 'specialist' AND task.input_payload->>'run_id' = %s
            ORDER BY task.operation_key
        """, (*_scope_ids(scope), str(run_id)))
        return [TaskSpec(id=task_id, agent_id=agent_id, scope=scope, model_id=model_id,
                         spec=AgentSpec.model_validate(spec),
                         retrieval_evidence=RetrievalEvidence.model_validate(evidence) if evidence is not None else None,
                         parent_task_id=parent[0] if parent else None)
                for task_id, agent_id, model_id, spec, evidence, *parent in cursor.fetchall()]

    def load_tasks(self, scope: ResearchScope, run_id: UUID) -> list[TaskSpec]:
        with self._transaction(scope) as cursor:
            return self._load(cursor, scope, run_id)

    def register_tasks(self, scope: ResearchScope, run_id: UUID, tasks: list[TaskSpec]) -> None:
        if len(tasks) > 3 or any(task.scope != scope for task in tasks):
            raise ValueError("invalid specialist plan scope or size")
        if not tasks:
            return
        with self._transaction(scope) as cursor:
            lock = ":".join(map(str, (*_scope_ids(scope), run_id)))
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"research:{lock}",))
            existing = self._load(cursor, scope, run_id)
            if existing:
                if existing != tasks:
                    raise ValueError("research run already has a different accepted plan")
                return
            self._guard_draft(cursor, scope)
            cursor.execute("""
                SELECT id FROM ar.campaigns
                WHERE (workspace_id, project_id, id) = (%s, %s, %s) AND status = %s
            """, (*_scope_ids(scope), self._campaign_state))
            if cursor.fetchone() is None:
                raise TaskUnavailable("campaign cannot accept specialist tasks")
            provider, prompt_version, policy_version = self._versions
            for position, task in enumerate(tasks):
                spec = _spec_record(task.spec)
                parent_agent = None
                if task.parent_task_id is not None:
                    cursor.execute("""
                        SELECT agent_id FROM ar.tasks WHERE (workspace_id, project_id, campaign_id, id) = (%s, %s, %s, %s)
                            AND parent_task_id IS NULL AND status = 'succeeded'
                    """, (*_scope_ids(scope), task.parent_task_id))
                    parent = cursor.fetchone()
                    if not parent or not parent[0]:
                        raise TaskUnavailable("A follow-up requires a completed first-level parent.")
                    parent_agent = parent[0]
                cursor.execute("""
                    INSERT INTO ar.agents (
                        workspace_id, project_id, campaign_id, id, parent_agent_id, role, objective,
                        model_provider, model_id, model_profile, prompt_version, policy_version,
                        validated_spec, approved_grants, spec_sha256, delegation_depth, status
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, 'created')
                """, (*_scope_ids(scope), task.agent_id, parent_agent, task.spec.role, task.spec.objective,
                      provider, task.model_id, task.spec.model_profile, prompt_version, policy_version,
                      spec, json.dumps({"tool_names": task.spec.tool_names}), hashlib.sha256(spec.encode()).hexdigest(),
                      int(task.parent_task_id is not None)))
                cursor.execute("""
                    INSERT INTO ar.tasks (
                        workspace_id, project_id, campaign_id, id, agent_id, parent_task_id, task_type,
                        objective, input_payload, operation_key, status
                    ) VALUES (%s, %s, %s, %s, %s, %s, 'specialist', %s, %s::jsonb, %s, 'pending')
                """, (*_scope_ids(scope), task.id, task.agent_id, task.parent_task_id, task.spec.objective,
                      json.dumps({"run_id": str(run_id), "retrieval_evidence": json.loads(_evidence_record(task))}),
                      f"research:{run_id}:{position}"))
                if task.parent_task_id is not None:
                    cursor.execute("""
                        INSERT INTO ar.task_dependencies (workspace_id, project_id, campaign_id, task_id, depends_on_task_id)
                        SELECT workspace_id, project_id, campaign_id, %s, id FROM ar.tasks
                        WHERE (workspace_id, project_id, campaign_id, id) = (%s, %s, %s, %s)
                            AND status = 'succeeded' AND parent_task_id IS NULL
                    """, (task.id, *_scope_ids(scope), task.parent_task_id))
                    if cursor.rowcount != 1:
                        raise TaskUnavailable("A follow-up requires a completed first-level parent.")

    def _guard_draft(self, cursor, scope: ResearchScope) -> None:
        if self._control_version is None:
            return
        cursor.execute("SELECT ar.guard_draft_task_commit(%s, %s, %s, %s)", (*_scope_ids(scope), self._control_version))
        if cursor.fetchone() != (True,):
            raise TaskUnavailable("The draft no longer accepts this specialist work.")

    def claim_task(self, task: TaskSpec) -> SpecialistFinding | None:
        ids = (*_scope_ids(task.scope), task.id, task.agent_id)
        spec = _spec_record(task.spec)
        with self._transaction(task.scope) as cursor:
            self._guard_draft(cursor, task.scope)
            cursor.execute("""
                UPDATE ar.tasks AS task SET status = 'running', updated_at = clock_timestamp()
                FROM ar.agents AS agent, ar.campaigns AS campaign
                WHERE (task.workspace_id, task.project_id, task.campaign_id, task.id, task.agent_id) = (%s, %s, %s, %s, %s)
                    AND task.task_type = 'specialist' AND task.status = 'pending'
                    AND (agent.workspace_id, agent.project_id, agent.campaign_id, agent.id)
                        = (task.workspace_id, task.project_id, task.campaign_id, task.agent_id)
                    AND agent.model_id = %s AND agent.validated_spec = %s::jsonb
                    AND coalesce(task.input_payload->'retrieval_evidence', 'null'::jsonb) = %s::jsonb
                    AND (campaign.workspace_id, campaign.project_id, campaign.id)
                        = (task.workspace_id, task.project_id, task.campaign_id)
                    AND campaign.status = %s
                RETURNING task.id
            """, (*ids, task.model_id, spec, _evidence_record(task), self._campaign_state))
            if cursor.fetchone() is not None:
                cursor.execute("""
                    UPDATE ar.agents SET status = 'active'
                    WHERE (workspace_id, project_id, campaign_id, id) = (%s, %s, %s, %s) AND status = 'created'
                """, (*_scope_ids(task.scope), task.agent_id))
                if cursor.rowcount != 1:
                    raise TaskUnavailable("specialist agent was not available for an initial claim")
                return None
            cursor.execute("""
                SELECT task.result_summary, task.status FROM ar.tasks AS task
                JOIN ar.agents AS agent ON (agent.workspace_id, agent.project_id, agent.campaign_id, agent.id)
                    = (task.workspace_id, task.project_id, task.campaign_id, task.agent_id)
                WHERE (task.workspace_id, task.project_id, task.campaign_id, task.id, task.agent_id) = (%s, %s, %s, %s, %s)
                    AND task.task_type = 'specialist' AND (task.status = 'succeeded' OR (%s AND task.status = 'running'))
                    AND agent.model_id = %s AND agent.validated_spec = %s::jsonb
                    AND coalesce(task.input_payload->'retrieval_evidence', 'null'::jsonb) = %s::jsonb
            """, (*ids, self._durable_draft, task.model_id, spec, _evidence_record(task)))
            saved = cursor.fetchone()
            if saved is None:
                raise TaskUnavailable("specialist task cannot be claimed or needs reconciliation")
            if self._durable_draft and len(saved) > 1 and saved[1] == "running":
                return None  # The durable gateway receipt decides whether dispatch can be replayed.
            return SpecialistFinding.model_validate(saved[0])

    def complete_task(self, task: TaskSpec, finding: SpecialistFinding) -> None:
        with self._transaction(task.scope) as cursor:
            self._guard_draft(cursor, task.scope)
            cursor.execute("""
                UPDATE ar.tasks SET status = 'succeeded', result_summary = %s::jsonb, updated_at = clock_timestamp()
                WHERE (workspace_id, project_id, campaign_id, id, agent_id) = (%s, %s, %s, %s, %s)
                    AND task_type = 'specialist' AND status = 'running'
                    AND coalesce(input_payload->'retrieval_evidence', 'null'::jsonb) = %s::jsonb
            """, (finding.model_dump_json(), *_scope_ids(task.scope), task.id, task.agent_id,
                  _evidence_record(task)))
            if cursor.rowcount != 1:
                raise TaskUnavailable("specialist task no longer has a running claim")
            cursor.execute("""
                UPDATE ar.agents SET status = 'retired', retired_at = clock_timestamp()
                WHERE (workspace_id, project_id, campaign_id, id) = (%s, %s, %s, %s) AND status = 'active'
            """, (*_scope_ids(task.scope), task.agent_id))
            if cursor.rowcount != 1:
                raise TaskUnavailable("specialist agent no longer has an active claim")
            if self._durable_draft:
                cursor.execute("""
                    INSERT INTO ar.research_findings (workspace_id, project_id, campaign_id, id,
                        agent_id, kind, title, body, revision, status)
                    VALUES (%s, %s, %s, %s, %s, 'observation', %s, %s, 1, 'active')
                    ON CONFLICT DO NOTHING
                """, (*_scope_ids(task.scope), task.id, task.agent_id, task.spec.role, finding.summary))
                if self._cited_versions:
                    cursor.executemany("""
                        INSERT INTO ar.finding_sources (workspace_id, project_id, campaign_id, finding_id,
                            source_version_id, locator, excerpt_sha256)
                        VALUES (%s, %s, %s, %s, %s, 'whole-source', %s)
                    """, [(*_scope_ids(task.scope), task.id, version, digest)
                          for version, digest in sorted(self._cited_versions.items())])
                enqueue_finding(cursor, _scope_ids(task.scope), task.id)
