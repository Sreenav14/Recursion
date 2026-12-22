"""Store parity suite (TARGET-ARCHITECTURE section 5.5, Slice 1).

One behaviour battery per repository protocol in
``research.persistence.protocols``, executed against the in-memory
test doubles that exist today. The protocols state the SQL semantics
of migrations 0001-0007, so every battery test is written against the
*migrations*, not against the double's current behaviour.

INTEGRATION-REVIEW seam 5 named 10 in-memory <-> SQL divergences.
Each one is a named test here:

- PASS  - the double already satisfies the SQL semantics.
- DEBT  - structural gaps remain pinned with @debt_pinned, which records
  the missing field, method or record type and its owner.

The Postgres implementations run this same battery in the live gate
(WP-5, owner shell); nothing here fakes a database.
"""

import inspect
import unittest
from uuid import UUID, uuid4

from research.agents.contracts import (
    AgentSpec, ResearchScope, SpecialistFinding, TaskSpec,
)
from research.agents.memory_store import InMemoryResearchTasks
from research.agents.store import ResearchTaskStore, TaskUnavailable
from research.campaigns.budget import BudgetLedger
from research.campaigns.events import EventLog
from research.campaigns.jobs import JobQueue
from research.campaigns.reporting import CampaignReport, make_report
from research.campaigns.service import Campaign
from research.evaluation.metrics import Metrics
from research.evaluation.records import (
    EVALUATOR_ROLE, AttemptRecord, InMemoryEvaluationWriter,
)
from research.evaluation.registry import HoldoutRegistry, HoldoutStore
from research.knowledge.findings import (
    Finding, FindingOutbox, FindingSource, OutboxEvent,
)
from research.knowledge.ingestion import KnowledgeIndex, Scope
from research.persistence import protocols
from research.persistence.tasks import PostgresResearchTasks

WS1, WS2 = UUID(int=1001), UUID(int=1002)
P1, P2 = UUID(int=2001), UUID(int=2002)
C1 = UUID(int=3001)
DIGEST = "b" * 64
SHA = "a" * 64


def debt_pinned(owner: str, divergence: str):
    """Structural DEBT: the test pins the divergence itself (a missing
    field/method/record), so it passes while the debt stands and must
    be rewritten when the owner closes it."""
    def decorate(fn):
        fn._parity_debt = (owner, divergence)
        return fn
    return decorate


def _methods(cls) -> set[str]:
    return {n for n, v in vars(cls).items() if callable(v) and not n.startswith("_")}


# ---------------------------------------------------------------- tasks


def _task_spec(task_id: UUID, agent_id: UUID, scope: ResearchScope, *,
               role: str = "Analyst", model_id: str = "model-1") -> TaskSpec:
    return TaskSpec(
        id=task_id, agent_id=agent_id, scope=scope, model_id=model_id,
        spec=AgentSpec(role=role, objective="Check the baseline evidence",
                       model_profile="research", max_output_tokens=128))


