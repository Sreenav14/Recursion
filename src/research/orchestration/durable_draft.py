"""Run bounded research rounds against evaluator-produced development evidence."""

import json
from decimal import Decimal
from uuid import uuid5

from ..agents.contracts import (
    AgentSpec, BaselineEvidence, ResearchPlan, ResearchScope, RetrievalEvidence, RetrievalMiss, SpecialistFinding,
)
from ..agents.factory import BudgetExceeded, create_tasks
from ..agents.store import TaskUnavailable
from ..experiments.config import CandidateConfig
from ..experiments.local_word_vectors import SEMANTIC_PROTOCOL_PREFIX
from ..intelligence.gateway import GatewayRequest
from ..persistence.jobs import PostgresJobs
from ..persistence.research_calls import DraftResearchStopped, PostgresResearchCalls
from ..persistence.tasks import PostgresResearchTasks
from .checkpoints import thread_config
from .research import build_research_graph


def work_draft_research(connect, connect_tasks, scope, runtime):
    """Serialize research runs per project while allowing API and evaluator progress."""
    ids = scope.workspace_id, scope.project_id
    lock = f"draft-research:{ids[0]}:{ids[1]}"
    with connect() as guard:
        if guard.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (lock,)).fetchone() != (True,):
            return False
        jobs = PostgresJobs(connect, scope)
        with jobs._transaction() as cursor:
            cursor.execute("""
                SELECT c.id, c.objective, c.row_version, c.baseline_experiment_id,
                    p.operator_version, p.minimum_gain, c.max_experiments - c.experiments_admitted,
                    r.run_id, r.rounds_completed, r.max_rounds, v.status, v.result
                FROM ar.draft_research r
                JOIN ar.campaigns c ON (c.workspace_id, c.project_id, c.id) =
                    (r.workspace_id, r.project_id, r.campaign_id)
                JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                    (c.workspace_id, c.project_id, c.protocol_id)
                LEFT JOIN ar.development_reviews v ON (v.workspace_id, v.project_id, v.campaign_id, v.revision) =
                    (c.workspace_id, c.project_id, c.id, c.row_version)
                WHERE (r.workspace_id, r.project_id) = (%s, %s)
                    AND r.status = 'running' AND c.status = 'draft'
                    AND (r.next_eligible_at IS NULL OR r.next_eligible_at <= clock_timestamp())
                    AND v.status IS DISTINCT FROM 'queued'
                ORDER BY r.created_at, c.id LIMIT 1
            """, ids)
            row = cursor.fetchone()
        if row is None:
            return False
        _advance(jobs, connect, connect_tasks, scope, runtime, row)
        return True


