"""Frozen research arm topology: budgeted gateway/tool adapters are supplied by control."""

import ast
from dataclasses import dataclass, replace
import json
import re
from threading import Lock
from types import SimpleNamespace
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from ..evaluation.architecture_benchmark_budget import Arm, PilotDownstreamCapacity
from ..evaluation.architecture_benchmark_inputs import PublicPilotInput, public_model_input
from ..experiments.workspace import ExperimentalWorkspace
from ..intelligence.gateway import GatewayRequest
from ..intelligence.gateway_errors import ObjectiveModelBudgetExceeded, ProviderDispatchError, RejectedModelResponse
from ..intelligence.litellm_adapter import LiteLLMRequestError
from ..kernel.contracts import Contract
from ..kernel.research_contracts import ObjectiveModelBudget, ObjectiveSpecialistBudget
from .objective_research import WorkspaceSpecialistResult, checkpointed_objective_study, reasoning_task_id


FOR_01_PUBLIC_SHA256 = "ea9917a55d7374d4e8378d8720ce495f00f3a741b795453352348464804b74f2"
FOR_03_PUBLIC_SHA256 = "a17c861056ca0be077a697db190937cdcc6ae80c1c05ce615b02b5be5b866eb4"
RET_03_PUBLIC_SHA256 = "2a607139fc408a711ebaa1b718938d14b3e4a0feec490f5f89957c602c9c4c41"
FOR_02_PUBLIC_SHA256 = "6bc60b9a670b4eeedff9b39eace3167dfc8423bbeb3c7bb65dfb1be3c891a2a4"
ENG_01_PUBLIC_SHA256 = "b28cc23fc6d902fcb8d47bb3b15cdf10255fcee5e6cd93d9ac0b9fc469903242"
_ENG_PLANNER_OUTPUT_TOKENS = 2300
_TOOL_NAMES = ("get_baseline", "get_source_excerpt")
FINAL_OUTPUT_TOKENS = 4000
D_FINAL_MAX_INPUT_ESTIMATE = 4500
PILOT_EXECUTION_FIX_VERSION = "architecture-pilot-v5-execution"
EVI01_VERSION = "architecture-pilot-v5-evi01"
EVI03_VERSION = "architecture-pilot-v5-evi03"
EVI03_PUBLIC = "aae53d8fb15776324bb83452a9d7b3a429af1ce1cc5c560d6d8de1afaab0451c"
EVI01_PUBLIC = "d62af70c0f128722ce1a42a4c83d66b236c15b16a3aa91221b97319221abe00c"
_D_FINAL_PAYLOAD_BYTES = 2850
_REVIEW_OUTPUT_TOKENS = 1200
_D_PLANNER_OUTPUT_TOKENS = 1450
_D_SPECIALIST_OUTPUT_TOKENS = 2400
_FINAL_INSTRUCTIONS = (
    "Submit complete Python 3 stdlib main.py or stop. Read JSON from sys.argv[1]; "
    "write JSON predictions only to sys.argv[2]. Input {task,origins:[{origin,horizon,history}]}; "
    "history ends before origin. Output {str(origin):[horizon finite forecasts]}. "
    "No hardcoded origins, future targets, network, commands, dependencies, credentials or artifacts. "
    "Give a concise method and failure modes; distinguish hypotheses from measured evidence."
)
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]


class BenchmarkReview(Contract):
    memo: Text


class BenchmarkToolReview(BenchmarkReview):
    tool_requests: Annotated[list[Literal["get_baseline", "get_source_excerpt"]], Field(max_length=2)]


class BenchmarkForecastArtifact(Contract):
    action: Literal["submit", "stop"]
    source: Annotated[str, StringConstraints(min_length=1, max_length=3200)] | None
    method_and_failure_modes: Text

    @model_validator(mode="after")
    def check_action(self):
        if (self.action == "submit") != (self.source is not None):
            raise ValueError("Only a submitted candidate has source")
        return self


class BenchmarkRetrievalArtifact(BenchmarkForecastArtifact):
    hypothesis: Text
    contribution_ids: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=80)]], Field(max_length=6)]


class _CompactPilotWorkspaceResponse(WorkspaceSpecialistResult):
    """Same strict validation, without generated schema annotations in the prompt."""

    @classmethod
    def model_json_schema(cls, *args, **kwargs):
        schema = super().model_json_schema(*args, **kwargs)

        def trim(node):
            for name in ("title", "description"):
                node.pop(name, None)
            for map_name in ("properties", "$defs"):
                for child in node.get(map_name, {}).values():
                    trim(child)
            for name in ("items", "additionalProperties"):
                if isinstance(node.get(name), dict):
                    trim(node[name])
            for name in ("anyOf", "oneOf", "allOf"):
                for child in node.get(name, ()):
                    trim(child)

        trim(schema)
        return schema