class TaskStoreParity(unittest.TestCase):
    """Protocol: persistence.protocols.TaskStore (migration 0005).
    Double under test: agents.memory_store.InMemoryResearchTasks."""

    def setUp(self):
        self.scope = ResearchScope(workspace_id=WS1, project_id=P1, campaign_id=C1)
        self.run_id = UUID(int=4001)
        self.store = InMemoryResearchTasks()
        self.tasks = [_task_spec(UUID(int=5001), UUID(int=6001), self.scope),
                      _task_spec(UUID(int=5002), UUID(int=6002), self.scope,
                                 role="Ranking analyst")]

    def test_register_and_load_round_trip(self):
        self.store.register_tasks(self.scope, self.run_id, self.tasks)
        self.assertEqual(self.store.load_tasks(self.scope, self.run_id), self.tasks)
        self.assertEqual(self.store.load_tasks(self.scope, UUID(int=4999)), [])

    def test_register_same_plan_is_idempotent(self):
        self.store.register_tasks(self.scope, self.run_id, self.tasks)
        self.store.register_tasks(self.scope, self.run_id, list(self.tasks))
        self.assertEqual(self.store.load_tasks(self.scope, self.run_id), self.tasks)

    def test_register_different_plan_is_rejected(self):
        self.store.register_tasks(self.scope, self.run_id, self.tasks)
        other = [_task_spec(UUID(int=5003), UUID(int=6003), self.scope, role="Other")]
        with self.assertRaises(ValueError):
            self.store.register_tasks(self.scope, self.run_id, other)

    def test_register_rejects_oversized_plan_and_foreign_scope(self):
        four = [_task_spec(UUID(int=5100 + i), UUID(int=6100 + i), self.scope)
                for i in range(4)]
        with self.assertRaises(ValueError):
            self.store.register_tasks(self.scope, self.run_id, four)
        foreign_scope = ResearchScope(workspace_id=WS2, project_id=P1, campaign_id=C1)
        foreign = _task_spec(UUID(int=5009), UUID(int=6009), foreign_scope)
        with self.assertRaises(ValueError):
            self.store.register_tasks(self.scope, self.run_id, [foreign])

    def test_claim_pending_returns_none_then_replay_returns_finding(self):
        self.store.register_tasks(self.scope, self.run_id, self.tasks)
        task = self.tasks[0]
        self.assertIsNone(self.store.claim_task(task))
        finding = SpecialistFinding(summary="Done once")
        self.store.complete_task(task, finding)
        # Replay: the succeeded claim returns the stored finding, and
        # the completed result cannot be overwritten (0005 trigger).
        self.assertEqual(self.store.claim_task(task), finding)
        with self.assertRaises(TaskUnavailable):
            self.store.complete_task(task, SpecialistFinding(summary="Overwrite"))

    def test_claim_running_unfinished_is_unavailable(self):
        self.store.register_tasks(self.scope, self.run_id, self.tasks)
        task = self.tasks[0]
        self.assertIsNone(self.store.claim_task(task))
        with self.assertRaises(TaskUnavailable):
            self.store.claim_task(task)

    def test_claim_unregistered_or_altered_spec_is_unavailable(self):
        self.store.register_tasks(self.scope, self.run_id, self.tasks)
        stranger = _task_spec(UUID(int=5999), UUID(int=6999), self.scope)
        with self.assertRaises(TaskUnavailable):
            self.store.claim_task(stranger)
        altered = self.tasks[0].model_copy(update={"model_id": "other-model"})
        with self.assertRaises(TaskUnavailable):
            self.store.claim_task(altered)

    def test_altered_running_spec_cannot_complete_or_reconcile(self):
        self.store.register_tasks(self.scope, self.run_id, self.tasks)
        task = self.tasks[0]
        self.assertIsNone(self.store.claim_task(task))
        altered = task.model_copy(update={"model_id": "other-model"})
        finding = SpecialistFinding(summary="Only the registered task can settle")
        with self.assertRaises(TaskUnavailable):
            self.store.reconcile_task(altered, retry=True)
        with self.assertRaises(TaskUnavailable):
            self.store.complete_task(altered, finding)
        self.store.complete_task(task, finding)
        self.assertEqual(self.store.claim_task(task), finding)

    def test_complete_requires_a_running_claim(self):
        self.store.register_tasks(self.scope, self.run_id, self.tasks)
        with self.assertRaises(TaskUnavailable):
            self.store.complete_task(self.tasks[0], SpecialistFinding(summary="Early"))

    @debt_pinned("campaigns/agents owners",
                 "seam 5 adjacent: 0005's adapter refuses registration unless "
                 "ar.campaigns.status = 'running'; the double has no campaign "
                 "registry, so it accepts a plan for a campaign that was never "
                 "started. Pinned: registration below succeeds.")
    def test_debt_registration_never_checks_campaign_is_running(self):
        fresh = InMemoryResearchTasks()
        # No campaign exists anywhere in this store's world; the SQL
        # adapter would raise TaskUnavailable here.
        fresh.register_tasks(self.scope, self.run_id, self.tasks)
        self.assertEqual(fresh.load_tasks(self.scope, self.run_id), self.tasks)

    @debt_pinned("Agent F (persistence, durable phase)",
                 "reconcile asymmetry: the double offers reconcile_task(); the "
                 "protocol does not declare it and PostgresResearchTasks does "
                 "not implement it (0005 has no reconcile routine), so a "
                 "crashed running task is reconcilable only in-memory.")
    def test_debt_reconcile_exists_only_in_the_double(self):
        self.assertTrue(hasattr(InMemoryResearchTasks, "reconcile_task"))
        self.assertFalse(hasattr(PostgresResearchTasks, "reconcile_task"))
        self.assertNotIn("reconcile_task", _methods(ResearchTaskStore))


# ---------------------------------------------------------------- jobs


