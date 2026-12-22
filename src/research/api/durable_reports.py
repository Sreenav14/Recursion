"""Read completed PostgreSQL reports using persisted workspace membership."""

import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from uuid import NAMESPACE_URL, uuid4, uuid5

from ..campaigns.events import CampaignEvent
from ..campaigns.reporting import CampaignReport
from ..campaigns.state import ACTIVE_STATES, EVENT_TYPES, STATES, InvalidTransition
from ..experiments.local_word_vectors import SEMANTIC_PROTOCOL_PREFIX
from ..kernel import Problem, Scope, fingerprint
from ..kernel.research_contracts import (
    GlobalResearchSearchHit, GlobalResearchSearchResults, ResearchSearchHit, ResearchSearchResults,
)
from ..persistence.campaigns import PostgresCampaignCommands
from ..persistence.jobs import PostgresJobs
from ..persistence.research_intake import PostgresResearchIntake, require_current_plan
from ..persistence.research_runs import PostgresResearchRuns
from ..persistence.python_plan_review import PythonPlanReviews
from ..persistence.python_evaluation_packages import PythonEvaluationPackages
from ..persistence.worker_health import read_worker_health
from .auth import Principal
from .contracts import CampaignCreate, CampaignView, ProjectView, WorkspaceView
from .durable_admin import PostgresAdministration
from .durable_content import PostgresContentCatalog
from .durable_inspection import PostgresInspection
from .object_storage import ObjectRef

_CAMPAIGN_EVENTS = frozenset(EVENT_TYPES.values())
_PUBLIC_AUXILIARY_EVENTS = frozenset({"report.published", "budget.increase_requested", "budget.increase_decided"})
_OUTCOMES = ("verified_improvement", "no_verified_improvement", "inconclusive")


@dataclass(frozen=True)
class PublishedCampaign:
    report: CampaignReport
    object_ref: ObjectRef
    objective: str
    created_at: datetime
    event_sequence: int
    candidate_limit: int
    budget_limit_micros: int
    updated_at: datetime | None = None


