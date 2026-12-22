"""Durable objective model admission through the existing provider controls."""

import json
from dataclasses import asdict
from types import SimpleNamespace
from typing import Callable, Literal
from uuid import UUID, uuid5

from ..agents.resource_allocation import AgentResources
from ..intelligence.gateway_errors import (
    ObjectiveBudgetGate, ObjectiveModelBudgetExceeded, OperationMismatchError, OperationUncertainError, PolicyDeniedError,
    ProviderRateLimit, RejectedModelResponse, RETRYABLE_RESPONSE_REASONS, RouteIneligibleError,
)
from ..intelligence.litellm_adapter import LiteLLMRequestError
from ..intelligence.postgres_quota import TOKEN_DIMENSIONS, lock_request_token_windows, settled_units
from ..intelligence.pricing import quote as price_quote
from ..intelligence.provider_approval import require_metered_objective_rate, require_verified_zero_rate
from ..kernel import fingerprint
from ..kernel.research_contracts import ObjectiveModelBudget


ObjectRevisionDispatchStage = Literal["revision_provider_preflight", "revision_durable_admission", "revision_gateway"]


class ObjectiveModelPaused(RuntimeError):
    """An admitted objective can resume from its completed operation receipts."""


def _approved_specialist_identity(plan_id, operation, assignment, *, max_iterations):
    # The objective orchestrator issues at most three initial specialists and
    # at most one follow-up per iteration. Retries retain the same task UUID.
    valid_ids = {str(uuid5(plan_id, f"objective-specialist:{index}")) for index in range(3 + max_iterations)}
    assignment_id = assignment.get("id") if type(assignment) is dict else None
    if (type(assignment_id) is not str or assignment_id not in valid_ids
            or operation not in (assignment_id, f"{assignment_id}:concise")):
        raise PolicyDeniedError("The model request is missing its approved objective specialist identity.")
    return assignment_id


def _validate_aggregate_request_budget(limits, payload, *, local, metered, registered_revision,
                                       count, tokens, estimated_tokens):
    automatic = (payload.get("automatic_restricted_execution") is True
                 and payload.get("python_evaluation_draft") is True)
    runtime_sha = payload.get("model_runtime_sha256")
    investigation = (
        isinstance(runtime_sha, str) and bool(runtime_sha)
        and payload.get("local_investigation_metered_pin") == fingerprint({
            "type": "python-plan-metered-consent-v1", "runtime_sha256": runtime_sha
        }) and payload.get("automatic_restricted_execution") is not True
        and payload.get("python_evaluation_draft") is not True
    )
    if limits.local_aggregate_opt_out and not (
        local and metered and (automatic or investigation) and limits.max_calls is not None
        and limits.specialist_budget is None and not registered_revision
    ):
        raise PolicyDeniedError("This model operation has no exact local opt-out authorization.")
    if not limits.disable_aggregate_call_cap and limits.max_calls is not None and count >= limits.max_calls:
        raise ObjectiveModelBudgetExceeded("The objective model request or token budget is exhausted.",
                                           gate=ObjectiveBudgetGate.AGGREGATE_CALLS)
    if not limits.disable_aggregate_token_cap and tokens + estimated_tokens > limits.max_tokens:
        raise ObjectiveModelBudgetExceeded("The objective model request or token budget is exhausted.",
                                           gate=ObjectiveBudgetGate.AGGREGATE_TOKENS,
                                           token_reservation=(tokens, estimated_tokens, limits.max_tokens))


def _builder_json_diagnostic(error):
    """Project only bounded parser metadata into the existing durable receipt."""
    raw = error.json_diagnostic if isinstance(error, LiteLLMRequestError) and error.reason == "invalid_json" else None
    if type(raw) is not dict or raw.get("category") != "json_syntax":
        return None
    bounds = {"position": 0, "line": 1, "column": 1}
    if any(type(raw.get(key)) is not int or not minimum <= raw[key] <= 1_048_576
           for key, minimum in bounds.items()):
        return None
    mode, finish = raw.get("structured_output"), raw.get("finish_reason")
    return {"category": "json_syntax", **{key: raw[key] for key in bounds},
            **({"structured_output": mode} if mode in ("schema", "json", "prompt") else {}),
            **({"finish_reason": finish} if finish in (
                "stop", "length", "content_filter", "tool_calls", "function_call") else {})}