class JobQueueParity(unittest.TestCase):
    """Protocol: persistence.protocols.JobQueue (migration 0004).
    Double under test: campaigns.jobs.JobQueue."""

    def setUp(self):
        self.queue = JobQueue()

    def _enqueue(self, ws=WS1, proj=P1, key="op-1", job_type="campaign.run",
                 payload=None, **kw):
        return self.queue.enqueue(proj, key, job_type, payload or {},
                                  workspace_id=ws, **kw)

    def test_scoped_claim_returns_only_that_scopes_jobs(self):
        foreign = self._enqueue(ws=WS2, proj=P2, key="foreign", priority=99)
        mine = self._enqueue(key="mine", priority=0)
        claimed = self.queue.claim("worker", ["campaign.run"], now=0.0,
                                   workspace_id=WS1, project_id=P1)
        self.assertEqual(claimed.id, mine.id)
        self.assertEqual(self.queue.get(foreign.id).status, "queued")

    def test_claim_order_is_priority_then_run_after(self):
        self._enqueue(key="low", priority=1)
        high = self._enqueue(key="high", priority=5)
        claimed = self.queue.claim("worker", ["campaign.run"], now=0.0,
                                   workspace_id=WS1, project_id=P1)
        self.assertEqual(claimed.id, high.id)

    def test_claim_skips_future_and_wrong_type_jobs(self):
        self._enqueue(key="future", run_after=100.0)
        self._enqueue(key="other-type", job_type="knowledge.index")
        self.assertIsNone(self.queue.claim("worker", ["campaign.run"], now=50.0,
                                           workspace_id=WS1, project_id=P1))
        claimed = self.queue.claim("worker", ["campaign.run"], now=100.0,
                                   workspace_id=WS1, project_id=P1)
        self.assertEqual(claimed.operation_key, "future")

    def test_claim_sets_lease_fence_and_attempt(self):
        job = self._enqueue()
        claimed = self.queue.claim("worker", ["campaign.run"], now=10.0,
                                   lease_seconds=30.0,
                                   workspace_id=WS1, project_id=P1)
        self.assertEqual(claimed.status, "running")
        self.assertEqual(claimed.lease_owner, "worker")
        self.assertEqual(claimed.lease_until, 40.0)
        self.assertEqual(claimed.fencing_token, job.fencing_token)
        self.assertEqual(claimed.attempt_count, 1)
        self.assertIsNone(claimed.last_error_code)

    def test_heartbeat_only_for_owner_with_current_fence_and_live_lease(self):
        job = self._enqueue()
        claimed = self.queue.claim("worker", ["campaign.run"], now=0.0,
                                   lease_seconds=10.0,
                                   workspace_id=WS1, project_id=P1)
        fence = claimed.fencing_token
        self.assertFalse(self.queue.heartbeat(job.id, "intruder", fence, now=1.0))
        self.assertFalse(self.queue.heartbeat(job.id, "worker", fence + 1, now=1.0))
        self.assertTrue(self.queue.heartbeat(job.id, "worker", fence, now=1.0,
                                             lease_seconds=50.0))
        self.assertEqual(self.queue.get(job.id).lease_until, 51.0)
        self.assertFalse(self.queue.heartbeat(job.id, "worker", fence, now=60.0))

    def test_finish_is_fenced_and_clears_the_lease(self):
        job = self._enqueue()
        claimed = self.queue.claim("worker", ["campaign.run"], now=0.0,
                                   workspace_id=WS1, project_id=P1)
        fence = claimed.fencing_token
        self.assertFalse(self.queue.finish(job.id, "worker", fence + 1,
                                           "succeeded", now=1.0))
        self.assertTrue(self.queue.finish(job.id, "worker", fence,
                                          "succeeded", now=1.0))
        done = self.queue.get(job.id)
        self.assertEqual(done.status, "succeeded")
        self.assertIsNone(done.lease_owner)
        self.assertIsNone(done.lease_until)
        # The old holder can never act again.
        self.assertFalse(self.queue.finish(job.id, "worker", fence,
                                           "succeeded", now=2.0))

    def test_reconcile_expired_then_resolve_retries_the_job(self):
        job = self._enqueue(key="flaky", max_attempts=3)
        claimed = self.queue.claim("worker", ["campaign.run"], now=0.0,
                                   lease_seconds=10.0,
                                   workspace_id=WS1, project_id=P1)
        claimed_fence = claimed.fencing_token  # int snapshot; the Job
        # record itself is shared and mutated by later queue operations
        expired = self.queue.reconcile_expired(now=11.0)
        self.assertEqual([j.id for j in expired], [job.id])
        stuck = self.queue.get(job.id)
        self.assertEqual(stuck.status, "reconciling")
        self.assertEqual(stuck.last_error_code, "lease_expired")
        self.assertIsNone(stuck.lease_owner)
        # The pre-reconcile fence is dead; only the current fence resolves.
        self.assertFalse(self.queue.resolve(job.id, claimed_fence,
                                            "queued", retry_at=20.0))
        self.assertTrue(self.queue.resolve(job.id, stuck.fencing_token,
                                           "queued", retry_at=20.0))
        reclaimed = self.queue.claim("worker", ["campaign.run"], now=20.0,
                                     workspace_id=WS1, project_id=P1)
        self.assertEqual(reclaimed.id, job.id)
        self.assertEqual(reclaimed.attempt_count, 2)

    def test_resolve_to_queued_is_refused_at_the_attempt_ceiling(self):
        job = self._enqueue(key="once", max_attempts=1)
        self.queue.claim("worker", ["campaign.run"], now=0.0, lease_seconds=5.0,
                         workspace_id=WS1, project_id=P1)
        self.queue.reconcile_expired(now=6.0)
        stuck = self.queue.get(job.id)
        self.assertFalse(self.queue.resolve(job.id, stuck.fencing_token,
                                            "queued", retry_at=10.0))
        self.assertTrue(self.queue.resolve(job.id, stuck.fencing_token, "failed"))

    def test_enqueue_is_idempotent_and_spec_conflict_is_rejected(self):
        first = self._enqueue(payload={"campaign_id": "c"})
        again = self._enqueue(payload={"campaign_id": "c"})
        self.assertEqual(first.id, again.id)
        with self.assertRaises(ValueError):
            self._enqueue(payload={"campaign_id": "different"})

    def test_unscoped_claim_must_not_return_a_job(self):
        self._enqueue()
        self.assertIsNone(self.queue.claim("worker", ["campaign.run"], now=0.0))

    def test_enqueue_without_workspace_must_be_rejected(self):
        with self.assertRaises(ValueError):
            self.queue.enqueue(P1, "op-x", "campaign.run", {})

    def test_finish_failed_without_error_code_must_raise(self):
        job = self._enqueue()
        claimed = self.queue.claim("worker", ["campaign.run"], now=0.0,
                                   workspace_id=WS1, project_id=P1)
        with self.assertRaises(ValueError):
            self.queue.finish(job.id, "worker", claimed.fencing_token,
                              "failed", now=1.0)

    @debt_pinned("Agent A (campaigns)",
                 "seam 5 #3: ar.reconcile_expired_jobs is scoped (workspace, "
                 "project) with a batch limit; the double's reconcile_expired "
                 "takes neither - one call reconciles every scope's jobs.")
    def test_debt_reconcile_expired_is_unscoped(self):
        params = inspect.signature(JobQueue.reconcile_expired).parameters
        self.assertNotIn("workspace_id", params)
        self.assertNotIn("project_id", params)
        self.assertNotIn("limit", params)