def _advance(jobs, connect, connect_tasks, scope, runtime, row):
    campaign, objective, revision, baseline_id, operator, minimum_gain, remaining, run, number, maximum, status, review = row
    identity = scope.workspace_id, scope.project_id, campaign
    if status is None:
        with jobs._transaction() as cursor:
            queue_review(cursor, identity, revision)
        return
    if status == "failed":
        _stop(jobs, identity, "development_review_failed", failed=True)
        return
    baseline = next(item for item in review["experiments"] if item["kind"] == "baseline")
    best = max(review["experiments"], key=lambda item: (item["recall_at_10"], item["mrr_at_10"], item["experiment_id"]))
    if Decimal(str(best["recall_at_10"])) - Decimal(str(baseline["recall_at_10"])) > Decimal(str(minimum_gain)):
        _stop(jobs, identity, "development_target_met")
        return
    if number >= maximum or remaining <= 0:
        _stop(jobs, identity, "round_limit" if number >= maximum else "candidate_limit")
        return

    research_scope = ResearchScope(workspace_id=scope.workspace_id, project_id=scope.project_id, campaign_id=campaign)
    round_id = uuid5(run, str(number + 1))
    calls = PostgresResearchCalls(connect, scope, campaign, runtime)
    cited = {item["source_version_id"]: item["content_sha256"] for example in review["examples"]
             for item in (*example["retrieved"], *example["missed"]) if "content_sha256" in item}
    tasks = PostgresResearchTasks(connect_tasks, model_provider="litellm", prompt_version="draft-research-v1",
                                  policy_version="draft-research-v1", durable_draft=True, cited_versions=cited)
    evidence = BaselineEvidence(**{name: best[name] for name in ("recall_at_10", "mrr_at_10", "question_count")})
    baseline_config = CandidateConfig.model_validate(baseline["config"])
    retrieval = RetrievalEvidence(baseline_config=baseline_config, misses=[
        RetrievalMiss(query_id=example["query_id"], query=example["query"],
                      retrieved_document_ids=[item["document_id"] for item in example["retrieved"]],
                      missed_document_ids=[item["document_id"] for item in example["missed"]])
        for example in review["examples"]
    ]) if review["examples"] else None
    semantic = operator.startswith(SEMANTIC_PROTOCOL_PREFIX)
    modes = "BM25, vector, or hybrid" if semantic else "BM25"
    feedback = (
        f"Round {number + 1}. Development Recall@10 {best['recall_at_10']:.4f}, "
        f"MRR@10 {best['mrr_at_10']:.4f}. Best measured settings: "
        f"b={best['config']['bm25_b']}, chunk size={best['config']['chunk_size']}, "
        f"overlap={best['config']['chunk_overlap']}. Propose a distinct {modes} configuration. "
    )
    prompt = feedback + objective[:1000 - len(feedback)]

    def plan(text, baseline_metrics):
        return calls.invoke(runtime.plan_route_id, f"research:{round_id}:plan",
                            GatewayRequest(kind="plan", objective=text, baseline=baseline_metrics), ResearchPlan)

    def specialist(task, baseline_metrics):
        return calls.invoke(runtime.specialist_route_by_logical_model[task.model_id],
                            f"research:{round_id}:task:{task.id}",
                            GatewayRequest(kind="specialist", task=task, baseline=baseline_metrics), SpecialistFinding)

    graph = build_research_graph(
        scope=research_scope, run_id=round_id, objective=prompt, baseline=evidence,
        plan_research=plan, run_specialist=specialist, model_profiles=runtime.model_profiles,
        allowed_tools=frozenset({"get_baseline"}), specialist_max_tokens=2000,
        plan_token_budget=6000, task_store=tasks, retrieval_evidence=retrieval,
    )
    try:
        computed = graph.invoke({"results": {}}, {**thread_config(round_id), "max_concurrency": 3})["results"]
        followup = _followup(tasks, research_scope, round_id, computed, runtime.model_profiles, specialist, evidence)
    except DraftResearchStopped as error:
        if str(error) == "research_paused":
            return
        if error.retry_at is not None or str(error) in ("quota_exhausted", "quota_unconfigured"):
            with jobs._transaction() as cursor:
                cursor.execute("""
                    UPDATE ar.draft_research SET status = %s, wait_reason = %s, next_eligible_at = %s
                    WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND status = 'running'
                """, ("running" if error.retry_at else "paused", str(error), error.retry_at, *identity))
            return
        _stop(jobs, identity, str(error), failed=True)
        return
    except (BudgetExceeded, TaskUnavailable, ValueError):
        _stop(jobs, identity, "research_plan_rejected", failed=True)
        return

    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT c.status, c.row_version, r.status FROM ar.campaigns c
            JOIN ar.draft_research r ON (r.workspace_id, r.project_id, r.campaign_id) =
                (c.workspace_id, c.project_id, c.id)
            WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s) FOR UPDATE OF c, r
        """, identity)
        if cursor.fetchone() != ("draft", revision, "running"):
            return
        inserted = 0
        for task_id, finding in sorted(computed.items()):
            proposal = finding["proposed_config"]
            if not isinstance(proposal, dict) or inserted >= remaining:
                continue
            config = CandidateConfig.model_validate(proposal)
            if config.retrieval_mode != "bm25" and not semantic:
                continue
            if config.retrieval_mode == "vector" and config.bm25_b != 0.75:
                continue
            cursor.execute("""
                INSERT INTO ar.experiments (workspace_id, project_id, campaign_id, parent_experiment_id,
                    kind, operator_provenance, configuration, config_schema_version, fingerprint, status)
                VALUES (%s, %s, %s, %s, 'candidate', %s::jsonb, %s::jsonb, 1, %s, 'validated')
                ON CONFLICT (workspace_id, project_id, campaign_id, fingerprint) DO NOTHING RETURNING id
            """, (*identity, baseline_id,
                  json.dumps({"kind": "registered_operator", "operator_version": operator, "task_id": task_id}),
                  config.model_dump_json(), config.fingerprint()))
            if cursor.fetchone() is not None:
                inserted += 1
        cursor.execute("""
            UPDATE ar.draft_research SET rounds_completed = rounds_completed + 1,
                results = results || %s::jsonb, status = %s, stop_reason = %s,
                wait_reason = NULL, next_eligible_at = NULL
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND status = 'running'
        """, (json.dumps([{"round": number + 1, "added_candidates": inserted, "findings": computed,
                          "followup": followup}]),
              "running" if inserted else "completed", None if inserted else "no_new_candidates", *identity))
        if inserted:
            cursor.execute("""
                UPDATE ar.campaigns SET experiments_admitted = experiments_admitted + %s,
                    row_version = row_version + 1, updated_at = clock_timestamp()
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (inserted, *identity))
            queue_review(cursor, identity, revision + 1)