class ObjectiveModelCalls:
    def __init__(self, jobs, scope, plan_id, job, owner, runtime, *, metered_enabled=False,
                 registered_revision=False, object_revision=False,
                 revision_diagnostic: Callable[[ObjectRevisionDispatchStage], None] | None = None):
        self.jobs, self.scope, self.runtime = jobs, scope, runtime
        self.key = (scope.workspace_id, scope.project_id, plan_id)
        self.job, self.owner = job, owner
        self.metered_enabled = metered_enabled
        if registered_revision and object_revision:
            raise ValueError("A model call cannot have two revision authorities.")
        self.registered_revision = registered_revision
        self.object_revision = object_revision
        self._revision_diagnostic = revision_diagnostic if object_revision else None

    def _locked_binding(self, cursor):
        if self.object_revision:
            raise RouteIneligibleError("Object revision leases require exact model request binding.")
        if self.registered_revision:
            from .registered_model_feedback import locked_model_revision_binding

            binding = locked_model_revision_binding(cursor, self.key, self.job, self.owner)
            if not binding:
                raise RouteIneligibleError("This lease has no active registered revision authorization.")
            pinned_runtime = binding[0].get("model_runtime_sha256")
            if not pinned_runtime or pinned_runtime != fingerprint(self.runtime.config.model_dump(mode="json")):
                raise RouteIneligibleError("This model runtime does not match the registered revision approval.")
            return binding
        cursor.execute("""
            SELECT j.payload, r.control_state
            FROM ar.projects p JOIN ar.research_runs r ON (r.workspace_id, r.project_id) = (p.workspace_id, p.id)
            JOIN ar.jobs j ON (j.workspace_id, j.project_id, j.id) =
               (r.workspace_id, r.project_id, r.investigation_job_id)
            WHERE (r.workspace_id, r.project_id, r.plan_id) = (%s, %s, %s)
              AND p.status = 'active' AND r.objective_review
              AND (r.work_deadline IS NULL OR r.work_deadline > clock_timestamp())
              AND j.id = %s AND j.status = 'running' AND j.lease_owner = %s
              AND j.fencing_token = %s AND j.lease_until > clock_timestamp()
            FOR SHARE OF p FOR UPDATE OF r
        """, (*self.key, self.job.id, self.owner, self.job.fencing_token))
        binding = cursor.fetchone()
        if not binding or binding[1] not in ("running", "paused"):
            raise RouteIneligibleError("This lease has no active objective model authorization.")
        if binding[1] == "paused":
            raise ObjectiveModelPaused()
        if ("local_investigation_metered_pin" in binding[0]
                and binding[0].get("model_runtime_sha256") != fingerprint(self.runtime.config.model_dump(mode="json"))):
            raise RouteIneligibleError("This model runtime does not match the local investigation approval.")
        return binding

    def _persist_grant(self, cursor, record):
        task_id = UUID(record["assignment"]["id"])
        cursor.execute("""
            INSERT INTO ar.objective_specialist_grants (
                workspace_id, project_id, plan_id, specialist_id, parent_specialist_id, iteration,
                grant_sha256, grant_record, lease_job_id, lease_owner, fencing_token
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s)
            ON CONFLICT (workspace_id, project_id, plan_id, specialist_id) DO NOTHING
        """, (*self.key, task_id, UUID(parent) if (parent := record["assignment"]["parent_id"]) else None,
              record["assignment"]["iteration"], fingerprint(record), json.dumps(record), self.job.id,
              self.owner, self.job.fencing_token))

    def _stored_grants(self, cursor, budget):
        cursor.execute("""
            SELECT specialist_id, grant_sha256, grant_record
            FROM ar.objective_specialist_grants
            WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
        """, self.key)
        known = {}
        for uuid, pin, record in cursor.fetchall():
            if (not isinstance(record, dict) or fingerprint(record) != pin
                    or not isinstance(record.get("assignment"), dict)
                    or record["assignment"].get("id") != str(uuid)
                    or record.get("scope") != [str(value) for value in self.key]
                    or record.get("budget_sha256") != fingerprint(budget.model_dump(mode="json"))):
                raise OperationMismatchError("The durable objective specialist grant changed.")
            known[str(uuid)] = record
        return known

    def _hard_grant(self, cursor, budget, assignment, route_id, *, allow_insert):
        """Independently reconstruct the grant using settled planner and parent evidence."""
        from ..orchestration.objective_research import (
            ObjectiveAllocationExecutionProposal, ObjectiveAllocationProposal,
            ObjectiveAllocationPythonDraftProposal, ReasoningGrantRequest,
            SpecialistProposal, allocate_reasoning_wave, eligible_objective_specialists, reasoning_task_id,
        )

        cursor.execute("SELECT to_regclass('ar.objective_specialist_grants') IS NOT NULL")
        row = cursor.fetchone()
        if not row or not row[0]:
            raise RouteIneligibleError("Durable objective specialist grants have not been migrated.")
        cursor.execute("""
            SELECT operation, request_sha256, result, settled_at IS NOT NULL
            FROM ar.objective_model_calls
            WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
                AND operation IN ('plan','plan:concise')
            ORDER BY operation
        """, self.key)
        planner_rows = cursor.fetchall()
        done = [row for row in planner_rows if row[3] and isinstance(row[2], dict) and "specialists" in row[2]]
        if len(done) != 1:
            raise PolicyDeniedError("A durable specialist grant requires one settled objective planner proposal.")
        planner_operation, planner_request_sha, raw_proposal, _ = done[0]
        proposal_class = (ObjectiveAllocationPythonDraftProposal if "python_evaluation_proposal" in raw_proposal
                          else ObjectiveAllocationExecutionProposal if "execution_requirements" in raw_proposal
                          else ObjectiveAllocationProposal)
        try:
            proposal = proposal_class.model_validate(raw_proposal)
        except ValueError as error:
            raise PolicyDeniedError("The settled objective planner proposal cannot authorize specialist grants.") from error
        specs, _ = eligible_objective_specialists(proposal, self.runtime)
        plan_id = self.key[-1]
        planner_reserved = AgentResources(1800 * len(planner_rows), len(planner_rows), 0, 0, 0, 0)
        initial_specs = {reasoning_task_id(plan_id, i): spec for i, spec in enumerate(specs)}
        known = self._stored_grants(cursor, budget)

        def record(key, spec, demand, resources, *, parent=None, iteration=0, witness):
            return {
                "schema": "objective-specialist-grant-v1",
                "scope": [str(value) for value in self.key],
                "budget_sha256": fingerprint(budget.model_dump(mode="json")),
                "assignment": {"id": key, "role": spec.role, "question": spec.question, "profile": spec.profile,
                               "parent_id": parent, "iteration": iteration},
                "resource_request": demand.model_dump(mode="json"),
                "resources": asdict(resources),
                "witness_sha256": fingerprint(witness),
            }

        try:
            initial = (allocate_reasoning_wave(budget, committed=(planner_reserved,),
                       entries=[(key, spec.resource_request) for key, spec in initial_specs.items()]).grants
                       if initial_specs else ())
        except ValueError as error:
            raise PolicyDeniedError("The objective planner exhausted the durable reasoning allowance.") from error
        expected = {key: record(key, initial_specs[key], initial_specs[key].resource_request, resources,
                                witness=[planner_operation, planner_request_sha, raw_proposal])
                    for key, resources in initial}
        for key in known.keys() & initial_specs.keys():
            if expected.get(key) != known[key]:
                raise OperationMismatchError("The durable initial specialist allocation changed.")

        key = assignment["id"]
        iteration = assignment.get("iteration")
        if type(iteration) is not int or not 0 <= iteration <= budget.max_iterations:
            raise PolicyDeniedError("Specialist iteration exceeds the approved reasoning scope.")
        if iteration == 0:
            target = expected.get(key)
        else:
            parent = assignment.get("parent_id")
            parent_record = known.get(parent) if type(parent) is str else None
            if (parent_record is None or parent_record["assignment"]["iteration"] + 1 != iteration
                    or key != reasoning_task_id(plan_id, len(specs) + iteration - 1)):
                raise PolicyDeniedError("The adaptive specialist is not bound to its admitted parent.")
            cursor.execute("""
                SELECT operation, request_sha256, result
                FROM ar.objective_model_calls
                WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
                    AND operation IN (%s, %s) AND settled_at IS NOT NULL
                    AND result->>'specialist_grant_sha256' = %s AND jsonb_typeof(result->'output') = 'object'
                ORDER BY operation
            """, (*self.key, parent, f"{parent}:concise", fingerprint(parent_record)))
            parent_rows = cursor.fetchall()
            if len(parent_rows) != 1:
                raise PolicyDeniedError("The parent must have a single successful, fenced reasoning receipt.")
            parent_operation, parent_request, parent_result = parent_rows[0]
            try:
                child = SpecialistProposal.model_validate(parent_result["output"].get("followup"))
                demand = ReasoningGrantRequest.model_validate(parent_record["resource_request"])
                # A later generation cannot change an earlier grant on replay.
                earlier = [AgentResources(**item["resources"]) for item in known.values()
                           if 0 < item["assignment"]["iteration"] < iteration]
                committed = (planner_reserved, *(cap for _, cap in initial), *earlier)
                children = allocate_reasoning_wave(budget, committed=committed, entries=[(key, demand)]).grants
            except (KeyError, TypeError, ValueError) as error:
                raise PolicyDeniedError("The successful parent did not authorize this adaptive specialist.") from error
            target = (record(key, child, demand, children[0][1], parent=parent, iteration=iteration,
                             witness=[parent_operation, parent_request, parent_result]) if children else None)
        if (target is None or any(assignment.get(name) != value for name, value in target["assignment"].items())):
            raise PolicyDeniedError("The requested specialist assignment has no durable reasoning grant.")
        model = self.runtime.model_profiles.get(target["assignment"]["profile"])
        if model is None or self.runtime.specialist_route_by_logical_model.get(model) != route_id:
            raise RouteIneligibleError("The specialist model route differs from its durable assignment.")
        if key in known and known[key] != target:
            raise OperationMismatchError("The durable specialist assignment or grant changed.")
        if not allow_insert:
            if key not in known:
                raise OperationMismatchError("The replayed specialist operation has no durable grant.")
        else:
            rows = expected if iteration == 0 else {key: target}
            for task, item in sorted(rows.items()):
                if task not in known:
                    self._persist_grant(cursor, item)
            # Re-read after immutable inserts, including ON CONFLICT to detect any competing grant.
            if self._stored_grants(cursor, budget).get(key) != target:
                raise OperationMismatchError("The durable specialist allocation could not be pinned.")
        return AgentResources(**target["resources"]), fingerprint(target)

    def _object_model_revision_binding(self, cursor, operation, request_sha256):
        """Use only the evaluator-bound, fenced DB authorization; there is no legacy fallback."""
        from ..orchestration.object_research_revision import object_revision_operation

        cursor.execute("SELECT to_regprocedure("
                       "'ar.lock_object_model_revision(uuid,uuid,uuid,uuid,text,bigint)') IS NOT NULL")
        if cursor.fetchone() != (True,):
            raise RouteIneligibleError("Object research revision authorization is not installed.")
        cursor.execute("SELECT ar.lock_object_model_revision(%s,%s,%s,%s,%s,%s)",
                       (*self.key, self.job.id, self.owner, self.job.fencing_token))
        row = cursor.fetchone()
        value = row[0] if row else None
        if type(value) is not dict or set(value) != {"investigation_payload", "comparison_id", "evaluation_job_id",
                                                    "iteration", "request_sha256"}:
            raise RouteIneligibleError("This lease has no active object model revision authorization.")
        approval = value["investigation_payload"]
        try:
            expected_operation = object_revision_operation(
                self.scope, self.key[-1], UUID(value["comparison_id"]), UUID(value["evaluation_job_id"]),
                value["iteration"],
            )
        except (AttributeError, TypeError, ValueError):
            raise RouteIneligibleError("Invalid object model revision authorization.") from None
        if (operation != expected_operation or self.job.operation_key != expected_operation
                or type(request_sha256) is not str or not request_sha256
                or value["request_sha256"] != request_sha256):
            raise OperationMismatchError("The request does not match the approved object model revision.")
        if (type(approval) is not dict or not approval.get("model_runtime_sha256")
                or approval["model_runtime_sha256"] != fingerprint(self.runtime.config.model_dump(mode="json"))):
            raise RouteIneligibleError("This model runtime does not match the object revision approval.")
        return approval, "running"


    def _model_dispatch_binding(self, cursor, operation=None, request_sha256=None):
        if self.object_revision:
            return self._object_model_revision_binding(cursor, operation, request_sha256)
        binding = self._locked_binding(cursor)
        if self.registered_revision:
            from .registered_model_feedback import _read_exact_scores

            scores = _read_exact_scores(cursor, self.key, UUID(self.job.payload["comparison_id"]))
            if (not isinstance(scores, dict) or type(scores.get("candidate_correct")) is not int
                    or type(scores.get("baseline_correct")) is not int
                    or scores["candidate_correct"] > scores["baseline_correct"]):
                raise RouteIneligibleError("Only a verified non-improvement authorizes a model revision.")
        return binding

    def invoke(self, route_id, operation, request):
        from ..orchestration.object_research_revision import (
            OBJECT_REVISION_JOB_TYPE, OBJECT_REVISION_OPERATION_PREFIX,
            ObjectRevisionResponse, verify_object_revision_request,
        )

        object_operation = isinstance(operation, str) and operation.startswith(OBJECT_REVISION_OPERATION_PREFIX)
        object_job = getattr(self.job, "job_type", None) == OBJECT_REVISION_JOB_TYPE
        if object_operation or object_job or self.object_revision:
            from ..intelligence.gateway import GatewayRequest

            if (not self.object_revision or not object_job or not object_operation
                    or type(request) is not GatewayRequest or request.kind != "plan"
                    or route_id != self.runtime.plan_route_id or request.research_assignment is not None
                    or request.structured_contract is not ObjectRevisionResponse):
                raise PolicyDeniedError("The object revision lease permits only its pinned bounded model operation.")
            try:
                verify_object_revision_request(request)
            except ValueError as error:
                raise PolicyDeniedError("The object revision request is outside its approved data envelope.") from error
        if self.registered_revision:
            from .registered_model_feedback import OPERATION
            from ..orchestration.integer_model_revision import (
                REGISTERED_REVISION_OUTPUT_TOKENS, RegisteredRevisionResponse,
            )

            if (operation != OPERATION or request.kind != "plan" or route_id != self.runtime.plan_route_id
                    or request.structured_contract is not RegisteredRevisionResponse
                    or request.output_allowance != REGISTERED_REVISION_OUTPUT_TOKENS):
                raise PolicyDeniedError("The revision lease permits only its single bounded model operation.")
        digest = self.runtime.gateway.operation_digest(route_id, request)
        identity = (*self.key, operation)
        windows = None
        account = None
        priced = None
        assignment = getattr(request, "research_assignment", None)
        is_specialist = getattr(request, "kind", None) == "specialist"
        claim_limits = ObjectiveModelBudget.from_job(getattr(self.job, "payload", None) or {})
        policy = claim_limits.specialist_budget if is_specialist else None
        assignment_id = None
        policy_sha256 = None
        grant_sha256 = None
        context_size = None
        if policy is not None:
            assignment_id = _approved_specialist_identity(
                self.key[-1], operation, assignment, max_iterations=claim_limits.max_iterations,
            )
            assignment = dict(assignment)
            policy_sha256 = fingerprint(policy.model_dump(mode="json"))
            context = getattr(request, "structured_input", None)
            if type(context) is not str or not context:
                raise PolicyDeniedError("The objective specialist requires a structured request.")
            if policy.max_context_bytes is not None or policy.durable_grants:
                measure = getattr(self.runtime.gateway, "operation_context_bytes", None)
                if not callable(measure):
                    raise PolicyDeniedError("This model route cannot verify its approved context limit.")
                context_size = measure(route_id, request)
                if (type(context_size) is not int or context_size < len(context.encode("utf-8"))
                        or (policy.max_context_bytes is not None and context_size > policy.max_context_bytes)):
                    raise ObjectiveModelBudgetExceeded("The objective specialist request exceeds its approved context limit.",
                                                       gate=ObjectiveBudgetGate.SPECIALIST_CONTEXT)

        def receipt(output, reason=None, json_diagnostic=None):
            value = {"assignment": assignment, "output": output, "failure_reason": reason} if assignment or reason else output
            if json_diagnostic is not None:
                value["json_diagnostic"] = json_diagnostic
            if policy_sha256 is not None:
                value["specialist_budget_sha256"] = policy_sha256
            if grant_sha256 is not None:
                value["specialist_grant_sha256"] = grant_sha256
            return json.dumps(value) if value is not None else None

        if self._revision_diagnostic is not None:
            self._revision_diagnostic("revision_provider_preflight")
        with self.jobs._transaction() as cursor:
            if self.registered_revision or self.object_revision:
                self._model_dispatch_binding(cursor, operation, digest)
            cursor.execute("""
                SELECT request_sha256, result FROM ar.objective_model_calls
                WHERE (workspace_id, project_id, plan_id, operation) = (%s, %s, %s, %s)
            """, identity)
            saved = cursor.fetchone()
            if saved:
                if saved[0] != digest:
                    raise OperationMismatchError("The pinned objective model request changed.")
                envelope = saved[1] if isinstance(saved[1], dict) else {}
                if (envelope.get("specialist_budget_sha256") != policy_sha256
                        or (policy_sha256 is not None and envelope.get("assignment") != assignment)):
                    raise OperationMismatchError("The pinned objective specialist assignment or budget changed.")
                if policy is not None and policy.durable_grants:
                    binding = self._locked_binding(cursor)
                    budget = ObjectiveModelBudget.from_job(binding[0])
                    if budget != claim_limits:
                        raise OperationMismatchError("The approved objective specialist budget changed.")
                    grant, grant_sha256 = self._hard_grant(cursor, budget, assignment, route_id, allow_insert=False)
                    if (envelope.get("specialist_grant_sha256") != grant_sha256
                            or context_size > grant.context_bytes):
                        raise OperationMismatchError("The replayed model call differs from its durable grant.")
                output = saved[1].get("output") if saved[1] and "assignment" in saved[1] else saved[1]
                if output is None:
                    reason = (saved[1] or {}).get("failure_reason")
                    if reason in RETRYABLE_RESPONSE_REASONS or reason == "provider_rate_limited":
                        raise RejectedModelResponse(reason)
                    raise OperationUncertainError("A prior objective model call cannot be safely replayed.")
                return request.structured_contract.model_validate(output)

        def admit(route, card, now, estimated_tokens, quoted_micros):
            nonlocal windows, account, priced, grant_sha256
            if self._revision_diagnostic is not None:
                self._revision_diagnostic("revision_durable_admission")
            metered = route.charge_class == "metered"
            with self.jobs._transaction() as cursor:
                binding = self._model_dispatch_binding(cursor, operation, digest)
                mode = binding[0].get("model_execution")
                local = mode == "local_development" and self.runtime.local_development
                limits = ObjectiveModelBudget.from_job(binding[0])
                if is_specialist and (limits.specialist_budget != policy or (
                        policy is not None and limits.max_iterations != claim_limits.max_iterations)):
                    raise OperationMismatchError("The approved objective specialist budget changed.")
                if (card is None) != local or not local and (mode not in ("verified_free", "approved_budget") or (
                    metered and (not self.metered_enabled or mode != "approved_budget" or limits.max_spend_micros <= 0)
                )):
                    raise PolicyDeniedError("This run has no authorization for the selected model rate.")
                if policy is not None and (local or not metered):
                    raise RouteIneligibleError("The objective specialist budget requires a verified provider input cap.")
                cursor.execute("""
                    SELECT count(*), coalesce(sum(CASE WHEN usage_source IN ('provider', 'declined')
                                 THEN coalesce(actual_tokens, estimated_tokens)
                                 ELSE greatest(estimated_tokens, coalesce(actual_tokens, 0)) END), 0),
                           coalesce(sum(coalesce(accounted_micros, reserved_micros)), 0)
                    FROM ar.objective_model_calls WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
                """, self.key)
                count, tokens, spent = cursor.fetchone()
                _validate_aggregate_request_budget(
                    limits, binding[0], local=local, metered=metered,
                    registered_revision=self.registered_revision, count=count, tokens=tokens,
                    estimated_tokens=estimated_tokens)
                reserved_micros = 0
                if local:
                    rate = None
                elif metered:
                    rate, max_input = require_metered_objective_rate(cursor, route, card.route(route_id), card.version)
                    maximum_tokens = max_input + request.output_allowance
                    if estimated_tokens > maximum_tokens or tokens + maximum_tokens > limits.max_tokens:
                        raise ObjectiveModelBudgetExceeded("The provider's approved input bound exceeds the run token budget.",
                                                           gate=ObjectiveBudgetGate.PROVIDER_INPUT_BOUND)
                    estimated_tokens = maximum_tokens
                    reserved_micros = price_quote(card, route_id, SimpleNamespace(
                        prompt_tokens=max_input, completion_tokens=request.output_allowance), at=now)
                    if reserved_micros < quoted_micros or spent + reserved_micros > limits.max_spend_micros:
                        raise ObjectiveModelBudgetExceeded("The model's reserved cost exceeds the remaining authorized budget.",
                                                           gate=ObjectiveBudgetGate.SPEND)
                else:
                    if quoted_micros != 0:
                        raise PolicyDeniedError("A verified-free objective route must quote zero.")
                    rate = require_verified_zero_rate(
                        cursor, account=route.provider, route=route_id, model=route.model, feature=route.feature,
                        pricing_version=card.version, expires_at=route.expires_at, data_policy_ref=route.data_policy_ref,
                        eligibility_ref=route.capability_evidence_ref, approved_contract={"objective_research": True},
                    )
                if policy is not None:
                    grant = None
                    if policy.durable_grants:
                        if limits != claim_limits:
                            raise OperationMismatchError("The approved objective reasoning scope changed.")
                        grant, grant_sha256 = self._hard_grant(
                            cursor, limits, assignment, route_id, allow_insert=True,
                        )
                        if context_size > grant.context_bytes:
                            raise ObjectiveModelBudgetExceeded("Specialist context exceeds its durable reasoning grant.",
                                                               gate=ObjectiveBudgetGate.SPECIALIST_CONTEXT)
                        if operation == f"{assignment_id}:concise":
                            cursor.execute("""
                                SELECT result->>'failure_reason'
                                FROM ar.objective_model_calls
                                WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
                                    AND operation = %s AND settled_at IS NOT NULL
                                    AND result->>'specialist_grant_sha256' = %s
                                    AND result->'output' = 'null'::jsonb
                            """, (*self.key, assignment_id, grant_sha256))
                            prior = cursor.fetchone()
                            if not prior or prior[0] not in RETRYABLE_RESPONSE_REASONS:
                                raise PolicyDeniedError("A concise specialist retry requires a settled, retryable response.")
                        if policy.max_active is not None:
                            # Outstanding uncertain admissions still occupy
                            # a slot: a worker restart cannot fund duplicates.
                            cursor.execute("""
                                SELECT count(DISTINCT result->'assignment'->>'id')
                                FROM ar.objective_model_calls
                                WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
                                    AND settled_at IS NULL AND result ? 'specialist_grant_sha256'
                                    AND result->'assignment'->>'id' <> %s
                            """, (*self.key, assignment_id))
                            if cursor.fetchone()[0] >= policy.max_active:
                                raise ObjectiveModelBudgetExceeded("The objective has no durable active specialist slots.",
                                                                       gate=ObjectiveBudgetGate.SPECIALIST_SLOTS)
                    # This run row is already locked. Pending/unknown calls are
                    # charged at least their full reservations, and a concise
                    # retry is a new operation charged to the same assignment.
                    cursor.execute("""
                        SELECT count(*), coalesce(sum(CASE WHEN settled_at IS NOT NULL
                                      AND usage_source = 'provider' THEN coalesce(actual_tokens, estimated_tokens)
                                    ELSE greatest(estimated_tokens, coalesce(actual_tokens, 0)) END), 0)
                        FROM ar.objective_model_calls
                        WHERE (workspace_id, project_id, plan_id) = (%s, %s, %s)
                            AND result->'assignment'->>'id' = %s
                    """, (*self.key, assignment_id))
                    agent_count, agent_tokens = cursor.fetchone()
                    cap_calls = grant.model_calls if grant is not None else policy.max_calls
                    cap_tokens = grant.model_tokens if grant is not None else policy.max_tokens
                    if agent_count >= cap_calls:
                        raise ObjectiveModelBudgetExceeded("The objective specialist call or token budget is exhausted.",
                                                           gate=ObjectiveBudgetGate.SPECIALIST_CALLS)
                    if agent_tokens + estimated_tokens > cap_tokens:
                        raise ObjectiveModelBudgetExceeded("The objective specialist call or token budget is exhausted.",
                                                           gate=ObjectiveBudgetGate.SPECIALIST_TOKENS)
                reservations = () if local else lock_request_token_windows(cursor, route.provider, estimated_tokens)
                cursor.execute("""
                    INSERT INTO ar.objective_model_calls
                        (workspace_id, project_id, plan_id, operation, request_sha256, route_id, rate_card_id,
                         estimated_tokens, reserved_micros, quota_reservations, result)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                """, (*identity, digest, route_id, rate, estimated_tokens, reserved_micros,
                      json.dumps([(dimension, str(window), units) for dimension, window, units in reservations]), receipt(None)))
                for _, window, units in reservations:
                    cursor.execute("""
                        UPDATE ar.provider_quota_windows SET reserved_units = reserved_units + %s,
                            version = version + 1, updated_at = clock_timestamp() WHERE id = %s
                    """, (units, window))
            windows, account = reservations, route.provider
            priced = card, now, reserved_micros, estimated_tokens, metered and not local
            if self._revision_diagnostic is not None:
                self._revision_diagnostic("revision_gateway")

        with self.runtime.ledger.capture() as usage:
            result = None
            failure_reason = None
            json_diagnostic = None
            rate_limited = False
            try:
                if self._revision_diagnostic is not None:
                    self._revision_diagnostic("revision_gateway")
                result = self.runtime.gateway.invoke(route_id, request, scope=self.scope,
                    operation_key=f"objective:{self.key[-1]}:{operation}", admit_operation=admit)
                return result.result
            except ProviderRateLimit:
                rate_limited = True
                failure_reason = "provider_rate_limited"
                raise
            except Exception as error:
                cause = error.__cause__
                if isinstance(cause, LiteLLMRequestError):
                    failure_reason = cause.reason
                    json_diagnostic = _builder_json_diagnostic(cause)
                raise
            finally:
                if windows is not None and (usage or rate_limited):
                    tokens = sum(record.total_tokens for record in usage)
                    card, at, reserved_micros, reserved_tokens, metered = priced
                    charges = [record.provider_charge_micros for record in usage if record.provider_charge_micros is not None]
                    estimates = [record.litellm_cost_micros for record in usage if record.litellm_cost_micros is not None]
                    reported = sum(charges) if charges else None
                    measured = bool(usage) and all(record.source == "provider" for record in usage)
                    if card is None:
                        accounted = reported
                        overage = False
                    else:
                        priced_cost = sum(price_quote(card, route_id, record, at=at) for record in usage) if measured else reserved_micros
                        accounted = max(priced_cost, reported or 0)
                        overage = accounted > reserved_micros or (metered and tokens > reserved_tokens)
                    with self.jobs._transaction() as cursor:
                        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                                       (f"research-quota:{account}",))
                        for dimension, window, reserved in windows:
                            actual = 0 if rate_limited and not usage and dimension in TOKEN_DIMENSIONS else settled_units(dimension, tokens)
                            cursor.execute("""
                                UPDATE ar.provider_quota_windows SET reserved_units = reserved_units - %s,
                                    used_units = used_units + %s, version = version + 1, updated_at = clock_timestamp()
                                WHERE id = %s AND reserved_units >= %s
                            """, (reserved, actual, window, reserved))
                            if cursor.rowcount != 1:
                                raise OperationUncertainError("The stored objective quota reservation is unavailable.")
                        cursor.execute("""
                            UPDATE ar.objective_model_calls SET actual_tokens = %s, charged_micros = %s,
                                accounted_micros = %s, usage_source = %s, estimated_cost_micros = %s,
                                result = %s::jsonb, settled_at = clock_timestamp()
                            WHERE (workspace_id, project_id, plan_id, operation) = (%s, %s, %s, %s) AND settled_at IS NULL
                        """, (tokens, reported, accounted, "provider" if measured else "declined" if rate_limited else "reserved",
                              sum(estimates) if estimates else None,
                              receipt(result.result.model_dump(mode="json") if result and not overage else None,
                                      failure_reason, json_diagnostic), *identity))
                        if cursor.rowcount != 1:
                            raise OperationUncertainError("The objective model receipt could not be settled.")
                        if overage:
                            cursor.execute("""
                                INSERT INTO ar.provider_route_suspensions (provider_account_alias, route_id)
                                VALUES (%s, %s) ON CONFLICT DO NOTHING
                            """, (account, route_id))
                    if overage:
                        raise PolicyDeniedError("The provider exceeded the admitted bound. The route was suspended.")