# ---------------------------------------------------------------- evaluations


class EvaluationWriterParity(unittest.TestCase):
    """Protocol: persistence.protocols.EvaluationWriter (migration 0003).
    Double under test: evaluation.records.InMemoryEvaluationWriter."""

    def setUp(self):
        self.writer = InMemoryEvaluationWriter()
        self.experiment = UUID(int=7001)
        self.split_validation = UUID(int=8001)
        self.split_holdout = UUID(int=8002)
        self.writer.register_split(WS1, P1, self.split_validation, "validation")
        self.writer.register_split(WS1, P1, self.split_holdout, "holdout")

    def _attempt(self, attempt_id=UUID(int=9001), *, purpose="validation",
                 status="succeeded", experiment=None):
        attempt = AttemptRecord(
            workspace_id=WS1, project_id=P1, campaign_id=C1,
            experiment_id=experiment or self.experiment, id=attempt_id,
            purpose=purpose, status=status)
        self.writer.register_attempt(attempt)
        return attempt

    def _record(self, attempt, *, stage="validation", split=None,
                key="eval-1", role=EVALUATOR_ROLE):
        return self.writer.record_evaluation(
            role=role, workspace_id=WS1, project_id=P1, campaign_id=C1,
            experiment_id=self.experiment, attempt_id=attempt.id,
            split_id=split or self.split_validation, stage=stage,
            evaluation_key=key, evaluator_build="eval/1", input_sha256=SHA,
            passed=True, metrics=Metrics(0.5, 0.25, 4))

    def test_record_happy_path_and_scoped_read_back(self):
        attempt = self._attempt()
        record = self._record(attempt)
        self.assertEqual(record.attempt_id, attempt.id)
        self.assertEqual([m.name for m in record.metrics],
                         ["recall_at_10", "mrr_at_10"])
        found = self.writer.evaluations_for(WS1, P1, C1, self.experiment)
        self.assertEqual(found, (record,))
        # Nothing leaks across scope.
        self.assertEqual(self.writer.evaluations_for(WS1, P1, UUID(int=3999),
                                                     self.experiment), ())
        self.assertEqual(self.writer.evaluations_for(WS2, P1, C1,
                                                     self.experiment), ())

    def test_only_the_evaluator_role_writes(self):
        attempt = self._attempt()
        with self.assertRaises(PermissionError):
            self._record(attempt, role="ar_research")

    def test_unregistered_attempt_is_rejected(self):
        ghost = AttemptRecord(workspace_id=WS1, project_id=P1, campaign_id=C1,
                              experiment_id=self.experiment, id=UUID(int=9999),
                              purpose="validation", status="succeeded")
        with self.assertRaises(ValueError):
            self._record(ghost)

    def test_non_succeeded_attempt_is_rejected(self):
        attempt = self._attempt(status="running")
        with self.assertRaises(ValueError):
            self._record(attempt)

    def test_stage_must_match_attempt_purpose(self):
        attempt = self._attempt(purpose="validation")
        with self.assertRaises(ValueError):
            self._record(attempt, stage="development")

    def test_confirmation_reads_the_validation_split(self):
        attempt = self._attempt(purpose="confirmation")
        record = self._record(attempt, stage="confirmation",
                              split=self.split_validation, key="eval-conf")
        self.assertEqual(record.stage, "confirmation")
        other = self._attempt(UUID(int=9002), purpose="confirmation")
        with self.assertRaises(ValueError):
            self._record(other, stage="confirmation",
                         split=self.split_holdout, key="eval-conf-2")

    def test_duplicate_attempt_stage_is_rejected(self):
        attempt = self._attempt()
        self._record(attempt)
        with self.assertRaises(ValueError):
            self._record(attempt, key="eval-2")

    def test_duplicate_evaluation_key_is_rejected(self):
        first = self._attempt()
        second = self._attempt(UUID(int=9002))
        self._record(first, key="shared-key")
        with self.assertRaises(ValueError):
            self._record(second, key="shared-key")

    def test_invalid_input_digest_is_rejected(self):
        attempt = self._attempt()
        with self.assertRaises(ValueError):
            self.writer.record_evaluation(
                role=EVALUATOR_ROLE, workspace_id=WS1, project_id=P1,
                campaign_id=C1, experiment_id=self.experiment,
                attempt_id=attempt.id, split_id=self.split_validation,
                stage="validation", evaluation_key="eval-x",
                evaluator_build="eval/1", input_sha256="not-a-digest",
                passed=True, metrics=Metrics(0.5, 0.25, 4))

    def test_writer_is_append_only(self):
        # 0003 protects ar.evaluations with an immutable trigger; the
        # double's parity is offering no mutation surface at all.
        for name in ("update", "delete", "remove", "edit", "discard"):
            self.assertFalse(hasattr(self.writer, name), name)