AnswerFact = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


class BenchmarkAbstentionAnswer(Contract):
    verdict: Literal["supported", "not_supported", "uncertain"]
    rationale: Text
    required_facts: Annotated[list[AnswerFact], Field(max_length=5)]
    validation: Annotated[list[AnswerFact], Field(max_length=5)]


@dataclass(frozen=True, slots=True)
class BenchmarkArmResult:
    arm: Arm
    task: str
    public_sha256: str
    status: Literal["candidate", "answer", "stopped"]
    reason: str
    manifest: dict | None
    method_and_failure_modes: str | None
    model_operations: int
    tool_operations: int
    degraded_reasons: tuple[str, ...] = ()
    answer: dict | None = None
    trace: dict | None = None


def run_architecture_benchmark_arm(
    *, arm: Arm | str, public: PublicPilotInput, call, alive, run_id: UUID, checkpointer=None, tool=None,
    final_reservation=None, check_capacity=None, config_version=None,
) -> BenchmarkArmResult:
    """Design only. Never execute candidate code, score a result or open a private pack.

    call(request, operation, identity) is the budgeted/replay-safe gateway
    bridge. tool(name, task, identity) must return True to authorize/count a
    public lookup; the arm ignores all other outputs. Both callbacks must
    enforce actual durable budget, scope and deadlines. No provider is opened
    here. For D, final_reservation(operation, output_tokens, max_input_estimate,
    identity) must hold final-stage capacity before any graph call. The same
    operation is used for the final exact provider request. The bridge owns
    serialized provider accounting and actual-usage settlement. ENG-01 D additionally
    and FOR-02 require check_capacity(exact_request, operation, identity) before specialist gateway submission.
    Retryable/uncertain gateway exceptions are not silently retried by an
    arm wrapper; D's existing graph retains its own bounded retry behavior.
    """
    arm = Arm(arm)
    if type(run_id) is not UUID or run_id.int == 0:
        raise ValueError("A stable arm run UUID is required")
    pins = {"FOR-01": FOR_01_PUBLIC_SHA256, "FOR-02": FOR_02_PUBLIC_SHA256, "FOR-03": FOR_03_PUBLIC_SHA256, "ENG-01": ENG_01_PUBLIC_SHA256, "RET-03": RET_03_PUBLIC_SHA256}
    if config_version == PILOT_EXECUTION_FIX_VERSION:
        from ..evaluation.architecture_ret01_readiness import PUBLIC as RET_01_PUBLIC_SHA256
        pins["RET-01"] = RET_01_PUBLIC_SHA256
    if config_version == EVI01_VERSION:
        pins["EVI-01"] = EVI01_PUBLIC
    if config_version == EVI03_VERSION:
        pins["EVI-03"] = EVI03_PUBLIC
    from ..evaluation.architecture_evi01_review import PILOT_QUALITATIVE_VERSIONS, REVIEW
    new_qualitative = PILOT_QUALITATIVE_VERSIONS.get(config_version)
    if new_qualitative is not None:
        pins = {new_qualitative: REVIEW[new_qualitative][0]}
    if type(public) is not PublicPilotInput or public.task not in pins or pins[public.task] != public.public_sha256:
        raise ValueError("Only exact frozen public benchmark dossiers are enabled")
    public = public_model_input(public.task, pins[public.task], public.public_bytes)
    if arm != Arm.SINGLE and not callable(tool):
        raise PermissionError("A metered public tool bridge is required for tool-enabled arms")
    if arm == Arm.DYNAMIC and checkpointer is None:
        raise ValueError("Dynamic arm requires a scoped replay checkpointer")
    if arm == Arm.DYNAMIC and not callable(final_reservation):
        raise PermissionError("Dynamic arm requires a final-stage capacity reservation")
    exact = public.public_bytes.decode("ascii")
    dossier = json.loads(exact)
    engineering = public.task == "ENG-01"
    revision_assessment = public.task == "EVI-03"
    evidence_assessment = public.task in {"EVI-01", "EVI-02"} or revision_assessment
    assessment = public.task == "FOR-02" or evidence_assessment or new_qualitative is not None
    qualitative_trace = evidence_assessment or new_qualitative is not None
    scheduling_trace = revision_assessment or new_qualitative is not None
    pair = public.task == "RET-01"
    retrieval = pair or public.task == "RET-03"
    execution_fix = config_version == PILOT_EXECUTION_FIX_VERSION and not assessment
    live_preflight = engineering or assessment or retrieval or execution_fix
    if live_preflight and arm == Arm.DYNAMIC and not callable(check_capacity):
        raise PermissionError("This dynamic arm requires exact specialist budget preflight")
    entrypoint = "package.py" if engineering else "main.py"
    instruction = (
        "Submit one complete stdlib package.py or stop. Preserve the documented aggregate(rows) interface, "
        "return type, ordering, exact tags and lack of mutation or side effects. No code running at import "
        "outside definitions or stdlib imports, network, files, commands, dependencies, or evaluator inputs. "
        "Explain the method and possible failure modes without claiming an unmeasured result."
    ) if engineering else _FINAL_INSTRUCTIONS
    if assessment:
        instruction = (
            "Answer the frozen research question. Provide a verdict, a concise rationale grounded in public "
            "evidence, any additional facts required, and a proposed validation plan if justified. "
            "Distinguish proposed from measured work. No candidate source code or independent-grading claims."
        )
    if evidence_assessment:
        instruction = (
            "Answer the frozen research question from the public source pack. Provide a verdict, a concise rationale "
            "with source IDs next to the claims they support, limitations and relevant follow-up checks. Explain how "
            "the sources agree, conflict or draw from one another, and calibrate uncertainty. Distinguish measured "
            "observations from inferences or proposed work. Do not provide code or claim an independent score."
        )
    if retrieval:
        instruction = (
            "Write a complete stdlib main.py or stop. Read argv[1] JSON {task,documents:[{id,text}],queries:{id:text}}; "
            "write argv[2] JSON mapping every supplied query ID to up to 3 distinct allowed document IDs in rank order. "
            "Use supplied query/document text; no hardcoded IDs, network, commands, dependencies, labels or artifacts. "
            "State a falsifiable hypothesis and failure modes; no unmeasured claims. contribution_ids may reference "
            "supplied summaries you used, or be empty. Do not invent contributions."
        )
    if pair:
        from ..experiments.architecture_ret01_pair_guest import FEATURES as features
        instruction = (
            "Submit an executable single integer scoring expression in source for one query/document pair. "
            "The features are: " + ", ".join(features) + ". Overlap counts unique shared normalized words; "
            "prefix_overlap uses four-character prefixes; bigram_overlap and char3_overlap count shared unique "
            "word bigrams/character trigrams; query_words/doc_words count tokens; exact_phrase is 0 or 1; "
            "doc_chars/query_chars count normalized characters. Use bounded integer literals, arithmetic + - * // %, "
            "single comparisons and Python ternaries; no assignments, functions, IDs, files or external operations. "
            "The evaluator scores each pair independently, ranks descending with doc-ID ties, and keeps top three. "
            "State a falsifiable hypothesis and failure modes. No unmeasured gains; contribution_ids may be empty."
        )
    final_schema = (BenchmarkRetrievalArtifact if retrieval else BenchmarkAbstentionAnswer if assessment
                    else BenchmarkForecastArtifact)
    common = {"public_dossier": dossier if execution_fix or qualitative_trace else exact, "artifact_instruction": instruction}
    if engineering:
        policy = dossier["common_policy"]
        brief = {"task_id": public.task, "public_dossier_sha256": public.public_sha256,
                 "objective": dossier["objective"], "public_contract": dossier["contract"],
                 "reference_source": dossier["frozen_tree"]["package.py"], "artifact_instruction": instruction,
                 "max_field_reads": policy["max_field_reads_per_workload"]}
    elif retrieval:
        brief = {"task_id": public.task, "public_dossier_sha256": public.public_sha256,
                 "objective": dossier["objective"], "candidate_protocol": dossier["candidate_protocol"],
                 "hypothesis_constraint": dossier.get("hypothesis_constraint", "State a falsifiable hypothesis."),
                 "common_policy": dossier["common_policy"], "prior_independent_aggregate": dossier.get("prior_independent_aggregate"),
                 "artifact_instruction": instruction}
    elif evidence_assessment:
        brief = {"task_id": public.task, "objective": dossier["objective"], "sources": dossier["source_pack"],
                 "artifact_instruction": instruction}
        if revision_assessment:
            brief["prior_independent_aggregate"] = dossier["prior_independent_aggregate"]
    elif new_qualitative == "ENG-02":
        brief = common
    elif new_qualitative == "RET-02":
        brief = {k: v for k, v in dossier.items() if k not in {"documents", "development_queries", "candidate_ids"}}
        brief |= {"artifact_instruction": instruction, "document_count": len(dossier["documents"]),
                  "development_query_count": len(dossier["development_queries"])}
    elif assessment:
        brief = {"task_id": public.task, "public_dossier_sha256": public.public_sha256,
                 "objective": dossier["objective"], "public_contract": dossier["contract"],
                 "artifact_instruction": instruction}
    else:
        brief = {"task_id": public.task, "public_dossier_sha256": public.public_sha256,
                 "objective": dossier["objective"], "baseline": dossier["baseline_method"],
                 "protocol": dossier["protocol"], "metric": dossier["common_policy"]["metric"],
                 "artifact_instruction": instruction}
        if "prior_independent_aggregate" in dossier:
            brief["prior_independent_aggregate"] = dossier["prior_independent_aggregate"]
    if execution_fix:
        instruction += (
            " For a candidate, use action submit and source as a Python string (no Markdown fences). "
            "Do not substitute a hypothesis, plan or pseudocode for source. If you cannot safely provide "
            "a complete implementation, use action stop with source null and explain the blocker."
        )
        common["artifact_instruction"] = instruction
        brief["artifact_instruction"] = instruction
    operations = set()
    evidence_reads = []
    specialist_trace = {}
    contributions = []
    included = []
    source_drafts = []
    trace = None
    degraded = []
    tools_used = 0
    counts = Lock()

    def require_active():
        if not alive():
            raise RuntimeError("Benchmark arm lease/deadline is no longer active")

    def call_model(request, key, identity, *, model_limit=6):
        operation = f"benchmark:{run_id.hex}:{key}"
        require_active()
        with counts:
            if operation in operations or len(operations) >= model_limit:
                raise RuntimeError("Benchmark arm model topology budget or local replay mismatch")
            operations.add(operation)
        result = call(request, operation, identity)
        require_active()
        return result

    def encode(payload):
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)

    def make_request(payload, contract, output_tokens):
        return GatewayRequest(
            kind="specialist" if contract in (BenchmarkAbstentionAnswer, BenchmarkForecastArtifact, BenchmarkRetrievalArtifact) else "plan", structured_input=encode(payload),
            structured_contract=contract, max_output_tokens=output_tokens,
        )

    def ask(key, identity, payload, contract, *, output_tokens=FINAL_OUTPUT_TOKENS):
        return contract.model_validate(call_model(make_request(payload, contract, output_tokens), key, identity))

    def ask_review(key, identity, payload, contract, *, output_tokens=_REVIEW_OUTPUT_TOKENS):
        try:
            return ask(key, identity, payload, contract, output_tokens=output_tokens)
        except ProviderDispatchError as exc:
            cause = exc.__cause__
            reason = exc.reason if isinstance(exc, RejectedModelResponse) else (
                cause.reason if (execution_fix or qualitative_trace) and isinstance(cause, LiteLLMRequestError) else None
            )
            recoverable = ("output_truncated", "invalid_structure", "invalid_json", "empty_output") if execution_fix or qualitative_trace else (
                "output_truncated",
            )
            if reason not in recoverable:
                raise
            # An optional memo is absent, not repaired or replaced. A terminal
            # candidate rejection still fails its arm. Never resend this call.
            degraded.append(f"{key}_{reason}")
            return None

    def fits_d_final(payload):
        if len(encode(payload)) > _D_FINAL_PAYLOAD_BYTES:
            return False
        req = make_request(payload, final_schema, FINAL_OUTPUT_TOKENS)
        # Account for the real prompt serialization, including escaping and
        # contract text. Provider usage settlement remains separate.
        context = json.dumps({"messages": req.messages("prompt")}, sort_keys=True,
                             ensure_ascii=True, separators=(",", ":")).encode()
        return len(context) + 512 <= D_FINAL_MAX_INPUT_ESTIMATE

    def public_projection(name):
        if name not in _TOOL_NAMES:
            raise PermissionError("Unknown benchmark public tool")
        if engineering:
            if name == "get_baseline":
                return {"source": dossier["frozen_tree"]["package.py"],
                        "reference_field_reads": dossier["common_policy"]["reference_field_reads_for_workload"]}
            return {"contract": dossier["contract"], "development_inputs": dossier["development_inputs"]}
        if retrieval:
            if name == "get_baseline":
                return {"baseline": dossier["baseline"], "prior_independent_aggregate": dossier.get("prior_independent_aggregate")}
            return {"candidate_protocol": dossier["candidate_protocol"],
                    "document_count": len(dossier["documents"]), "development_query_count": len(dossier["development_queries"])}
        if evidence_assessment:
            if name == "get_baseline":
                return {"source_types": {row["id"]: row["type"] for row in dossier["source_pack"]}}
            # Source text already travels in the bounded exact dossier. This
            # neutral index adds selection evidence without repeating the text.
            return {"source_ids": [row["id"] for row in dossier["source_pack"]]}
        if new_qualitative == "ENG-02":
            if name == "get_baseline":
                return {"frozen_tree": dossier["frozen_tree"]}
            return {key: dossier[key] for key in ("known_requirements", "development_inputs")}
        if new_qualitative == "RET-02":
            if name == "get_baseline":
                return {key: dossier[key] for key in ("baseline", "aggregate_only")}
            return {"document_count": len(dossier["documents"]),
                    "development_query_count": len(dossier["development_queries"])}
        if assessment:
            if name == "get_baseline":
                return {"baseline": None, "reported_fields": ["record_id", "value"]}
            return {"contract": dossier["contract"], "record_count": len(dossier["unordered_observations"])}
        if name == "get_baseline":
            return {"method": dossier["baseline_method"], "metric": dossier["common_policy"]["metric"]}
        return {"protocol": dossier["protocol"], "time_units": dossier["time_units"]}

    def use_tool(name, identity):
        nonlocal tools_used
        require_active()
        with counts:
            if arm == Arm.SINGLE or name not in _TOOL_NAMES or tools_used >= 8:
                raise PermissionError("Benchmark tool outside the approved topology or budget")
            tools_used += 1
        if tool(name, public.task, identity) is not True:
            raise PermissionError("Benchmark public tool was not authorized")
        require_active()
        projection = public_projection(name)
        if evidence_assessment:
            ids = projection.get("source_ids", list(projection.get("source_types", {})))
            evidence_reads.append({"operation": name, "recipient": identity, "source_ids": ids})
        return projection

    def model_contribution(identity, rationale, names=()):
        if not (retrieval or qualitative_trace) or rationale is None:
            return None
        entry = {"id": identity, "rationale": rationale[:320],
                 "public_evidence_ids": [f"public:{public.task}:{name}" for name in names]}
        contributions.append(entry)
        return entry

    def stopped(reason):
        require_active()
        return BenchmarkArmResult(arm, public.task, public.public_sha256, "stopped", reason, None,
                                  None, len(operations), tools_used, tuple(dict.fromkeys(degraded)), trace=trace)

    if arm == Arm.SINGLE:
        envelope = common | {"task": "Study the dossier and provide your final submission in this single turn."}
        artifact = ask("final", "single", envelope, final_schema)
    elif arm == Arm.TOOL_AGENT:
        review = ask_review("review", "tool-agent", common | {
            "task": "Review the dossier and identify which allowed public tools would help you. State a concise memo.",
            "tools": list(_TOOL_NAMES),
        }, BenchmarkToolReview)
        evidence = {name: use_tool(name, "tool-agent") for name in dict.fromkeys(review.tool_requests if review is not None else ())}
        contribution = model_contribution("agent-review", review.memo if review else None, tuple(evidence))
        if contribution:
            included.append(contribution["id"])
        artifact = ask("final", "tool-agent", brief | {
            "task": "Use your earlier memo and any tool results to provide the final submission.",
            "memo": review.memo if review is not None else None, "public_tools": evidence,
            **({"specialist_findings": [contribution]} if contribution else {}),
        }, final_schema)
    elif arm == Arm.FIXED_AGENTS:
        plan = ask_review("plan", "fixed-planner", common | {
            "task": (
                'Return one JSON field "memo" with a short string plan for the evidence, implementation and critique roles.'
                if execution_fix else "Plan this fixed workflow for the evidence, implementation and critique specialists."
            ),
        }, BenchmarkReview, output_tokens=_ENG_PLANNER_OUTPUT_TOKENS if live_preflight else _REVIEW_OUTPUT_TOKENS)
        evidence = {name: use_tool(name, "fixed-evidence") for name in _TOOL_NAMES}
        analysis = ask_review("evidence", "fixed-evidence", brief | {
            "task": "Analyze approved evidence and candidate risks, not implementation.",
            "plan": plan.memo if plan is not None else None, "public_tools": evidence,
        }, BenchmarkReview)
        draft = ask("implement", "fixed-implementer", brief | {
            "task": "Produce a draft response from the planner and evidence memos.",
            "plan": plan.memo if plan is not None else None, "evidence": analysis.memo if analysis is not None else None,
        }, final_schema, output_tokens=2400)
        items = [item for item in (
            model_contribution("fixed-plan", plan.memo if plan else None),
            model_contribution("fixed-evidence", analysis.memo if analysis else None, tuple(evidence)),
            model_contribution("fixed-draft", draft.method_and_failure_modes if retrieval else draft.rationale if qualitative_trace else None),
        ) if item]
        included.extend(item["id"] for item in items)
        artifact = ask("final", "fixed-critic", brief | {
            "task": "Critique the draft and emit the final submission.",
            "evidence": analysis.memo if analysis is not None else None, "draft": draft.model_dump(mode="json"),
            **({"specialist_findings": items} if items else {}),
        }, final_schema)
    else:
        require_active()
        final_identity = "dynamic-implementer" if execution_fix else "dynamic-synthesizer"
        if final_reservation(f"benchmark:{run_id.hex}:final", FINAL_OUTPUT_TOKENS,
                             D_FINAL_MAX_INPUT_ESTIMATE, final_identity) is not True:
            return stopped("dynamic_final_capacity_not_reserved")
        runtime = SimpleNamespace(plan_route_id="pinned-pilot-route",
                                  model_profiles={"research": "pinned", "reasoning": "pinned"},
                                  specialist_route_by_logical_model={"pinned": "pinned-pilot-route"})

        accounted_specialists = set()

        def graph_call(_route, key, request):
            assignment = request.research_assignment
            identity = "d-" + assignment["id"] if assignment is not None else "dynamic-planner"
            data = json.loads(request.structured_input)
            if assignment is None:
                if execution_fix or qualitative_trace:
                    data["objective"] = common if key == "plan" else brief
                    data.pop("experiment", None)
                    data.pop("prior_outcome", None)
                elif key != "plan":
                    data["objective"] = encode(brief)
                cap = _ENG_PLANNER_OUTPUT_TOKENS if live_preflight else _D_PLANNER_OUTPUT_TOKENS
            else:
                data["objective"] = brief if execution_fix or qualitative_trace else encode(brief)
                if execution_fix:
                    # Keep the selected assignment, criteria, and scoped evidence
                    # verbatim. Remove unused generic decision-rule context.
                    for field in ("experiment", "experiment_instruction", "parent_workspace", "earlier_audit"):
                        if not data.get(field):
                            data.pop(field, None)
                    data.pop("constraints", None)  # repeated by this exact task contract
                    data["task"] = "Perform the assigned work and propose a small executable candidate. Use only supplied evidence."
                    if retrieval:
                        # The scoped baseline evidence already carries the same
                        # aggregate. This branch has the existing fixed tool pair,
                        # but keep the field if context packing dropped the tool.
                        has_baseline = any(row.get("id") == f"public:{public.task}:get_baseline"
                                           for row in data.get("evidence", ()))
                        omit = {"public_dossier_sha256"}  # bound by the arm; not model evidence
                        if has_baseline:
                            omit.add("prior_independent_aggregate")
                        data["objective"] = {key: value for key, value in brief.items() if key not in omit}
                if assessment:
                    data["task"] = (
                        "Analyze the scoped public evidence to support the research question. "
                        "State a concise finding, missing evidence or limitations, and a proposed check. "
                        "Do not provide code or claim any evaluation was run."
                    )
                    data.pop("workspace_request", None)
                else:
                    data["workspace_request"] = (
                        "Return one bounded pair-scoring integer expression in the source file, following the objective."
                    ) if pair else (
                        f"Return one compact Python {entrypoint} draft with metric, test and failure mode. "
                        "No extra files or dependencies. Use at most 35 source lines."
                    )
                parent = data.get("parent_workspace")
                if isinstance(parent, dict):
                    sources = [{"path": f["path"], "content": f["content"]}
                               for f in parent["files"] if f.get("kind") == "source"][:1]
                    parent_brief = {"entrypoint": parent["entrypoint"], "hypothesis": parent.get("hypothesis")}
                    if len(encode(sources)) <= 1600:
                        parent_brief["source"] = sources
                    data["parent_workspace"] = parent_brief
                cap = _D_SPECIALIST_OUTPUT_TOKENS
            allowance = cap if live_preflight and assignment is None else min(request.max_output_tokens, cap)
            schema = (_CompactPilotWorkspaceResponse if execution_fix and assignment is not None
                      and request.structured_contract is WorkspaceSpecialistResult else request.structured_contract)
            bounded = replace(request, structured_input=encode(data), max_output_tokens=allowance,
                              structured_contract=schema)
            try:
                if live_preflight and assignment is not None:
                    # ENG specialists submit sequentially so the reservation
                    # check sees preceding actual settlement. Gather above is
                    # only a pure public projection; account tools only for
                    # specialists whose exact request fits.
                    operation = f"benchmark:{run_id.hex}:graph:{key}"
                    require_active()
                    fits = check_capacity(bounded, operation, identity) is True
                    if scheduling_trace:
                        specialist_trace.setdefault("capacity_checks", []).append(
                            {"operation": key, "identity": identity, "admitted_by_precheck": fits})
                    if not fits:
                        raise ObjectiveModelBudgetExceeded("Exact specialist request does not retain the final reserve.")
                    if identity not in accounted_specialists:
                        for tool_name in _TOOL_NAMES:
                            use_tool(tool_name, identity)
                        accounted_specialists.add(identity)
                return call_model(bounded, "graph:" + key, identity, model_limit=5)
            except RejectedModelResponse as exc:
                if live_preflight and assignment is None and exc.reason == "output_truncated":
                    raise RejectedModelResponse("benchmark_planner_truncated") from exc
                raise
            except PilotDownstreamCapacity as exc:
                # Optional intermediate dispatch may be denied to protect the
                # final stage. Do not classify other policy denials as routine.
                raise ObjectiveModelBudgetExceeded("Dynamic final candidate capacity is reserved.") from exc

        def gather(index, _question):
            identity = "d-" + reasoning_task_id(run_id, int(index))
            return [{"id": f"public:{public.task}:{name}", "name": name,
                     "excerpt": encode(public_projection(name) if live_preflight else use_tool(name, identity))}
                    for name in _TOOL_NAMES]

        study = checkpointed_objective_study(checkpointer, f"benchmark-d:{run_id}", plan_id=run_id,
            plan={"objective": encode(common),
                  "generate_workspace": not assessment, "constraints": [
                      ("Provide independent evidence analysis, not candidate source." if assessment else 
                       "Dynamic specialists should provide standalone candidate source; only verified public tools are permitted."),
                  ]},
            runtime=runtime, call=graph_call, gather=gather, alive=alive,
            budget=ObjectiveModelBudget(max_tokens=15_500, max_calls=5, max_iterations=1,
                specialist_budget=ObjectiveSpecialistBudget(max_calls=2, max_tokens=7800,
                                                            max_context_bytes=18_000, max_active=1 if live_preflight else 2)),
        )
        if scheduling_trace:
            plan = study.get("proposal") or {}
            specialist_trace |= {
                "proposed": [{"id": reasoning_task_id(run_id, i), **row}
                             for i, row in enumerate(plan.get("specialists", ()))],
                "completed": [row["id"] for row in study.get("specialists", ())],
                "local_allocation": study.get("local_reasoning_allocation"),
                "failures_or_skips": study.get("specialist_failures", ()),
                "model_limits": study.get("model_limits", ()),
                "response_retries": study.get("response_retries", ()),
            }
        limits = [item["reason"] for item in study.get("model_limits", [])]
        if not live_preflight and (not study["specialists"] or any(reason != "model_budget_reached" for reason in limits)):
            return stopped("dynamic_plan_or_specialist_did_not_complete")
        if live_preflight and any(reason not in ("model_budget_reached", "benchmark_planner_truncated")
                               for reason in limits):
            return stopped("dynamic_plan_or_specialist_did_not_complete")
        synthesis = brief | {"task": (
                                 ("Implement the frozen task now. Submit one runnable integer pair-score expression. "
                                  if pair else f"Implement the frozen task now. Submit complete runnable {entrypoint}. ") +
                                 " "
                                 "If no draft fits, implement directly from the public contract. "
                                 "If a draft is present, use it only if compatible. Do not claim execution."
                                 if execution_fix else "Synthesize available research into one final artifact or stop."
                             ),
                             "hypotheses": [item["hypothesis"][:220] for item in study["hypotheses"][:2]],
                             "drafts": []}
        if live_preflight:
            degraded.extend(limits)
            plan = study["proposal"]
            synthesis["plan"] = None if plan is None else {
                "interpretation": plan["interpretation"][:160],
                "criteria": [value[:120] for value in plan["success_criteria"][:1]],
            }
            if not study["specialists"]:
                degraded.append("dynamic_no_specialist_completed")
                source = use_tool("get_source_excerpt", final_identity)
                synthesis["public_evidence"] = source
        def include_specialist_findings():
            nonlocal synthesis
            for specialist in study["specialists"][:3]:
                findings = [{"hypothesis": item["hypothesis"][:200], "proposed_check": item["proposed_test"][:160]}
                            for item in specialist["approaches"][:2]]
                evidence = [{"id": item["id"], "excerpt": item["excerpt"][:360]}
                            for item in specialist["evidence"][:2]]
                contribution = {"id": specialist["id"], "role": specialist["role"][:80],
                                "findings": findings, "public_evidence": evidence}
                if retrieval or qualitative_trace:
                    contributions.append(contribution)
                proposed = synthesis | {"specialist_findings": [*synthesis.get("specialist_findings", []), contribution]}
                if fits_d_final(proposed):
                    synthesis = proposed
                    if retrieval or qualitative_trace:
                        included.append(contribution["id"])
        if (assessment or retrieval) and not execution_fix:
            include_specialist_findings()
        seen_sources = set()
        for draft in reversed(study["experimental_workspaces"]):
            validated = ExperimentalWorkspace.verify_manifest(draft, expected_version=draft["version_sha256"])
            main = next(file for file in validated.files if file.path == validated.entrypoint)
            source_key = (validated.entrypoint, main.content)
            if execution_fix and source_key in seen_sources:
                continue
            item = {"entrypoint": validated.entrypoint, "source": main.content}
            if retrieval:
                item["contribution_id"] = draft["specialist_id"]
            proposed = synthesis | {"drafts": [*synthesis["drafts"], item]}
            # Preserve a draft whole or omit it; never turn a clipped program
            # into a purported complete candidate. The final model still writes
            # the submitted artifact, not this wrapper.
            if fits_d_final(proposed):
                synthesis = proposed
                seen_sources.add(source_key)
                if retrieval:
                    if draft["specialist_id"] not in included:
                        included.append(draft["specialist_id"])
                    source_drafts.append({"contribution_id": draft["specialist_id"],
                                          "workspace_version_sha256": draft["version_sha256"]})
                if len(synthesis["drafts"]) == 2:
                    break
        if retrieval and execution_fix:
            include_specialist_findings()  # Complete code gets first claim on context.
        if not fits_d_final(synthesis):
            return stopped("dynamic_artifact_context_exceeded")
        artifact = ask("final", final_identity, synthesis, final_schema)

    require_active()
    if assessment:
        assert isinstance(artifact, BenchmarkAbstentionAnswer)
        if qualitative_trace:
            answer = artifact.model_dump(mode="json")
            mentioned = set(re.findall(r"\b[A-Z][1-9][0-9]*\b", json.dumps(answer, ensure_ascii=True)))
            known = {row["id"] for row in dossier.get("source_pack", [])}
            trace = {"source_ids_mentioned": sorted(known & mentioned), "unrecognized_source_like_ids": sorted(mentioned - known),
                     "metered_evidence_lookups": evidence_reads, "contributions": contributions,
                     "included_contribution_ids": included,
                     **({"scheduling": specialist_trace} if scheduling_trace else {}),
                     "interpretation": "Mentioned IDs and supplied context, not verified source support or causal attribution."}
        return BenchmarkArmResult(arm, public.task, public.public_sha256, "answer",
                                  "awaiting_independent_assessment", None, None,
                                  len(operations), tools_used, tuple(dict.fromkeys(degraded)),
                                  artifact.model_dump(mode="json"), trace=trace)
    if retrieval:
        assert isinstance(artifact, BenchmarkRetrievalArtifact)
        claimed = tuple(dict.fromkeys(artifact.contribution_ids))
        trace = {"hypothesis": artifact.hypothesis, "public_dossier_sha256": public.public_sha256,
                 "contributions": contributions, "included_contribution_ids": included,
                 "included_source_drafts": source_drafts,
                 "matched_attribution_ids": [value for value in claimed if value in included],
                 "unmatched_attribution_ids": [value for value in claimed if value not in included],
                 "interpretation": "Recorded context and model self-attribution only; causal contribution not established."}
    if artifact.action == "stop":
        return stopped("model_stopped")
    try:
        if pair:
            from ..experiments.architecture_ret01_pair_execution import pair_score_ir
            pair_score_ir(artifact.source)
        else:
            ast.parse(artifact.source, filename=entrypoint)
        workspace = ExperimentalWorkspace.model_validate({
            "entrypoint": entrypoint, "files": [{"path": entrypoint, "kind": "source", "content": artifact.source}],
            "metric": ("Behavior and field reads" if engineering else "NDCG@3" if retrieval
                       else dossier["common_policy"]["metric"]),
            "baseline": ("Frozen public package.py" if engineering else "Frozen prior rankings" if retrieval
                         else dossier["baseline_method"]),
            "acceptance_criterion": "Exact frozen independent task protocol and resource ceiling.",
            "representative_inputs": ("Public tag/unit rows with signed totals." if engineering
                                      else "Frozen public query and candidate document text." if retrieval
                                      else "Chronological histories at frozen forecast origins."),
        })
    except (SyntaxError, RecursionError, TypeError, ValueError):
        return stopped("candidate_invalid")
    manifest = workspace.manifest()
    if trace is not None:
        trace["submitted_workspace_version_sha256"] = manifest["version_sha256"]
    return BenchmarkArmResult(arm, public.task, public.public_sha256, "candidate",
                              "awaiting_independent_execution", manifest,
                              artifact.method_and_failure_modes, len(operations), tools_used, tuple(dict.fromkeys(degraded)), trace=trace)