def _followup(store, scope, round_id, results, profiles, specialist, evidence):
    requested = [(task_id, result) for task_id, result in sorted(results.items()) if result.get("followup")]
    if not requested:
        return None
    parents = store.load_tasks(scope, round_id)
    by_id = {str(task.id): task for task in parents}
    child_id = uuid5(round_id, "followup")
    for parent_key, finding in requested:
        parent = by_id[parent_key]
        spec = AgentSpec.model_validate(finding["followup"])
        context = f"Parent finding: {finding['summary'][:350]}\n"
        spec = spec.model_copy(update={"objective": context + spec.objective[:1000 - len(context)]})
        try:
            [child] = create_tasks(
                ResearchPlan(specialists=[spec]), scope, child_id, profiles,
                frozenset(parent.spec.tool_names), 6000,
                reserved_tokens=sum(task.spec.max_output_tokens for task in parents),
                max_tool_calls=parent.spec.max_tool_calls,
            )
        except ValueError:
            continue
        child = child.model_copy(update={"parent_task_id": parent.id, "retrieval_evidence": parent.retrieval_evidence})
        store.register_tasks(scope, child_id, [child])
        review = store.claim_task(child)
        if review is None:
            review = specialist(child, evidence if "get_baseline" in child.spec.tool_names else None)
            store.complete_task(child, review)
        results[str(child.id)] = {
            "agent_id": str(child.agent_id), "status": "completed", "summary": review.summary,
            "proposed_config": review.model_dump(mode="json")["proposed_config"],
        }
        return {"status": "completed", "task_id": str(child.id), "parent_task_id": parent_key,
                "unselected_requests": len(requested) - 1, "nested_request_rejected": review.followup is not None}
    return {"status": "rejected", "reason": "policy_or_budget", "requests": len(requested)}


def queue_review(cursor, identity, revision):
    cursor.execute("""
        INSERT INTO ar.development_reviews (workspace_id, project_id, campaign_id, revision, status)
        VALUES (%s, %s, %s, %s, 'queued') ON CONFLICT DO NOTHING
    """, (*identity, revision))


def _stop(jobs, identity, reason, *, failed=False):
    with jobs._transaction() as cursor:
        cursor.execute("""
            UPDATE ar.draft_research SET status = %s, stop_reason = %s, wait_reason = NULL, next_eligible_at = NULL
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND status = 'running'
        """, ("failed" if failed else "completed", reason, *identity))