# ---------------------------------------------------------------- holdout


class HoldoutParity(unittest.TestCase):
    """Protocol: persistence.protocols.HoldoutConsumptions (migration
    0007, vault.holdout_consumptions UNIQUE (workspace_id, holdout_sha256)).
    Double under test: evaluation.registry.HoldoutRegistry - the model
    the other doubles are measured against."""

    def setUp(self):
        self.store = HoldoutStore()
        self.registry = HoldoutRegistry(self.store)

    def test_consume_is_true_exactly_once_per_workspace_and_digest(self):
        self.assertTrue(self.registry.consume(WS1, DIGEST))
        self.assertFalse(self.registry.consume(WS1, DIGEST))
        self.assertFalse(self.registry.consume(WS1, DIGEST))

    def test_consumed_check_never_consumes(self):
        self.assertFalse(self.registry.consumed(WS1, DIGEST))
        self.assertTrue(self.registry.consume(WS1, DIGEST))
        self.assertTrue(self.registry.consumed(WS1, DIGEST))

    def test_same_digest_is_independent_per_workspace(self):
        self.assertTrue(self.registry.consume(WS1, DIGEST))
        self.assertTrue(self.registry.consume(WS2, DIGEST))
        self.assertFalse(self.registry.consume(WS2, DIGEST))

    def test_two_registries_over_one_store_cannot_double_consume(self):
        other = HoldoutRegistry(self.store)
        self.assertTrue(self.registry.consume(WS1, DIGEST))
        self.assertFalse(other.consume(WS1, DIGEST))
        self.assertTrue(other.consumed(WS1, DIGEST))

    def test_digest_is_canonicalized_before_uniqueness(self):
        self.assertTrue(self.registry.consume(WS1, DIGEST.upper()))
        self.assertFalse(self.registry.consume(WS1, DIGEST))

    def test_invalid_digest_is_rejected(self):
        with self.assertRaises(ValueError):
            self.registry.consume(WS1, "not-a-digest")
        with self.assertRaises(ValueError):
            self.registry.consumed(WS1, "xyz")

    @debt_pinned("Agent A (campaigns finalization) with Agent C (vault)",
                 "seam 5 #6: a vault.holdout_consumptions row is bound to a "
                 "campaign and a finalization (finalization_id NOT NULL, FK), "
                 "and ar.finalizations / vault.final_scores have no in-memory "
                 "record types at all. The registry pins only the "
                 "consumed-once core - consume() takes (workspace_id, digest) "
                 "and nothing else.")
    def test_debt_consumption_is_not_bound_to_a_finalization(self):
        params = set(inspect.signature(HoldoutRegistry.consume).parameters)
        self.assertEqual(params, {"self", "workspace_id", "digest"})


