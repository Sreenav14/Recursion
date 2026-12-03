"""Durable start command for a campaign with registered frozen inputs."""

import json
from dataclasses import dataclass
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from ..campaigns.service import CAMPAIGN_RUN
from ..campaigns.jobs import Job
from ..campaigns.state import EVENT_TYPES, next_state
from ..experiments.local_word_vectors import SEMANTIC_PROTOCOL_PREFIX
from ..kernel import fingerprint
from .jobs import PostgresJobs


class CampaignRevisionMismatch(ValueError):
    pass


@dataclass(frozen=True)
class QueuedCampaign:
    campaign_id: UUID
    job_id: UUID
    queued_revision: int


class PostgresCampaignCommands:
    def __init__(self, connect, scope):
        self.jobs = PostgresJobs(connect, scope)
        self.scope = scope

    def create_and_start(self, cursor, *, actor_id, idempotency_key, objective, hypothesis,
                         protocol_id, baseline, candidates, budget_limit_micros, candidate_limit=None,
                         start_immediately=True, minimum_gain=None, semantic_profile=None) -> UUID:
        """Freeze registered inputs and queue the run in the caller's transaction."""
        scope = (self.scope.workspace_id, self.scope.project_id)
        campaign_id = uuid5(NAMESPACE_URL, fingerprint([*map(str, scope), str(actor_id), idempotency_key]))
        configs = [baseline.model_dump(mode="json"), *(item.model_dump(mode="json") for item in candidates)]
        if len({fingerprint(config) for config in configs}) != len(configs):
            raise ValueError("Baseline and candidate configurations must be distinct.")
        digest = fingerprint([objective, hypothesis, str(protocol_id), configs, budget_limit_micros])
        if not start_immediately:
            digest = fingerprint([digest, "draft", candidate_limit])
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(campaign_id),))
        if minimum_gain is not None:
            cursor.execute("""
                SELECT minimum_gain FROM ar.evaluation_protocols
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (*scope, protocol_id))
            pinned = cursor.fetchone()
            if pinned is None or Decimal(str(pinned[0])) != Decimal(str(minimum_gain)):
                raise ValueError("The minimum gain must match the saved protocol.")
        cursor.execute("""
            SELECT policy->>'request_sha256' FROM ar.campaigns
            WHERE (workspace_id, project_id, id) = (%s, %s, %s)
        """, (*scope, campaign_id))
        previous = cursor.fetchone()
        if previous is not None:
            if previous != (digest,):
                raise ValueError("The idempotency key already belongs to different inputs.")
            return campaign_id
        cursor.execute("""
            SELECT p.operator_version FROM ar.evaluation_protocols p
            JOIN ar.dataset_versions d ON (p.workspace_id, p.project_id, p.dataset_version_id) =
                (d.workspace_id, d.project_id, d.id)
            JOIN ar.corpus_versions c ON (d.workspace_id, d.project_id, d.corpus_version_id) =
                (c.workspace_id, c.project_id, c.id)
            WHERE (p.workspace_id, p.project_id, p.id) = (%s, %s, %s)
              AND p.primary_metric = 'recall_at_10' AND p.direction = 'maximize' AND p.reporting_cutoff = 10
              AND ar.supports_retrieval_constraints(p.constraints) AND d.status = 'frozen' AND c.status = 'frozen'
        """, (*scope, protocol_id))
        protocol = cursor.fetchone()
        if protocol is None:
            raise ValueError("Select a saved Recall@10 protocol with supported constraints.")
        if protocol[0].startswith(SEMANTIC_PROTOCOL_PREFIX) and protocol[0] != semantic_profile:
            raise ValueError("The frozen local embedding profile is unavailable.")
        if any(item["retrieval_mode"] != "bm25" for item in configs) and (
            semantic_profile is None or protocol[0] != semantic_profile
        ):
            raise ValueError("Vector and hybrid candidates require a semantic protocol.")
        if any(item["retrieval_mode"] == "vector" and item["bm25_b"] != 0.75 for item in configs):
            raise ValueError("BM25 b is unused for vector retrieval.")
        cursor.execute("""
            INSERT INTO ar.campaigns (workspace_id, project_id, id, protocol_id, created_by,
                objective, status, graph_version, policy, max_experiments, max_parallel_experiments,
                experiments_admitted, budget_limit_micros)
            VALUES (%s, %s, %s, %s, %s, %s, 'draft', 'durable-v1', %s::jsonb, %s, 1, %s, %s)
        """, (*scope, campaign_id, protocol_id, actor_id, objective,
              json.dumps({"hypothesis": hypothesis, "request_sha256": digest}),
              len(configs) if start_immediately else (candidate_limit or len(candidates)) + 1,
              len(configs), budget_limit_micros))
        baseline_id = uuid4()
        for index, config in enumerate(configs):
            candidate = index > 0
            cursor.execute("""
                INSERT INTO ar.experiments (workspace_id, project_id, campaign_id, id, parent_experiment_id,
                    kind, operator_provenance, configuration, config_schema_version, fingerprint, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, 1, %s, 'validated')
            """, (*scope, campaign_id, uuid4() if candidate else baseline_id,
                  baseline_id if candidate else None, "candidate" if candidate else "baseline",
                  json.dumps({"kind": "registered_operator", "operator_version": protocol[0]}) if candidate else None,
                  json.dumps(config), fingerprint(config)))
        cursor.execute("""
            UPDATE ar.campaigns SET baseline_experiment_id = %s
            WHERE (workspace_id, project_id, id) = (%s, %s, %s)
        """, (baseline_id, *scope, campaign_id))
        if start_immediately:
            self._start(cursor, campaign_id, 0)
        return campaign_id

    def start(self, campaign_id: UUID, *, expected_revision: int) -> QueuedCampaign:
        """Commit the state transition, event and job in one transaction."""
        with self.jobs._transaction() as cursor:
            return self._start(cursor, campaign_id, expected_revision)

    def _start(self, cursor, campaign_id, expected_revision):
        identity = (self.scope.workspace_id, self.scope.project_id, campaign_id)
        operation = f"campaign:{campaign_id}:run:{expected_revision}"
        cursor.execute("""
            SELECT status, row_version, baseline_experiment_id, protocol_id, max_experiments
            FROM ar.campaigns WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            FOR UPDATE
        """, identity)
        campaign = cursor.fetchone()
        if campaign is None:
            raise KeyError(campaign_id)
        cursor.execute("""
            SELECT id FROM ar.jobs
            WHERE (workspace_id, project_id, campaign_id, operation_key) = (%s, %s, %s, %s)
              AND job_type = 'campaign_run'
        """, (*identity, operation))
        existing = cursor.fetchone()
        if existing is not None:
            return QueuedCampaign(campaign_id, existing[0], expected_revision + 1)
        status, revision, baseline, protocol, experiment_limit = campaign
        if revision != expected_revision:
            raise CampaignRevisionMismatch("Campaign revision has changed.")
        target = next_state(status, "start")
        cursor.execute("""
            SELECT count(*) FILTER (WHERE kind = 'baseline' AND id = %s AND status = 'validated'),
                   array_agg(id ORDER BY id) FILTER (WHERE kind = 'candidate' AND parent_experiment_id = %s
                                                    AND status = 'validated'),
                   count(*)
            FROM ar.experiments WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
        """, (baseline, baseline, *identity))
        baselines, candidates, total = cursor.fetchone()
        if baselines != 1 or not candidates or total != baselines + len(candidates) or total > experiment_limit:
            raise ValueError("The campaign requires a validated baseline and candidate set within its limit.")
        cursor.execute("""
            SELECT count(DISTINCT split.split)
            FROM ar.evaluation_protocols p
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
                                         (p.workspace_id, p.project_id, p.dataset_version_id)
            JOIN ar.corpus_versions c ON (c.workspace_id, c.project_id, c.id) =
                                        (d.workspace_id, d.project_id, d.corpus_version_id)
            JOIN ar.benchmark_splits split ON (split.workspace_id, split.project_id, split.dataset_version_id) =
                                             (d.workspace_id, d.project_id, d.id)
            WHERE (p.workspace_id, p.project_id, p.id) = (%s, %s, %s)
              AND c.status = 'frozen' AND d.status = 'frozen'
              AND split.split IN ('validation', 'holdout')
        """, (*identity[:2], protocol))
        if cursor.fetchone() != (2,):
            raise ValueError("The campaign requires a frozen corpus and validation and holdout splits.")
        queued_revision = self._transition(cursor, campaign_id, "start", target)
        job = self.jobs._enqueue(cursor, operation, CAMPAIGN_RUN, {
            "workspace_id": str(self.scope.workspace_id),
            "project_id": str(self.scope.project_id),
            "campaign_id": str(campaign_id),
            "protocol_id": str(protocol),
            "baseline_experiment_id": str(baseline),
            "candidate_experiment_ids": [str(candidate) for candidate in candidates],
        }, campaign_id=campaign_id)
        return QueuedCampaign(campaign_id, job.id, queued_revision)

    def begin(self, job: Job, *, lease_seconds: int = 60) -> bool:
        """Move a queued campaign into execution under a current worker fence."""
        if (job.job_type != CAMPAIGN_RUN or job.workspace_id != self.scope.workspace_id
                or job.project_id != self.scope.project_id or not job.lease_owner):
            return False
        with self.jobs._transaction() as cursor:
            cursor.execute("""
                SELECT c.id, c.status FROM ar.campaigns c JOIN ar.jobs j
                  ON (j.workspace_id, j.project_id, j.campaign_id) = (c.workspace_id, c.project_id, c.id)
                WHERE (j.workspace_id, j.project_id, j.id) = (%s, %s, %s)
                  AND j.job_type = 'campaign_run'
                FOR UPDATE OF c
            """, (self.scope.workspace_id, self.scope.project_id, job.id))
            record = cursor.fetchone()
            if record is None or record[1] not in ("queued", "running"):
                return False
            cursor.execute("SELECT ar.heartbeat_job(%s, %s, %s, %s, %s, %s)", (
                self.scope.workspace_id, self.scope.project_id, job.id, job.lease_owner,
                job.fencing_token, lease_seconds))
            if cursor.fetchone() != (True,):
                return False
            campaign_id, status = record
            if status == "queued":
                self._transition(cursor, campaign_id, "claim", next_state(status, "claim"))
            return True

    def change_state(self, cursor, campaign_id, action, status, expected_revision=None):
        """Apply a control under the caller's campaign row lock."""
        identity = (self.scope.workspace_id, self.scope.project_id, campaign_id)
        if action == "start":
            cursor.execute("""
                SELECT EXISTS (SELECT FROM ar.draft_research
                    WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND status IN ('running', 'paused'))
                    OR EXISTS (SELECT FROM ar.budget_reservations
                    WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                        AND status IN ('reserved', 'uncertain'))
            """, (*identity, *identity))
            if cursor.fetchone() == (True,):
                raise ValueError("Finish the research run and reconcile any pending model reservations before starting.")
            self._start(cursor, campaign_id, expected_revision)
            return
        target = next_state(status, action)
        revision = self._transition(cursor, campaign_id, action, target)
        if action in ("pause", "cancel"):
            cursor.execute("SELECT ar.fence_campaign_jobs(%s, %s, %s)", identity)
            if action == "cancel":
                cursor.execute("""
                    UPDATE ar.draft_research SET status = 'failed', stop_reason = 'campaign_cancelled'
                    WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND status IN ('running', 'paused')
                """, identity)
            settle = "reconcile_pause" if action == "pause" else "settle_cancel"
            self._transition(cursor, campaign_id, settle, next_state(target, settle))
        elif action == "resume":
            cursor.execute("""
                SELECT status, payload FROM ar.jobs
                WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND job_type = 'campaign_run'
                ORDER BY created_at DESC, id DESC LIMIT 1
            """, identity)
            existing = cursor.fetchone()
            if existing is None:
                raise ValueError("The paused campaign has no registered ranking work.")
            if existing[0] == "succeeded":
                # The first run registered ranks; selection can continue from them.
                self._transition(cursor, campaign_id, "claim", next_state(target, "claim"))
            else:
                self.jobs._enqueue(cursor, f"campaign:{campaign_id}:resume:{revision}", CAMPAIGN_RUN,
                                   existing[1], campaign_id=campaign_id)

    def enqueue_confirmation(self, campaign_id: UUID) -> Job:
        """Dispatch the registered sealed pair to the private evaluator."""
        identity = (self.scope.workspace_id, self.scope.project_id, campaign_id)
        with self.jobs._transaction() as cursor:
            cursor.execute("""
                SELECT f.id
                FROM ar.campaigns c JOIN ar.finalizations f
                  ON (f.workspace_id, f.project_id, f.campaign_id) = (c.workspace_id, c.project_id, c.id)
                WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
                  AND c.status = 'finalizing' AND f.status IN ('sealed', 'running')
                  AND f.baseline_experiment_id = c.baseline_experiment_id
                  AND f.candidate_experiment_id = c.best_experiment_id
                  AND 2 = (
                      SELECT count(DISTINCT t.experiment_id)
                      FROM ar.experiment_attempts t JOIN ar.attempt_artifacts a ON
                        (a.workspace_id, a.project_id, a.campaign_id, a.attempt_id) =
                        (t.workspace_id, t.project_id, t.campaign_id, t.id)
                      WHERE (t.workspace_id, t.project_id, t.campaign_id) = (c.workspace_id, c.project_id, c.id)
                        AND t.experiment_id IN (f.baseline_experiment_id, f.candidate_experiment_id)
                        AND t.status = 'succeeded' AND t.purpose = 'confirmation' AND a.kind = 'rankings'
                  )
                FOR UPDATE OF c
            """, identity)
            selected = cursor.fetchone()
            if selected is None:
                raise ValueError("The sealed campaign needs two registered confirmation ranking artifacts.")
            return self.jobs._enqueue(cursor, f"confirmation:{selected[0]}", "private_confirmation", {},
                                      campaign_id=campaign_id)

    def _transition(self, cursor, campaign_id, action, target):
        identity = (self.scope.workspace_id, self.scope.project_id, campaign_id)
        cursor.execute("""
            UPDATE ar.campaigns SET status = %s, row_version = row_version + 1,
                event_sequence = event_sequence + 1, updated_at = clock_timestamp()
            WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            RETURNING row_version, event_sequence
        """, (target, *identity))
        revision, sequence = cursor.fetchone()
        cursor.execute("""
            INSERT INTO ar.campaign_events
                (workspace_id, project_id, campaign_id, sequence, event_type, schema_version, payload)
            VALUES (%s, %s, %s, %s, %s, 1, %s::jsonb)
        """, (*identity, sequence, EVENT_TYPES[action], json.dumps({"status": target})))
        return revision
