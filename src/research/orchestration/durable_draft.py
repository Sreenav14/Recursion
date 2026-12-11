"""Run bounded research rounds against evaluator-produced development evidence."""

import json
import re
from decimal import Decimal
from uuid import UUID, uuid5

from ..agents.contracts import (
    AgentSpec, BaselineEvidence, DevelopmentExperimentEvidence, DevelopmentFindingEvidence, DevelopmentSourceExcerpt,
    ResearchPlan, ResearchScope, RetrievalEvidence, RetrievalMiss, SpecialistFinding,
)
from ..agents.factory import BudgetExceeded, create_tasks
from ..agents.store import TaskUnavailable
from ..experiments.config import CandidateConfig
from ..experiments.local_word_vectors import SEMANTIC_PROTOCOL_PREFIX
from ..experiments.opensearch import OpenSearchError
from ..intelligence.gateway import GatewayRequest
from ..intelligence.gateway_errors import GatewayError
from ..kernel import fingerprint
from ..knowledge.project_evidence import search_project_findings, search_project_sources
from ..persistence.jobs import PostgresJobs
from ..persistence.research_calls import DraftResearchStopped, PostgresResearchCalls
from ..persistence.tasks import PostgresResearchTasks
from .checkpoints import invoke_or_resume, thread_config
from .research_coordinator import work_stop_reason
from .research import build_research_graph


def work_draft_research(connect, connect_tasks, scope, runtime, *, knowledge_index=None, checkpointer=None):
    """Serialize research runs per project while allowing API and evaluator progress."""
    ids = scope.workspace_id, scope.project_id
    lock = f"draft-research:{ids[0]}:{ids[1]}"
    with connect() as guard:
        if guard.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (lock,)).fetchone() != (True,):
            return False
        jobs = PostgresJobs(connect, scope)
        with jobs._transaction() as cursor:
            _expire_draft_research(cursor, ids)
            cursor.execute("""
                SELECT c.id, c.objective, c.row_version, c.baseline_experiment_id,
                    p.operator_version, p.minimum_gain, c.max_experiments - c.experiments_admitted,
                    r.run_id, r.rounds_completed, r.max_rounds, v.status, v.result, r.control_version, r.results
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
        _advance(jobs, connect, connect_tasks, scope, runtime, row, knowledge_index=knowledge_index,
                 checkpointer=checkpointer)
        return True


def _development_selection(review, minimum_gain):
    rows = review["experiments"]
    baseline = next(item for item in rows if item["kind"] == "baseline")
    eligible = [item for item in rows if item.get("eligible") is True]
    best = max(eligible, default=baseline,
               key=lambda item: (item["recall_at_10"], item["mrr_at_10"], item["experiment_id"]))
    met = (baseline.get("eligible") is True and best.get("eligible") is True
           and Decimal(str(best["recall_at_10"])) - Decimal(str(baseline["recall_at_10"])) > Decimal(str(minimum_gain)))
    return baseline, best, met


def _pin_round(jobs, identity, revision, round_number, control_version, digest):
    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT r.active_round_input_sha256 FROM ar.draft_research r
            JOIN ar.campaigns c ON (c.workspace_id, c.project_id, c.id) =
                (r.workspace_id, r.project_id, r.campaign_id)
            WHERE (r.workspace_id, r.project_id, r.campaign_id) = (%s, %s, %s)
                AND r.status = 'running' AND c.status = 'draft' AND c.row_version = %s
                AND r.rounds_completed = %s AND r.control_version = %s
                AND (r.work_deadline IS NULL OR r.work_deadline > clock_timestamp())
            FOR UPDATE OF c, r
        """, (*identity, revision, round_number, control_version))
        current = cursor.fetchone()
        if current is None:
            return False
        if current[0] == digest:
            return True
        if current[0] is not None:
            raise DraftResearchStopped("round_inputs_changed")
        cursor.execute("""
            UPDATE ar.draft_research SET active_round_input_sha256 = %s
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
        """, (digest, *identity))
        return True