# ---------------------------------------------------------------- budget (seam 5 #1, #2)


class BudgetDivergence(unittest.TestCase):
    """Migrations 0007: ar.budget_reservations (status incl. 'uncertain')
    and ar.usage_ledger (append-only signed-delta entries).
    Double under test: campaigns.budget.BudgetLedger. Owner: Agent A."""

    def test_reserve_settle_release_counters(self):
        ledger = BudgetLedger(limit_micros=1000)
        reservation = ledger.reserve(C1, "op-1", 400)
        self.assertEqual(ledger.reserved_micros, 400)
        ledger.settle(reservation.id, 350)
        self.assertEqual((ledger.reserved_micros, ledger.spent_micros), (0, 350))
        self.assertEqual(reservation.status, "settled")

    def test_uncertain_reservation_is_never_auto_released(self):
        ledger = BudgetLedger(limit_micros=1000)
        reservation = ledger.reserve(C1, "op-1", 500)
        ledger.settle(reservation.id, 800)  # overshoot -> uncertain
        self.assertEqual(reservation.status, "uncertain")
        ledger.release_open()
        self.assertEqual(reservation.status, "uncertain")

    def test_unknown_charge_stays_reserved_until_settled(self):
        ledger = BudgetLedger(limit_micros=1000)
        reservation = ledger.reserve(C1, "op-1", 500)
        ledger.mark_uncertain(reservation.id)
        ledger.release_open()
        self.assertEqual(reservation.status, "uncertain")
        self.assertIsNone(reservation.actual_micros)
        self.assertEqual(ledger.reserved_micros, 500)
        ledger.settle(reservation.id, 120)
        self.assertEqual(reservation.status, "settled")
        self.assertEqual(ledger.reserved_micros, 0)
        self.assertEqual(ledger.spent_micros, 120)

    @debt_pinned("Agent A (campaigns)",
                 "seam 5 #2: ar.usage_ledger is an append-only log of "
                 "signed-delta entries (reserve/settle/release/adjust, "
                 "CHECK-enforced signs, unique entry_key). The double keeps "
                 "only mutable counters - the audit trail is lost at swap "
                 "time. Pinned: no entry log exists on the ledger.")
    def test_debt_budget_ledger_has_no_append_only_entry_log(self):
        ledger = BudgetLedger(limit_micros=1000)
        for name in ("entries", "entry_log", "log"):
            self.assertFalse(hasattr(ledger, name), name)