class PostgresReportCatalog:
    def __init__(self, connect, *, semantic_profile=None, research_initiation_outbox=False, source_store=None):
        self._connect = connect
        self._semantic_profile = semantic_profile
        self.content = PostgresContentCatalog(self._authorized, semantic_profile=semantic_profile)
        self.administration = PostgresAdministration(self._authorized)
        self.inspection = PostgresInspection(self._authorized)
        self.research = PostgresResearchIntake(self._authorized, connect, source_store=source_store)
        self.python_plan_reviews = PythonPlanReviews(self.research._project)
        self.python_evaluation_packages = PythonEvaluationPackages(self.research._project)
        self.research_runs = PostgresResearchRuns(self.research._project, connect,
                                                 initiation_outbox=research_initiation_outbox)

    def workspaces(self, who, *, after=None, limit=None, removed=False):
        if not who.issuer:
            return []
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_identity")
            actor = self._actor(cursor, who)
            if actor is None:
                return []
            cursor.execute("SELECT set_config('app.user_id', %s, true)", (str(actor),))
            cursor.execute("""
                SELECT w.id, w.name, m.role FROM ar.workspaces w
                JOIN ar.memberships m ON m.workspace_id = w.id
                WHERE m.user_id = %s AND w.status = %s AND (%s = false OR m.role = 'owner')
                    AND (%s::uuid IS NULL OR w.id >= %s)
                ORDER BY w.id LIMIT %s
            """, (actor, "deleted" if removed else "active", removed, after, after, limit))
            return [(WorkspaceView(id=row[0], name=row[1], durable=True), row[2]) for row in cursor.fetchall()]

    def workspace_lifecycle(self, workspace_id, who, action):
        if not who.issuer:
            return False
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_identity")
            actor = self._actor(cursor, who)
            if actor is None:
                return False
            cursor.execute("SET LOCAL ROLE ar_control")
            cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(workspace_id),))
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"workspace-lifecycle:{workspace_id}",))
            cursor.execute("""
                SELECT w.status, m.role FROM ar.workspaces w
                JOIN ar.memberships m ON m.workspace_id = w.id
                WHERE (w.id, m.user_id) = (%s, %s) FOR UPDATE OF w FOR SHARE OF m
            """, (workspace_id, actor))
            row = cursor.fetchone()
            if row is None or row[0] not in ("active", "deleted"):
                return False
            if row[1] != "owner":
                raise Problem(403, "FORBIDDEN", "Forbidden", "Only a workspace owner can remove or restore it.")
            target = "deleted" if action == "remove" else "active"
            if row[0] == target:
                return True
            if target == "deleted":
                cursor.execute("""
                    SELECT EXISTS (SELECT FROM ar.jobs WHERE workspace_id = %s
                        AND status IN ('queued', 'running', 'reconciling')) OR EXISTS (
                        SELECT FROM ar.campaigns WHERE workspace_id = %s AND status = ANY(%s::text[])) OR EXISTS (
                        SELECT FROM ar.draft_research WHERE workspace_id = %s AND status IN ('running', 'paused')) OR EXISTS (
                        SELECT FROM ar.outbox_events WHERE workspace_id = %s AND status IN ('pending', 'publishing'))
                """, (workspace_id, workspace_id, sorted(ACTIVE_STATES), workspace_id, workspace_id))
                if cursor.fetchone() == (True,):
                    raise Problem(409, "WORKSPACE_HAS_ACTIVE_WORK", "Conflict", "Finish or cancel active work before removing the workspace.")
            cursor.execute("UPDATE ar.workspaces SET status = %s, updated_at = clock_timestamp() WHERE id = %s",
                           (target, workspace_id))
            return True

    @staticmethod
    def _actor(cursor, who):
        cursor.execute("""
            SELECT id FROM ar.users WHERE (issuer, subject) = (%s, %s) AND disabled_at IS NULL
        """, (who.issuer, who.subject))
        row = cursor.fetchone()
        return row[0] if row is not None else None

    def register_account(self, who):
        if not who.issuer:
            return
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_identity")
            cursor.execute("""
                INSERT INTO ar.users (issuer, subject, display_name) VALUES (%s, %s, %s)
                ON CONFLICT (issuer, subject) DO NOTHING
            """, (who.issuer, who.subject, who.display_name))

    def check_ready(self, *, include_research=False):
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            # These are fixed schema probes. Send them together to avoid a separate
            # round trip for each statement. Any server error still fails readiness.
            cursor.execute("""
                SET LOCAL ROLE ar_control;
                SELECT next_eligible_at, wait_reason, active_round_input_sha256, control_version FROM ar.draft_research LIMIT 0;
                SELECT digest_version FROM ar.research_call_results LIMIT 0;
                SELECT claim_token FROM ar.development_reviews LIMIT 0;
                SELECT fencing_token FROM ar.outbox_events LIMIT 0;
                SELECT status FROM ar.validation_claims LIMIT 0;
                SELECT result_key FROM ar.provider_quota_operations LIMIT 0;
                SELECT used_tokens FROM ar.embedding_account_receipts LIMIT 0;
                SELECT retry_parent FROM ar.embedding_operations LIMIT 0;
                SELECT dimension FROM ar.embedding_quota_windows LIMIT 0;
                SELECT context_sha256 FROM ar.research_tool_audit LIMIT 0;
                SELECT supersedes_plan_id FROM ar.research_intakes LIMIT 0;
                SELECT analysis_sha256, specialist_job_id, adaptive_job_id FROM ar.research_runs LIMIT 0;
                SELECT * FROM ar.confirmation_runtime_builds(NULL::uuid, NULL::uuid, NULL::uuid) LIMIT 0;
                SELECT capability FROM ar.worker_health LIMIT 0;
                SELECT state FROM ar.staged_assets LIMIT 0;
                SELECT ar.holdout_download_ready(NULL::uuid, NULL::uuid, NULL::uuid, NULL::uuid);
                SELECT ar.supports_retrieval_constraints('{}'::jsonb);
                SELECT * FROM ar.confirmation_report_evidence(NULL::uuid, NULL::uuid, NULL::uuid) LIMIT 0;
            """)
            if include_research:
                self.research_runs.check_schema_ready(cursor)

    def worker_capabilities(self, scope, who):
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("SELECT 1 FROM ar.projects WHERE (workspace_id, id) = (%s, %s)",
                           (scope.workspace_id, scope.project_id))
            return read_worker_health(cursor, scope) if cursor.fetchone() is not None else None

    def create_workspace(self, who, name, key):
        if not who.issuer:
            return None
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_identity")
            cursor.execute("""
                INSERT INTO ar.users (issuer, subject, display_name) VALUES (%s, %s, %s)
                ON CONFLICT (issuer, subject) DO NOTHING
            """, (who.issuer, who.subject, who.display_name))
            actor = self._actor(cursor, who)
            if actor is None:
                return None
            workspace_id = _creation_id("workspace", actor, key)
            cursor.execute("SET LOCAL ROLE ar_control")
            cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(workspace_id),))
            cursor.execute("""
                INSERT INTO ar.workspaces (id, name, status) VALUES (%s, %s, 'active')
                ON CONFLICT (id) DO NOTHING RETURNING id
            """, (workspace_id, name))
            if cursor.fetchone() is None:
                cursor.execute("""
                    SELECT w.name FROM ar.workspaces w JOIN ar.memberships m ON m.workspace_id = w.id
                    WHERE w.id = %s AND w.status = 'active' AND m.user_id = %s AND m.role = 'owner'
                """, (workspace_id, actor))
                if cursor.fetchone() != (name,):
                    raise ValueError("The idempotency key already belongs to another workspace request.")
            else:
                cursor.execute("""
                    INSERT INTO ar.memberships (workspace_id, user_id, role) VALUES (%s, %s, 'owner')
                """, (workspace_id, actor))
        return WorkspaceView(id=workspace_id, name=name, durable=True)

    def projects(self, workspace_id, who, *, after=None, limit=None, status=None):
        with self._authorized(workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT id, name, status FROM ar.projects
                WHERE workspace_id = %s AND status IN ('active', 'archived')
                    AND (%s::uuid IS NULL OR id >= %s) AND (%s::text IS NULL OR status = %s)
                ORDER BY id LIMIT %s
            """, (workspace_id, after, after, status, status, limit))
            return [ProjectView(id=row[0], workspace_id=workspace_id, name=row[1],
                                status=row[2], durable=True) for row in cursor.fetchall()]

    def search_research(self, workspace_id, who, query, limit):
        matches = self._research_search_rows(workspace_id, who, query, limit + 1)
        if matches is None:
            return None
        return ResearchSearchResults(items=[hit for _, hit in matches[:limit]], has_more=len(matches) > limit)

    def search_all_research(self, who, query, limit):
        matches = []
        for workspace, _ in self.workspaces(who):
            rows = self._research_search_rows(workspace.id, who, query, limit + 1)
            if rows is None:
                continue
            matches.extend((created_at, GlobalResearchSearchHit(
                **hit.model_dump(), workspace_id=workspace.id, workspace_name=workspace.name,
            )) for created_at, hit in rows)
            matches.sort(key=lambda item: (item[0], item[1].id, item[1].project_id, item[1].workspace_id), reverse=True)
            del matches[limit + 1:]
        return GlobalResearchSearchResults(items=[hit for _, hit in matches[:limit]], has_more=len(matches) > limit)

    def _research_search_rows(self, workspace_id, who, query, limit):
        with self._authorized(workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT i.id, p.id, p.name, i.plan->>'objective',
                       COALESCE((i.plan->>'revision')::bigint, 1), i.created_at
                FROM ar.research_intakes i
                JOIN ar.projects p ON (p.workspace_id, p.id) = (i.workspace_id, i.project_id)
                WHERE i.workspace_id = %s AND p.status IN ('active', 'archived')
                    AND (strpos(lower(i.plan->>'objective'), lower(%s)) > 0
                         OR strpos(lower(i.plan->>'title'), lower(%s)) > 0)
                ORDER BY i.created_at DESC, i.id DESC, p.id DESC
                LIMIT %s
            """, (workspace_id, query, query, limit))
            return [(created_at, ResearchSearchHit(id=plan_id, project_id=project_id, project_name=name,
                                                   objective=objective, revision=revision))
                    for plan_id, project_id, name, objective, revision, created_at in cursor.fetchall()]

    def create_project(self, workspace_id, who, name, key):
        with self._authorized(workspace_id, who, write=True) as authorized:
            if authorized is None:
                return None
            cursor, actor = authorized
            project_id = _creation_id("project", f"{workspace_id}:{actor}", key)
            cursor.execute("""
                INSERT INTO ar.projects (workspace_id, id, name, status) VALUES (%s, %s, %s, 'active')
                ON CONFLICT (workspace_id, id) DO NOTHING
            """, (workspace_id, project_id, name))
            cursor.execute("SELECT name, status FROM ar.projects WHERE (workspace_id, id) = (%s, %s)",
                           (workspace_id, project_id))
            row = cursor.fetchone()
            if row is None or row[0] != name or row[1] not in ("active", "archived"):
                raise ValueError("The idempotency key already belongs to another project request.")
            return ProjectView(id=project_id, workspace_id=workspace_id, name=name, status=row[1], durable=True)

    @contextmanager
    def _authorized(self, workspace_id, who, *, write=False):
        if not who.issuer:
            yield None
            return
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_identity")
            cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(workspace_id),))
            cursor.execute("""
                SELECT account.id, m.role FROM ar.memberships m
                JOIN ar.users account ON account.id = m.user_id
                JOIN ar.workspaces w ON w.id = m.workspace_id
                WHERE (m.workspace_id, account.issuer, account.subject) = (%s, %s, %s)
                    AND w.status = 'active' AND account.disabled_at IS NULL
                    AND m.role IN ('owner', 'developer', 'viewer')
            """, (workspace_id, who.issuer, who.subject))
            membership = cursor.fetchone()
            if membership is None or (write and membership[1] not in ("owner", "developer")):
                yield None
                return
            cursor.execute("SET LOCAL ROLE ar_control")
            if write:
                # Attach only a fixed operation label; do not collect SQL, parameters or blocker identity.
                phase = "workspace_lifecycle"
                try:
                    cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))",
                                   (f"workspace-lifecycle:{workspace_id}",))
                    phase = "membership"
                    cursor.execute("""
                        SELECT m.role FROM ar.memberships m JOIN ar.workspaces w ON w.id = m.workspace_id
                        WHERE (m.workspace_id, m.user_id) = (%s, %s) AND w.status = 'active' FOR SHARE OF m
                    """, (workspace_id, membership[0]))
                except Exception as exc:
                    if getattr(exc, "sqlstate", None) == "55P03":
                        exc.add_note("recursion.lock." + phase)
                    raise
                if cursor.fetchone() not in (("owner",), ("developer",)):
                    yield None
                    return
            yield cursor, membership[0]

    def knowledge_corpora(self, scope, who, *, after=None, limit=None):
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT c.id, c.name FROM ar.corpus_versions c
                JOIN ar.projects p ON (p.workspace_id, p.id) = (c.workspace_id, c.project_id)
                WHERE (c.workspace_id, c.project_id) = (%s, %s)
                    AND c.status = 'frozen' AND p.status IN ('active', 'archived')
                    AND (%s::uuid IS NULL OR c.id >= %s)
                ORDER BY CASE WHEN %s::int IS NULL THEN c.frozen_at END DESC NULLS LAST, c.id LIMIT %s
            """, (scope.workspace_id, scope.project_id, after, after, limit, limit))
            return [{"id": identity, "name": name} for identity, name in cursor.fetchall()]

    @staticmethod
    def _knowledge_job(cursor, scope, digest):
        cursor.execute("""
            SELECT id, status, last_error_code FROM ar.jobs
            WHERE (workspace_id, project_id) = (%s, %s)
                AND job_type = 'knowledge_index' AND payload->>'build_sha256' = %s
            ORDER BY created_at DESC, id DESC LIMIT 1
        """, (scope.workspace_id, scope.project_id, digest))
        return cursor.fetchone()

    def queue_knowledge_build(self, scope, who, corpus_id, index):
        with self._authorized(scope.workspace_id, who, write=True) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT c.manifest_sha256 FROM ar.corpus_versions c
                JOIN ar.projects p ON (p.workspace_id, p.id) = (c.workspace_id, c.project_id)
                WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
                    AND c.status = 'frozen' AND p.status = 'active' FOR SHARE OF p
            """, (scope.workspace_id, scope.project_id, corpus_id))
            row = cursor.fetchone()
            if row is None:
                return None
            digest = index.build_sha256(corpus_id, row[0])
            return self._queue_knowledge_job(cursor, scope, corpus_id, digest, index.settings)

    def _queue_knowledge_job(self, cursor, scope, corpus_id, digest, settings):
        key = f"knowledge:{scope.workspace_id}:{scope.project_id}:{digest}"
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
        ready = self._knowledge_build(cursor, scope, corpus_id, settings, digest)
        if ready:
            return {"status": "ready", "id": ready[0], "chunk_count": ready[1]}
        existing = self._knowledge_job(cursor, scope, digest)
        if existing and existing[1] in ("queued", "running", "reconciling"):
            return {"status": existing[1], "id": existing[0]}
        cursor.execute("""
            SELECT EXISTS (SELECT FROM ar.embedding_operations WHERE (workspace_id, project_id, build_sha256) =
                (%s, %s, %s) AND settled_tokens IS NULL)
        """, (scope.workspace_id, scope.project_id, digest))
        if cursor.fetchone() == (True,):
            raise Problem(409, "EMBEDDING_OUTCOME_UNCERTAIN", "Conflict",
                          "A previous embedding call needs reconciliation before this build can be retried.")
        job = PostgresJobs(self._connect, scope)._enqueue(
            cursor, f"{key}:{uuid4()}", "knowledge.index",
            {"corpus_version_id": str(corpus_id), "build_sha256": digest, "settings": settings})
        return {"status": "queued", "id": job.id}

    def knowledge_status(self, scope, who, corpus_id, index):
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT c.manifest_sha256 FROM ar.corpus_versions c
                JOIN ar.projects p ON (p.workspace_id, p.id) = (c.workspace_id, c.project_id)
                WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
                    AND c.status = 'frozen' AND p.status IN ('active', 'archived')
            """, (scope.workspace_id, scope.project_id, corpus_id))
            row = cursor.fetchone()
            if row is None:
                return None
            if index is None:
                return {"status": "unconfigured"}
            digest = index.build_sha256(corpus_id, row[0])
            ready = self._knowledge_build(cursor, scope, corpus_id, index.settings, digest)
            if ready:
                return {"status": "ready", "id": ready[0], "chunk_count": ready[1]}
            job = self._knowledge_job(cursor, scope, digest)
            if not job:
                return {"status": "unbuilt"}
            status = job[1] if job[1] in ("queued", "running", "reconciling") else "failed"
            return {"id": job[0], "status": status, "error_code": job[2]}

    def knowledge_usage(self, scope, who):
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT CASE WHEN build_sha256 IS NULL THEN 'search' ELSE 'indexing' END,
                    count(*) FILTER (WHERE settled_tokens IS NOT NULL), coalesce(sum(settled_tokens), 0),
                    coalesce(sum(settled_micros), 0),
                    count(*) FILTER (WHERE settled_tokens IS NULL),
                    coalesce(sum(reserved_micros) FILTER (WHERE settled_tokens IS NULL), 0)
                FROM ar.embedding_operations WHERE (workspace_id, project_id) = (%s, %s)
                GROUP BY 1 ORDER BY 1
            """, (scope.workspace_id, scope.project_id))
            return [{"operation": kind, "calls": calls, "tokens": str(tokens), "spent_micros": str(cost),
                     "unsettled_calls": open_calls, "reserved_micros": str(reserved)}
                    for kind, calls, tokens, cost, open_calls, reserved in cursor.fetchall()]

    @staticmethod
    def knowledge_inputs(cursor, scope, corpus_id):
        keys = scope.workspace_id, scope.project_id, corpus_id
        cursor.execute("""
            SELECT c.manifest_sha256 FROM ar.corpus_versions c
            JOIN ar.projects p ON (p.workspace_id, p.id) = (c.workspace_id, c.project_id)
            WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
                AND c.status = 'frozen' AND p.status = 'active'
        """, keys)
        corpus = cursor.fetchone()
        if corpus is None:
            return None
        cursor.execute("""
            SELECT d.source_id, d.source_version_id, s.name,
                a.bucket, a.object_key, a.object_version, a.sha256, a.size_bytes
            FROM ar.corpus_documents d
            JOIN ar.sources s ON (s.workspace_id, s.project_id, s.id) =
                (d.workspace_id, d.project_id, d.source_id) AND s.status IN ('active', 'archived')
            JOIN ar.source_versions v ON (v.workspace_id, v.project_id, v.id) =
                (d.workspace_id, d.project_id, d.source_version_id) AND v.status = 'ready'
            JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
                (v.workspace_id, v.project_id, v.parsed_artifact_id) AND a.status = 'ready'
            WHERE (d.workspace_id, d.project_id, d.corpus_version_id) = (%s, %s, %s)
            ORDER BY d.source_id
        """, keys)
        documents = cursor.fetchall()
        cursor.execute("""
            SELECT count(*) FROM ar.corpus_documents
            WHERE (workspace_id, project_id, corpus_version_id) = (%s, %s, %s)
        """, keys)
        return corpus[0], documents if cursor.fetchone() == (len(documents),) else []

    def knowledge_build(self, scope, who, corpus_id, settings, build_sha256=None):
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            return self._knowledge_build(authorized[0], scope, corpus_id, settings, build_sha256)

    @staticmethod
    def _knowledge_build(cursor, scope, corpus_id, settings, build_sha256=None):
        cursor.execute("""
            SELECT b.id, b.document_count FROM ar.search_builds b
            JOIN ar.corpus_versions c ON (c.workspace_id, c.project_id, c.id) =
                (b.workspace_id, b.project_id, b.corpus_version_id)
            JOIN ar.projects p ON (p.workspace_id, p.id) = (b.workspace_id, b.project_id)
            WHERE (b.workspace_id, b.project_id, b.corpus_version_id) = (%s, %s, %s)
                AND b.purpose = 'knowledge' AND b.status = 'ready'
                AND c.status = 'frozen' AND p.status IN ('active', 'archived')
                AND b.settings = %s::jsonb
                AND (%s::text IS NULL OR b.build_sha256 = %s)
                AND NOT EXISTS (
                    SELECT 1 FROM ar.corpus_documents d
                    JOIN ar.sources s ON (s.workspace_id, s.project_id, s.id) =
                        (d.workspace_id, d.project_id, d.source_id)
                    JOIN ar.source_versions v ON (v.workspace_id, v.project_id, v.id) =
                        (d.workspace_id, d.project_id, d.source_version_id)
                    LEFT JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
                        (v.workspace_id, v.project_id, v.parsed_artifact_id)
                    WHERE (d.workspace_id, d.project_id, d.corpus_version_id) =
                        (c.workspace_id, c.project_id, c.id)
                        AND (s.status NOT IN ('active', 'archived') OR v.status <> 'ready'
                             OR a.status IS DISTINCT FROM 'ready')
                )
            ORDER BY b.ready_at DESC, b.id LIMIT 1
        """, (scope.workspace_id, scope.project_id, corpus_id, json.dumps(settings),
              build_sha256, build_sha256))
        return cursor.fetchone()

    @staticmethod
    def publish_knowledge_build(cursor, scope, corpus_id, index, build_id, build_sha256, count):
        settings = index.settings
        cursor.execute("""
            INSERT INTO ar.search_builds
                (workspace_id, project_id, corpus_version_id, id, purpose, build_sha256,
                 index_name, mapping_version, embedding_model, embedding_dimension,
                 settings, status, document_count, ready_at)
            SELECT c.workspace_id, c.project_id, c.id, %s, 'knowledge', %s, %s, %s, %s, %s,
                %s::jsonb, 'ready', %s, now()
            FROM ar.corpus_versions c
            JOIN ar.projects p ON (p.workspace_id, p.id) = (c.workspace_id, c.project_id)
            WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
                AND c.status = 'frozen' AND p.status = 'active'
            ON CONFLICT (workspace_id, project_id, purpose, build_sha256) DO NOTHING
            RETURNING id
        """, (build_id, build_sha256, index.index_path(scope, build_id)[1:],
              settings["mapping_version"], settings["embedding_model"], settings["embedding_dimension"],
              json.dumps(settings), count, scope.workspace_id, scope.project_id, corpus_id))
        return cursor.fetchone()

    def project(self, scope, who):
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT name, status FROM ar.projects WHERE (workspace_id, id) = (%s, %s)
                    AND status IN ('active', 'archived')
            """, (scope.workspace_id, scope.project_id))
            row = cursor.fetchone()
        return ProjectView(id=scope.project_id, workspace_id=scope.workspace_id,
                           name=row[0], status=row[1], durable=True) if row is not None else None

    def patch_project(self, scope, who, body):
        identity = scope.workspace_id, scope.project_id
        with self._authorized(scope.workspace_id, who, write=True) as authorized:
            if authorized is None:
                return None
            cursor, actor = authorized
            if body.status is not None:
                cursor.execute("SELECT role FROM ar.memberships WHERE (workspace_id, user_id) = (%s, %s)",
                               (scope.workspace_id, actor))
                if cursor.fetchone() != ("owner",):
                    raise Problem(403, "FORBIDDEN", "Forbidden", "Only an owner can archive or restore a project.")
            cursor.execute("""
                SELECT name, status FROM ar.projects WHERE (workspace_id, id) = (%s, %s) FOR UPDATE
            """, identity)
            row = cursor.fetchone()
            if row is None or row[1] not in ("active", "archived"):
                return None
            name, status = row
            if body.name is not None and status != "active":
                raise Problem(409, "PROJECT_ARCHIVED", "Conflict", "The project is archived.")
            if body.status == "archived" and status == "active":
                cursor.execute("""
                    SELECT EXISTS (SELECT FROM ar.campaigns WHERE (workspace_id, project_id) = (%s, %s)
                        AND status = ANY(%s::text[])) OR EXISTS (
                        SELECT FROM ar.draft_research WHERE (workspace_id, project_id) = (%s, %s)
                            AND status IN ('running', 'paused')) OR EXISTS (
                        SELECT FROM ar.jobs WHERE (workspace_id, project_id) = (%s, %s)
                            AND status IN ('queued', 'running', 'reconciling'))
                """, (*identity, sorted(ACTIVE_STATES), *identity, *identity))
                if cursor.fetchone() == (True,):
                    raise Problem(409, "PROJECT_HAS_ACTIVE_CAMPAIGNS", "Conflict",
                                  "Finish or stop active work before archiving the project.")
            name, status = body.name or name, body.status or status
            cursor.execute("""
                UPDATE ar.projects SET name = %s, status = %s, updated_at = clock_timestamp()
                WHERE (workspace_id, id) = (%s, %s)
            """, (name, status, *identity))
            return ProjectView(id=scope.project_id, workspace_id=scope.workspace_id,
                               name=name, status=status, durable=True)

    def protocols(self, scope, who):
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT p.id, p.name, p.minimum_gain, p.operator_version
                FROM ar.evaluation_protocols p JOIN ar.dataset_versions d
                    ON (p.workspace_id, p.project_id, p.dataset_version_id) = (d.workspace_id, d.project_id, d.id)
                WHERE (p.workspace_id, p.project_id) = (%s, %s) AND d.status = 'frozen'
                    AND p.primary_metric = 'recall_at_10' AND p.direction = 'maximize' AND p.reporting_cutoff = 10
                    AND ar.supports_retrieval_constraints(p.constraints)
                ORDER BY p.name, p.id
            """, (scope.workspace_id, scope.project_id))
            return [{"id": str(row[0]), "name": row[1], "minimum_gain": float(row[2]),
                     "retrieval_operator": "semantic" if row[3].startswith(SEMANTIC_PROTOCOL_PREFIX) else "bm25",
                     "available": not row[3].startswith(SEMANTIC_PROTOCOL_PREFIX) or row[3] == self._semantic_profile}
                    for row in cursor.fetchall()]

    def campaigns(self, scope, who, campaign_id=None, *, after=None, limit=None, status=None):
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            return self._campaigns(authorized[0], scope, campaign_id, after=after, limit=limit, status=status)

    def development_reviews(self, scope, who, campaign_id, *, queue=False):
        identity = scope.workspace_id, scope.project_id, campaign_id
        with self._authorized(scope.workspace_id, who, write=queue) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            if queue:
                cursor.execute("""
                    SELECT 1 FROM ar.projects WHERE (workspace_id, id) = (%s, %s)
                        AND status = 'active' FOR SHARE
                """, identity[:2])
                if cursor.fetchone() is None:
                    return None
            cursor.execute("""
                SELECT status, row_version FROM ar.campaigns
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """ + (" FOR UPDATE" if queue else ""), identity)
            campaign = cursor.fetchone()
            if campaign is None:
                return None
            if queue:
                if campaign[0] != "draft":
                    raise Problem(409, "CAMPAIGN_STATE_CONFLICT", "Conflict", "Development review requires a draft.")
                cursor.execute("""
                    INSERT INTO ar.development_reviews (workspace_id, project_id, campaign_id, revision, status)
                    VALUES (%s, %s, %s, %s, 'queued') ON CONFLICT DO NOTHING
                """, (*identity, campaign[1]))
            cursor.execute("""
                SELECT id, revision, status, result FROM ar.development_reviews
                WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                ORDER BY revision DESC LIMIT 20
            """, identity)
            return [{"id": identity, "revision": str(revision), "status": status, "result": result}
                    for identity, revision, status, result in cursor.fetchall()]

    def draft_research(self, scope, who, campaign_id, *, rounds=None, action=None, key=None, expected_revision=None):
        identity = scope.workspace_id, scope.project_id, campaign_id
        write = rounds is not None or action is not None
        with self._authorized(scope.workspace_id, who, write=write) as authorized:
            if authorized is None:
                return None
            cursor, actor = authorized
            if write:
                cursor.execute("""
                    SELECT 1 FROM ar.projects WHERE (workspace_id, id) = (%s, %s)
                        AND status = 'active' FOR SHARE
                """, identity[:2])
                if cursor.fetchone() is None:
                    return None
            cursor.execute("""
                SELECT status FROM ar.campaigns WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """ + (" FOR UPDATE" if write else ""), identity)
            campaign = cursor.fetchone()
            if campaign is None:
                return None
            if action is not None:
                receipt_key = (*identity, actor, f"research_{action}", key)
                cursor.execute("""
                    SELECT snapshot FROM ar.campaign_control_requests
                    WHERE (workspace_id, project_id, campaign_id, actor_id, command, request_key) =
                        (%s, %s, %s, %s, %s, %s)
                """, receipt_key)
                receipt = cursor.fetchone()
                if receipt is not None:
                    return receipt[0]
                if expected_revision is None:
                    raise Problem(428, "PRECONDITION_REQUIRED", "Precondition Required",
                                  "Research commands require an If-Match header.")
                if campaign[0] != "draft":
                    raise Problem(409, "CAMPAIGN_STATE_CONFLICT", "Conflict", "Research requires a campaign draft.")
                cursor.execute("""
                    SELECT control_version FROM ar.draft_research
                    WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                    FOR UPDATE
                """, identity)
                if cursor.fetchone() != (expected_revision,):
                    raise Problem(412, "ETAG_MISMATCH", "Precondition Failed", "The research control version changed.")
                allowed, target = {
                    "pause": (["running"], "paused"), "resume": (["paused"], "running"),
                    "cancel": (["running", "paused"], "cancelled"),
                }[action]
                cursor.execute("""
                    UPDATE ar.draft_research SET status = %s, wait_reason = NULL, next_eligible_at = NULL,
                        stop_reason = %s, control_version = control_version + 1
                    WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND status = ANY(%s)
                """, (target, "cancelled" if action == "cancel" else None, *identity, allowed))
                if cursor.rowcount != 1:
                    raise Problem(409, "RESEARCH_STATE_CONFLICT", "Conflict", "The research run is in a different state.")
                if action == "cancel":
                    cursor.execute("SELECT ar.cancel_draft_tasks(%s, %s, %s, %s)", (*identity, expected_revision + 1))
            if rounds is not None:
                if campaign[0] != "draft":
                    raise Problem(409, "CAMPAIGN_STATE_CONFLICT", "Conflict", "Research requires a campaign draft.")
                cursor.execute("""
                    SELECT i.plan->'work_limits' FROM ar.research_campaign_links l
                    JOIN ar.research_intakes i ON (i.workspace_id, i.project_id, i.id) = (l.workspace_id, l.project_id, l.plan_id)
                    WHERE (l.workspace_id, l.project_id, l.campaign_id) = (%s, %s, %s)
                """, identity)
                linked = cursor.fetchone()
                limits = linked[0] if linked else None
                if limits and rounds > limits["max_stages"]:
                    raise Problem(409, "RESEARCH_STAGE_LIMIT", "Conflict", "The requested rounds exceed the reviewed plan limit.")
                cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                               (f"research-admission:{scope.workspace_id}:{scope.project_id}",))
                cursor.execute("""
                    SELECT count(*) FROM ar.draft_research
                    WHERE (workspace_id, project_id) = (%s, %s) AND campaign_id <> %s
                        AND status IN ('running', 'paused')
                """, identity)
                pending = cursor.fetchone()[0]
                cursor.execute("""
                    INSERT INTO ar.draft_research (workspace_id, project_id, campaign_id, max_rounds, work_deadline)
                    SELECT %s, %s, %s, %s, clock_timestamp() + make_interval(secs => %s)
                    WHERE %s < 20 ON CONFLICT DO NOTHING
                """, (*identity, rounds, limits["max_elapsed_seconds"] if limits else None, pending))
            cursor.execute("""
                SELECT run_id, max_rounds, rounds_completed, status, coalesce(wait_reason, stop_reason),
                       results, next_eligible_at, control_version
                FROM ar.draft_research WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
            """, identity)
            row = cursor.fetchone()
            if row is None:
                if rounds is not None:
                    raise Problem(429, "RESEARCH_QUEUE_FULL", "Too Many Requests",
                                  "This project already has twenty active or paused research runs.")
                return {"status": "unrequested"}
            if rounds is not None and row[1] != rounds:
                raise Problem(409, "RESEARCH_ALREADY_REQUESTED", "Conflict",
                              "This draft already has a research run with a different round limit.")
            snapshot = dict(zip(("id", "max_rounds", "rounds_completed", "status", "stop_reason", "results",
                                 "next_eligible_at", "control_version"), row))
            snapshot["control_version"] = str(snapshot["control_version"])
            if action is not None:
                cursor.execute("""
                    INSERT INTO ar.campaign_control_requests (
                        workspace_id, project_id, campaign_id, actor_id, command, request_key, request_sha256, snapshot
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                """, (*receipt_key, fingerprint({"action": action}), json.dumps(snapshot, default=str)))
            return snapshot

    def campaign_events(self, scope, who, campaign_id, after):
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            records = self._campaigns(cursor, scope, campaign_id)
            if not records:
                return None
            snapshot = records[0]
            if after >= snapshot.event_sequence:
                return snapshot, []
            cursor.execute("""
                SELECT sequence, event_type, schema_version, payload, created_at
                FROM ar.campaign_events
                WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                    AND sequence > %s AND sequence <= %s
                ORDER BY sequence LIMIT 100
            """, (scope.workspace_id, scope.project_id, campaign_id, after, snapshot.event_sequence))
            events = []
            for sequence, kind, schema_version, payload, created_at in cursor.fetchall():
                safe = {}
                if kind in _CAMPAIGN_EVENTS and payload.get("status") in STATES:
                    safe["status"] = payload["status"]
                if kind in ("campaign.completed", "report.published") and payload.get("outcome") in _OUTCOMES:
                    safe["outcome"] = payload["outcome"]
                event_type = kind if kind in _CAMPAIGN_EVENTS or kind in _PUBLIC_AUXILIARY_EVENTS else "campaign.activity"
                events.append(CampaignEvent(
                    scope.workspace_id, scope.project_id, campaign_id, sequence, event_type,
                    safe, schema_version, created_at.timestamp(),
                ))
            return snapshot, events

    def control_campaign(self, scope, who, campaign_id, action, key, digest, expected_revision):
        identity = scope.workspace_id, scope.project_id, campaign_id
        with self._authorized(scope.workspace_id, who, write=True) as authorized:
            if authorized is None:
                return None
            cursor, actor = authorized
            cursor.execute("""
                SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s) FOR SHARE
            """, identity[:2])
            project = cursor.fetchone()
            if project is None or project[0] not in ("active", "archived"):
                return None
            cursor.execute("""
                SELECT status, row_version FROM ar.campaigns
                WHERE (workspace_id, project_id, id) = (%s, %s, %s) FOR UPDATE
            """, identity)
            current = cursor.fetchone()
            if current is None:
                return None
            receipt_key = (*identity, actor, action, key)
            cursor.execute("""
                SELECT request_sha256, snapshot FROM ar.campaign_control_requests
                WHERE (workspace_id, project_id, campaign_id, actor_id, command, request_key) =
                    (%s, %s, %s, %s, %s, %s)
            """, receipt_key)
            receipt = cursor.fetchone()
            if receipt is not None:
                if receipt[0] != digest:
                    raise Problem(409, "IDEMPOTENCY_MISMATCH", "Conflict", "The key belongs to a different request.")
                return receipt[1]
            if project[0] != "active":
                raise Problem(409, "PROJECT_ARCHIVED", "Conflict", "The project is archived.")
            if expected_revision is None:
                raise Problem(428, "PRECONDITION_REQUIRED", "Precondition Required",
                              "Campaign commands require an If-Match header.")
            if current[1] != expected_revision:
                raise Problem(412, "ETAG_MISMATCH", "Precondition Failed",
                              "If-Match does not match the campaign's current version.")
            try:
                PostgresCampaignCommands(self._connect, scope).change_state(
                    cursor, campaign_id, action, current[0], expected_revision)
            except (InvalidTransition, ValueError) as error:
                raise Problem(409, "CAMPAIGN_STATE_CONFLICT", "Conflict", str(error)) from None
            snapshot = self._campaigns(cursor, scope, campaign_id)[0].model_dump(mode="json")
            cursor.execute("""
                INSERT INTO ar.campaign_control_requests (
                    workspace_id, project_id, campaign_id, actor_id, command, request_key, request_sha256, snapshot
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            """, (*receipt_key, digest, json.dumps(snapshot)))
            return snapshot

    @staticmethod
    def _campaigns(cursor, scope, campaign_id, *, after=None, limit=None, status=None):
        cursor.execute("""
            SELECT c.id, c.objective, c.policy->>'hypothesis', c.created_at, c.status, c.outcome,
                   base.configuration, c.max_experiments, c.budget_limit_micros, p.minimum_gain,
                   c.row_version, c.event_sequence, c.protocol_id, r.id IS NOT NULL, c.updated_at
            FROM ar.campaigns c
            JOIN ar.projects project ON (project.workspace_id, project.id) = (c.workspace_id, c.project_id)
            JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                (c.workspace_id, c.project_id, c.protocol_id)
            JOIN ar.experiments base ON (base.workspace_id, base.project_id, base.campaign_id, base.id) =
                (c.workspace_id, c.project_id, c.id, c.baseline_experiment_id)
            LEFT JOIN ar.reports r ON (r.workspace_id, r.project_id, r.campaign_id, r.revision) =
                (c.workspace_id, c.project_id, c.id, c.row_version)
                AND r.published_summary->>'verification_status' = 'independently_evaluated'
            WHERE (c.workspace_id, c.project_id) = (%s, %s) AND project.status IN ('active', 'archived')
                AND (%s::uuid IS NULL OR c.id = %s)
                AND (%s::uuid IS NULL OR c.id >= %s) AND (%s::text IS NULL OR c.status = %s)
            ORDER BY c.id LIMIT %s
        """, (scope.workspace_id, scope.project_id, campaign_id, campaign_id, after, after, status, status, limit))
        return [
            CampaignView(
                id=row[0], workspace_id=scope.workspace_id, project_id=scope.project_id, objective=row[1],
                hypothesis=row[2] or "", created_at=row[3], status=row[4], outcome=row[5],
                baseline_config=row[6], candidate_limit=max(0, row[7] - 1), budget_limit_micros=str(row[8]),
                minimum_gain=float(row[9]), row_version=str(row[10]), event_sequence=row[11], protocol_id=row[12],
                durable=True, frozen=True, updated_at=row[14], verification_status=(
                    "independently_evaluated" if row[13] else "development_only"))
            for row in cursor.fetchall()
        ]

    def create_campaign(self, scope, who, body: CampaignCreate, key):
        inputs = body.durable
        if inputs is None:
            raise ValueError("Select a saved protocol and configure the experiment pair.")
        if len(inputs.candidates) > body.candidate_limit:
            raise ValueError("Select configurations within the candidate limit.")
        with self._authorized(scope.workspace_id, who, write=True) as authorized:
            if authorized is None:
                return None
            cursor, actor = authorized
            research_plan = inputs.research_plan_id
            project_lock = " FOR UPDATE" if research_plan is not None else " FOR SHARE"
            cursor.execute("SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s)" + project_lock,
                           (scope.workspace_id, scope.project_id))
            if cursor.fetchone() != ("active",):
                raise ValueError("Select an active project.")
            identity = (scope.workspace_id, scope.project_id, research_plan)
            if research_plan is not None:
                if inputs.start_immediately:
                    raise Problem(422, "RESEARCH_PLAN_REQUIRES_DRAFT", "Validation Failed",
                                  "Set up a draft before starting the retrieval run.")
                cursor.execute("""
                    SELECT plan->>'domain', plan->>'objective' FROM ar.research_intakes
                    WHERE (workspace_id, project_id, id) = (%s, %s, %s)
                """, identity)
                if cursor.fetchone() != ("rag_retrieval", body.objective):
                    raise Problem(409, "RESEARCH_PLAN_MISMATCH", "Conflict",
                                  "The saved retrieval plan does not match the campaign objective.")
                require_current_plan(cursor, identity)
            campaign_id = PostgresCampaignCommands(self._connect, scope).create_and_start(
                cursor, actor_id=actor, idempotency_key=f"{research_plan}:{key}" if research_plan else key, objective=body.objective,
                hypothesis=body.hypothesis, protocol_id=inputs.protocol_id, baseline=inputs.baseline_config,
                candidates=inputs.candidates, budget_limit_micros=body.budget_limit_micros,
                candidate_limit=body.candidate_limit, start_immediately=inputs.start_immediately,
                semantic_profile=self._semantic_profile,
                minimum_gain=body.minimum_gain if "minimum_gain" in body.model_fields_set else None)
            if research_plan is not None:
                cursor.execute("""
                    INSERT INTO ar.research_campaign_links (workspace_id, project_id, plan_id, campaign_id)
                    VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING
                """, (*identity, campaign_id))
                cursor.execute("""
                    SELECT campaign_id FROM ar.research_campaign_links
                    WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
                """, identity)
                if cursor.fetchone() != (campaign_id,):
                    raise Problem(409, "RESEARCH_PLAN_ALREADY_LINKED", "Conflict",
                                  "The saved plan already has a retrieval run.")
            return self._campaigns(cursor, scope, campaign_id)[0]

    def get(self, scope: Scope, campaign_id, who: Principal) -> PublishedCampaign | None:
        with self._authorized(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT r.published_summary, a.bucket, a.object_key, a.object_version, a.sha256, a.size_bytes,
                       c.objective, c.created_at, c.event_sequence, c.max_experiments, c.budget_limit_micros, c.updated_at
                FROM ar.campaigns c
                JOIN ar.projects p ON (p.workspace_id, p.id) = (c.workspace_id, c.project_id)
                JOIN ar.reports r ON (r.workspace_id, r.project_id, r.campaign_id) =
                                     (c.workspace_id, c.project_id, c.id)
                JOIN ar.artifacts a ON (a.workspace_id, a.project_id, a.id) =
                                       (r.workspace_id, r.project_id, r.report_artifact_id)
                WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
                    AND c.status = 'completed' AND p.status IN ('active', 'archived')
                    AND r.published_summary->>'verification_status' = 'independently_evaluated'
                    AND a.bucket = 'ar-reports'
                    AND a.kind = 'report' AND a.status = 'ready'
                ORDER BY r.revision DESC LIMIT 1
            """, (scope.workspace_id, scope.project_id, campaign_id))
            row = cursor.fetchone()
        if row is None:
            return None
        report = CampaignReport.model_validate_json(json.dumps(row[0]))
        if (report.campaign_id != campaign_id or not report.verify_fingerprint()
                or report.verification_status != "independently_evaluated" or report.reproducibility is None):
            raise ValueError("The persisted report failed its integrity check.")
        return PublishedCampaign(report, ObjectRef(*row[1:6]), *row[6:])


def _creation_id(kind, actor, key):
    return uuid5(NAMESPACE_URL, fingerprint([kind, str(actor), key])) if key else uuid4()