def _advance(jobs, connect, connect_tasks, scope, runtime, row, *, knowledge_index=None, checkpointer=None):
    (campaign, objective, revision, baseline_id, operator, minimum_gain, remaining,
     run, number, maximum, status, review, control_version, previous_rounds) = row
    identity = scope.workspace_id, scope.project_id, campaign
    if status is None:
        with jobs._transaction() as cursor:
            queue_review(cursor, identity, revision)
        return
    if status == "failed":
        _stop(jobs, identity, control_version, "development_review_failed", failed=True)
        return
    baseline, best, target_met = _development_selection(review, minimum_gain)
    if target_met:
        _stop(jobs, identity, control_version, "development_target_met")
        return
    limit = work_stop_reason(used=number, limit=maximum, limit_reason="round_limit") or (
        work_stop_reason(used=0, limit=remaining, limit_reason="candidate_limit"))
    if limit:
        _stop(jobs, identity, control_version, limit)
        return

    research_scope = ResearchScope(workspace_id=scope.workspace_id, project_id=scope.project_id, campaign_id=campaign)
    round_id = uuid5(run, str(number + 1))
    calls = PostgresResearchCalls(connect, scope, campaign, runtime, control_version=control_version)
    examples = best.get("examples", review["examples"] if best is baseline else [])
    cited = {item["source_version_id"]: item["content_sha256"] for example in examples
             for item in (*example["retrieved"], *example["missed"]) if "content_sha256" in item}
    tasks = PostgresResearchTasks(connect_tasks, model_provider="litellm", prompt_version="draft-research-v1",
                                  policy_version="draft-research-v1", durable_draft=True, cited_versions=cited,
                                  control_version=control_version)
    evidence = BaselineEvidence(**{name: best[name] for name in ("recall_at_10", "mrr_at_10", "question_count")})
    baseline_config = CandidateConfig.model_validate(best["config"])
    retrieval = RetrievalEvidence(baseline_config=baseline_config, misses=[
        RetrievalMiss(query_id=example["query_id"], query=example["query"][:500],
                      retrieved_document_ids=[item["document_id"] for item in example["retrieved"][:10]],
                      missed_document_ids=[item["document_id"] for item in example["missed"][:10]])
        for example in examples
    ]) if examples else None
    semantic = operator.startswith(SEMANTIC_PROTOCOL_PREFIX)
    modes = "BM25, vector, or hybrid" if semantic else "BM25"
    feedback = (
        f"Round {number + 1}. Development Recall@10 {best['recall_at_10']:.4f}, "
        f"MRR@10 {best['mrr_at_10']:.4f}. Reference configuration {baseline_config.fingerprint()}: "
        f"{baseline_config.retrieval_mode}, b={baseline_config.bm25_b}, RRF k={baseline_config.rrf_k}, "
        f"chunk size={baseline_config.chunk_size}, "
        f"overlap={best['config']['chunk_overlap']}. Propose a distinct {modes} configuration. "
        "Grant one tool per specialist from get_baseline, get_experiment_history, get_evaluation_failures, "
        "search_knowledge (active project evidence), get_source_excerpt (source ID in context_topics), "
        "or search_findings (development findings only). "
    )
    prompt = feedback + objective[:1000 - len(feedback)]
    allowed_tools = frozenset({"get_baseline", "get_experiment_history", "get_evaluation_failures",
                               "search_knowledge", "get_source_excerpt", "search_findings"})
    history = [
        DevelopmentExperimentEvidence.model_validate({
            field: item.get(field) for field in DevelopmentExperimentEvidence.model_fields
        })
        for item in review["experiments"][:10]
    ]
    sources = _active_development_sources(jobs, identity, review.get("source_excerpts", ()))
    findings = [DevelopmentFindingEvidence(round=record["round"], task_id=task, summary=value["summary"])
                for record in previous_rounds for task, value in sorted(record["findings"].items())]
    specialist_max_tokens = 2000
    plan_token_budget = 6000

    def plan(text, baseline_metrics):
        return calls.invoke(runtime.plan_route_id, f"research:{round_id}:plan",
                            GatewayRequest(kind="plan", objective=text, baseline=baseline_metrics), ResearchPlan)

    def specialist(task, baseline_metrics):
        task = _attach_development_tool(task, research_scope, history, retrieval, sources, findings)
        query = " ".join(task.spec.context_topics or [task.spec.objective])[:500]
        if "search_findings" in task.spec.tool_names:
            task = task.model_copy(update={"project_findings": search_project_findings(jobs, research_scope, query)})
        try:
            if knowledge_index is not None and "search_knowledge" in task.spec.tool_names:
                retrieved = search_project_sources(jobs, research_scope, knowledge_index, query)
                if retrieved:
                    task = task.model_copy(update={"development_sources": retrieved})
            if knowledge_index is not None and "get_source_excerpt" in task.spec.tool_names:
                for topic in task.spec.context_topics:
                    try:
                        source_id = UUID(topic)
                    except ValueError:
                        continue
                    retrieved = search_project_sources(jobs, research_scope, knowledge_index, query, source_id=source_id)
                    if retrieved:
                        task = task.model_copy(update={"development_sources": retrieved})
                    break
        except OpenSearchError:
            raise DraftResearchStopped("research_evidence_unavailable") from None
        return calls.invoke(runtime.specialist_route_by_logical_model[task.model_id],
                            f"research:{round_id}:task:{task.id}",
                            GatewayRequest(kind="specialist", task=task, baseline=baseline_metrics), SpecialistFinding)

    try:
        plan_request = GatewayRequest(kind="plan", objective=prompt, baseline=evidence)
        digest = fingerprint({
            "version": 1, "round": str(round_id), "revision": revision, "operator": operator,
            "reference": best["experiment_id"], "plan": runtime.gateway.operation_digest(runtime.plan_route_id, plan_request),
            "profiles": runtime.model_profiles, "specialist_routes": runtime.specialist_route_by_logical_model,
            "tools": sorted(allowed_tools), "specialist_tokens": specialist_max_tokens, "plan_tokens": plan_token_budget,
            "source_versions": cited, "development_evidence": retrieval.model_dump(mode="json") if retrieval else None,
            "development_history": [item.model_dump(mode="json") for item in history],
            "development_sources": [item.model_dump(mode="json") for item in sources],
            "development_findings": [item.model_dump(mode="json") for item in findings],
            "project_knowledge_enabled": knowledge_index is not None,
        })
        if not _pin_round(jobs, identity, revision, number, control_version, digest):
            return
        graph = build_research_graph(
            scope=research_scope, run_id=round_id, objective=prompt, baseline=evidence,
            plan_research=plan, run_specialist=specialist, model_profiles=runtime.model_profiles,
            allowed_tools=allowed_tools, specialist_max_tokens=specialist_max_tokens,
            plan_token_budget=plan_token_budget, task_store=tasks, checkpointer=checkpointer,
        )
        computed = invoke_or_resume(graph, thread_config(round_id), {"results": {}})["results"]
        followup = _followup(tasks, research_scope, round_id, computed, runtime.model_profiles, specialist, evidence)
    except DraftResearchStopped as error:
        if str(error) == "research_paused":
            return
        if str(error) == "wall_time_limit":
            with jobs._transaction() as cursor:
                _expire_draft_research(cursor, identity[:2], campaign)
            return
        if error.retry_at is not None or str(error) in ("quota_exhausted", "quota_unconfigured"):
            with jobs._transaction() as cursor:
                cursor.execute("""
                    UPDATE ar.draft_research SET status = %s, wait_reason = %s, next_eligible_at = %s
                    WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                        AND status = 'running' AND control_version = %s
                """, ("running" if error.retry_at else "paused", str(error), error.retry_at, *identity, control_version))
            return
        _stop(jobs, identity, control_version, str(error), failed=True)
        return
    except (BudgetExceeded, TaskUnavailable, ValueError):
        _stop(jobs, identity, control_version, "research_plan_rejected", failed=True)
        return
    except GatewayError:
        _stop(jobs, identity, control_version, "model_request_failed", failed=True)
        return

    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT c.status, c.row_version, r.status, r.control_version, r.work_deadline <= clock_timestamp()
            FROM ar.campaigns c
            JOIN ar.draft_research r ON (r.workspace_id, r.project_id, r.campaign_id) =
                (c.workspace_id, c.project_id, c.id)
            WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s) FOR UPDATE OF c, r
        """, identity)
        current = cursor.fetchone()
        if current is None or current[:4] != ("draft", revision, "running", control_version):
            return
        if current[4]:
            _expire_draft_research(cursor, identity[:2], campaign)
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
                wait_reason = NULL, next_eligible_at = NULL, active_round_input_sha256 = NULL
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND status = 'running'
        """, (json.dumps([{"round": number + 1, "input_sha256": digest, "added_candidates": inserted, "findings": computed,
                          "followup": followup}]),
              "running" if inserted else "completed", None if inserted else "no_new_candidates", *identity))
        if inserted:
            cursor.execute("""
                UPDATE ar.campaigns SET experiments_admitted = experiments_admitted + %s,
                    row_version = row_version + 1, updated_at = clock_timestamp()
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (inserted, *identity))
            queue_review(cursor, identity, revision + 1)


def _active_development_sources(jobs, identity, excerpts):
    candidates = [DevelopmentSourceExcerpt.model_validate(row) for row in excerpts[:24]]
    if not candidates:
        return []
    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT doc.source_id, doc.source_version_id
            FROM ar.campaigns c
            JOIN ar.evaluation_protocols p ON (p.workspace_id, p.project_id, p.id) =
                (c.workspace_id, c.project_id, c.protocol_id)
            JOIN ar.dataset_versions d ON (d.workspace_id, d.project_id, d.id) =
                (p.workspace_id, p.project_id, p.dataset_version_id)
            JOIN ar.corpus_documents doc ON (doc.workspace_id, doc.project_id, doc.corpus_version_id) =
                (d.workspace_id, d.project_id, d.corpus_version_id)
            JOIN ar.sources source ON (source.workspace_id, source.project_id, source.id) =
                (doc.workspace_id, doc.project_id, doc.source_id)
            JOIN ar.source_versions version ON (version.workspace_id, version.project_id, version.id) =
                (doc.workspace_id, doc.project_id, doc.source_version_id)
            JOIN ar.projects project ON (project.workspace_id, project.id) = (c.workspace_id, c.project_id)
            WHERE (c.workspace_id, c.project_id, c.id) = (%s, %s, %s)
                AND c.status = 'draft' AND project.status = 'active' AND source.status = 'active'
                AND version.status = 'ready' AND version.id = ANY(%s::uuid[])
        """, (*identity, [item.source_version_id for item in candidates]))
        active = set(cursor.fetchall())
    return [item for item in candidates if (item.document_id, item.source_version_id) in active]