# ---------------------------------------------------------------- events (seam 5 #5)


class EventLogParity(unittest.TestCase):
    """Migration 0007 ar.campaign_events + ar.campaigns.event_sequence.
    Double under test: campaigns.events.EventLog (writer: CampaignService,
    the only writer since Slice 0 deleted the API's private log)."""

    def test_sequences_are_per_campaign_gapless_from_one(self):
        log = EventLog()
        for i in range(3):
            event = log.append(workspace_id=WS1, project_id=P1,
                               campaign_id=C1, event_type=f"e{i}")
            self.assertEqual(event.sequence, i + 1)
        other = UUID(int=3002)
        first = log.append(workspace_id=WS1, project_id=P1,
                           campaign_id=other, event_type="x")
        self.assertEqual(first.sequence, 1)
        self.assertEqual(log.last_sequence(C1), 3)
        self.assertEqual([e.sequence for e in log.events_after(C1, 1)], [2, 3])

    @debt_pinned("Agent A (campaigns)",
                 "seam 5 #5 (remainder): SQL allocates sequence by "
                 "incrementing ar.campaigns.event_sequence in the same "
                 "transaction as the state change. The double derives "
                 "sequence from its private log's length, and the Campaign "
                 "record carries no event_sequence counter - a restored or "
                 "shared log would renumber. (The writer half of #5 is "
                 "fixed: CampaignService is the only allocator.)")
    def test_debt_campaign_record_has_no_event_sequence_counter(self):
        self.assertNotIn("event_sequence", Campaign.__dataclass_fields__)


# ---------------------------------------------------------------- reports (seam 5 #7)


class ReportParity(unittest.TestCase):
    """Migration 0007 ar.reports. Double under test:
    campaigns.reporting.CampaignReport. Owner: Agent A."""

    def test_report_carries_revision_and_a_verifiable_fingerprint(self):
        # All fields passed explicitly, exactly as finalization._complete
        # issues a report - the fingerprint covers the full field set.
        report = make_report(
            campaign_id=C1, outcome="inconclusive", baseline_recall_at_10=0.5,
            winner_config=None, winner_validation_recall_at_10=None,
            winner_holdout_recall_at_10=None, baseline_holdout_recall_at_10=None,
            minimum_gain=0.05, spent_micros=100, revision=3)
        self.assertEqual(report.revision, 3)
        self.assertTrue(report.verify_fingerprint())

    @debt_pinned("Agent A (campaigns)",
                 "seam 5 #7: ar.reports requires report_artifact_id and "
                 "manifest_artifact_id (both NOT NULL FKs to ar.artifacts) "
                 "and finalization_id (NOT NULL in effect: required iff "
                 "outcome = 'verified_improvement'). CampaignReport has "
                 "none of the three, so it cannot be persisted as-is.")
    def test_debt_report_lacks_artifact_and_finalization_fields(self):
        for field in ("report_artifact_id", "manifest_artifact_id",
                      "finalization_id"):
            self.assertNotIn(field, CampaignReport.model_fields)


# ---------------------------------------------------------------- findings (seam 5 #8)


class FindingVocabularyParity(unittest.TestCase):
    """Migration 0006 ar.research_findings. Double under test:
    knowledge.findings.Finding. Agent D's C-7 rework landed while this
    suite was being written: kind, citations and the evaluation_id
    rule now match the SQL CHECK - those are PASS tests below. One
    residual divergence (campaign binding) remains as pinned debt."""

    def test_finding_requires_a_known_kind_and_a_citation(self):
        with self.assertRaises(ValueError):
            Finding("f-1", "run-1", "It worked", "succeeded",
                    sources=(FindingSource("src-1"),))
        with self.assertRaises(ValueError):
            Finding("f-1", "run-1", "It worked", "observation")
        finding = Finding("f-1", "run-1", "It worked", "observation",
                          sources=(FindingSource("src-1"),))
        self.assertEqual(finding.kind, "observation")

    def test_verified_and_negative_kinds_require_an_evaluation_id(self):
        # The 0006 CHECK, enforced in the double exactly as in SQL:
        # kind IN ('verified_result','negative_result') => evaluation_id.
        for kind in ("verified_result", "negative_result"):
            with self.assertRaises(ValueError):
                Finding("f-1", "run-1", "Claim", kind,
                        sources=(FindingSource("src-1"),))
            finding = Finding("f-1", "run-1", "Claim", kind,
                              sources=(FindingSource("src-1"),),
                              evaluation_id="eval-1")
            self.assertEqual(finding.evaluation_id, "eval-1")

    def test_legacy_outcome_shape_is_not_a_constructor_input(self):
        with self.assertRaises(TypeError):
            Finding("f-1", "run-1", "It worked", "observation",
                    sources=(FindingSource("src-1"),), outcome="succeeded")

    @debt_pinned("Agent D (knowledge)",
                 "seam 5 #8 (residual): ar.research_findings is keyed by "
                 "(workspace, project, campaign, id) with campaign_id NOT "
                 "NULL - a finding belongs to a campaign. The double's "
                 "Finding still carries only a free-text run_ref and no "
                 "campaign_id, so the campaign binding exists nowhere in "
                 "the in-memory record.")
    def test_debt_finding_has_no_campaign_binding(self):
        self.assertNotIn("campaign_id", Finding.__dataclass_fields__)