def _attach_development_tool(task, scope, history, failures, sources=(), findings=()):
    if task.scope != scope or len(task.spec.tool_names) > task.spec.max_tool_calls:
        raise ValueError("Development evidence requires the active task grant and campaign scope.")
    names = task.spec.tool_names
    topics = task.spec.context_topics
    terms = set(re.findall(r"\w+", " ".join(topics or [task.spec.objective]).casefold()))

    def words(text):
        return set(re.findall(r"\w+", text.casefold()))

    def matching(records, text):
        scored = [(len(terms & words(text(item))), item) for item in records]
        return [item for score, item in sorted(scored, key=lambda value: -value[0]) if score][:5]

    excerpts = None
    if "search_knowledge" in names:
        excerpts = matching(sources, lambda item: f"{item.name} {item.excerpt}")
    if "get_source_excerpt" in names:
        excerpts = [item for item in sources if str(item.document_id) in topics
                    or str(item.source_version_id) in topics][:1]
    return task.model_copy(update={
        "development_history": history if "get_experiment_history" in names else None,
        "retrieval_evidence": failures if "get_evaluation_failures" in names else None,
        "development_sources": excerpts,
        "development_findings": matching(findings, lambda item: item.summary) if "search_findings" in names else None,
    })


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
        SELECT r.workspace_id, r.project_id, r.campaign_id, c.row_version, 'queued'
        FROM ar.draft_research r JOIN ar.campaigns c
          ON (c.workspace_id, c.project_id, c.id) = (r.workspace_id, r.project_id, r.campaign_id)
        WHERE (r.workspace_id, r.project_id, r.campaign_id) = (%s, %s, %s)
            AND c.row_version = %s AND c.status = 'draft' AND r.status = 'running'
            AND (r.work_deadline IS NULL OR r.work_deadline > clock_timestamp())
        FOR SHARE OF c, r
        ON CONFLICT DO NOTHING
    """, (*identity, revision))


def _expire_draft_research(cursor, scope_ids, campaign=None):
    cursor.execute("""
        UPDATE ar.draft_research SET status = 'completed', stop_reason = 'wall_time_limit', wait_reason = NULL,
            next_eligible_at = NULL, control_version = control_version + 1
        WHERE (workspace_id, project_id) = (%s, %s)
            AND (%s::uuid IS NULL OR campaign_id = %s)
            AND work_deadline <= clock_timestamp() AND status IN ('running', 'paused')
        RETURNING campaign_id, control_version
    """, (*scope_ids, campaign, campaign))
    for expired, version in cursor.fetchall():
        cursor.execute("SELECT ar.cancel_draft_tasks(%s, %s, %s, %s)", (*scope_ids, expired, version))


def _stop(jobs, identity, control_version, reason, *, failed=False):
    with jobs._transaction() as cursor:
        _expire_draft_research(cursor, identity[:2], identity[2])
        cursor.execute("""
            UPDATE ar.draft_research SET status = %s, stop_reason = %s, wait_reason = NULL, next_eligible_at = NULL
            WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                AND status = 'running' AND control_version = %s
        """, ("failed" if failed else "completed", reason, *identity, control_version))