# ---------------------------------------------------------------- outbox (seam 5 #9, #10)


class OutboxParity(unittest.TestCase):
    """Protocol: persistence.protocols.OutboxStore (migration 0006,
    ar.outbox_events). Double under test: knowledge.findings.FindingOutbox.
    Owner: Agent D (knowledge)."""

    def setUp(self):
        self.scope = Scope(workspace_id=WS1, project_id=P1)
        self.outbox = FindingOutbox(KnowledgeIndex())

    @staticmethod
    def _finding(summary, revision=1):
        return Finding("f-1", "exp-1", summary, "observation",
                       sources=(FindingSource("src-1"),), revision=revision)

    def test_recording_the_identical_finding_is_one_event_processed_once(self):
        finding = self._finding("Original wording")
        self.outbox.record(self.scope, finding)
        self.outbox.record(self.scope, finding)
        self.assertEqual(self.outbox.pending_count, 1)
        self.assertEqual(self.outbox.process(), 1)
        self.assertEqual(self.outbox.process(), 0)

    def test_summary_edit_at_same_revision_is_the_same_event(self):
        # Seam 5 #9, closed by Agent D: the event id is now the 0006
        # key (workspace, project, event_type, aggregate_id,
        # aggregate_version) - content lives in the payload, not the
        # identity. Re-recording the identity with different content
        # is rejected, exactly as the SQL identity protection rejects
        # it; a content change must bump the revision.
        self.outbox.record(self.scope, self._finding("Original wording"))
        with self.assertRaises(ValueError):
            self.outbox.record(self.scope, self._finding("Edited wording"))
        self.assertEqual(self.outbox.pending_count, 1)
        self.outbox.record(self.scope, self._finding("Edited wording", revision=2))
        self.assertEqual(self.outbox.pending_count, 2)

    @debt_pinned("Agent D (knowledge)",
                 "seam 5 #10: ar.outbox_events has a claim lifecycle - "
                 "status pending/publishing/published/failed, lease_owner, "
                 "lease_until, fencing_token, attempt_count - so publishers "
                 "claim, ack and fail under fencing. The double's "
                 "OutboxEvent carries identity + payload but no lifecycle "
                 "fields, and FindingOutbox.process() is a synchronous "
                 "drain with no claim/ack/fail surface.")
    def test_debt_outbox_has_no_claim_ack_lifecycle(self):
        self.assertEqual(set(OutboxEvent.__dataclass_fields__),
                         {"event_id", "scope", "finding", "event_type",
                          "payload"})
        for name in ("claim", "ack", "fail"):
            self.assertFalse(hasattr(FindingOutbox, name), name)


# ---------------------------------------------------------------- protocol shape


class ProtocolShape(unittest.TestCase):
    """The contracts themselves: one definition per store, and the
    persistence protocols cover the stores this slice owns."""

    def test_task_store_definitions_agree(self):
        # agents.store.ResearchTaskStore is the M3 precedent;
        # persistence.protocols.TaskStore restates it for the
        # persistence-facing contract. They must not drift apart.
        self.assertEqual(_methods(protocols.TaskStore),
                         _methods(ResearchTaskStore))

    def test_protocols_cover_the_stores(self):
        for name in ("TaskStore", "JobQueue", "EvaluationWriter",
                     "HoldoutConsumptions", "OutboxStore"):
            self.assertTrue(hasattr(protocols, name), name)


if __name__ == "__main__":
    unittest.main()
