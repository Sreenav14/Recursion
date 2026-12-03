"""FastAPI BFF for Recursion (backend only — no UI): a thin adapter
over CampaignService (contract C-3).

The API owns no campaign state: creates, commands, reads, the report
and the SSE event stream all go through CampaignService, which owns
the one lifecycle (C-1), the C-4 event log and the budget/job
machinery. The previous parallel campaign store, transition table and
private event log are deleted, not wrapped.

C-3 rules enforced here:
- Commands (freeze/start/pause/resume/cancel) REQUIRE an
  Idempotency-Key (missing -> 400); a replay is answered from the
  idempotency record BEFORE the If-Match precondition is checked.
- Commands require If-Match (428 missing, 412 stale); ETag is the
  campaign row_version, rendered as a decimal string like all money.
- Invalid lifecycle commands -> 409; cross-workspace access -> 404
  (no existence leak); 401 missing/invalid token; 422 validation.
- Lists use keyset pagination: ``next_cursor`` is a real cursor
  whenever more records exist, never null mid-walk.
- SSE replays the service's C-4 event log; a stale Last-Event-ID
  (past the end of the log) yields one ``snapshot_reset`` event
  carrying the current campaign snapshot.

Errors are RFC 9457 problems (kernel ``Problem``) with a stable
``code`` and ``request_id``. Real OIDC provider wiring and PostgreSQL
persistence remain named integration gates.
"""

import base64
import binascii
import hashlib
import json
from dataclasses import asdict
from datetime import datetime, timezone
from itertools import islice
from math import ceil
from typing import Literal
from urllib.parse import quote
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.concurrency import run_in_threadpool

from ..campaigns import CampaignService, CampaignSpec, InvalidTransition, UnknownCampaign
from ..campaigns.budget import ApprovalStatus, BudgetApproval
from ..campaigns.reporting import CampaignReport
from ..campaigns.state import ACTIVE_STATES
from ..experiments.opensearch import OpenSearchError
from ..experiments.local_word_vectors import NoVectorSignal
from ..experiments.config import CandidateConfig, validate_candidate
from ..kernel import Problem, Scope, fingerprint
from ..knowledge.embeddings import EmbeddingError
from ..knowledge.opensearch import OpenSearchKnowledgeIndex
from ..knowledge.retrieval import KnowledgeRetrievalSettings, search_knowledge
from .auth import Principal, TokenError, TokenVerifier
from .contracts import (
    ApprovalDecision, ApprovalView, ArtifactCreate, ArtifactView, AttemptView, BaselineMiss,
    BaselinePreview, BaselinePreviewRequest, BudgetChangeRequest, CandidateProposal,
    DevelopmentChange, DevelopmentComparison, DevelopmentComparisonRequest,
    DraftResearchControl, DraftResearchRequest, EvidenceDocument,
    BudgetView, CampaignCreate, CampaignPatch,
    CampaignView, CorpusCreate, CorpusDocumentView, CorpusView, DatasetImportView, DatasetView, DatasetVersionView,
    EvaluationView, ExperimentView,
    FreezeRequest, HypothesisView, KnowledgeBuildView, KnowledgeCorpusView, MembershipView, MetricView,
    Page, ProjectCreate, ProjectPatch,
    ProjectView, ProtocolCreate, ProtocolView, RoleAssignment, SourceVersionView, SplitSummary,
    UserView, WorkerCapabilitiesView, WorkspaceCreate, WorkspaceView,
)
from .object_storage import MemoryObjectStorage, ObjectRef, ObjectStorageError, sha256_hex
from .durable_reports import PostgresReportCatalog
from .runtime_mode import ApiMode
from .store import CorpusRecord, MembershipRecord, ProjectRecord, Store, report_bytes

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # spec 4.3 suggested per-document cap
MAX_CORPUS_BYTES = 100 * 1024 * 1024
VISIBLE_EVALUATION_STAGES = {"development", "validation"}
TEXT_KINDS = {"text", "markdown"}
TEXT_MEDIA_TYPES = {"text/plain", "text/markdown", "text/x-markdown"}

W = "/api/v1/workspaces/{workspace_id}"
P = W + "/projects/{project_id}"
C = P + "/campaigns/{campaign_id}"
E = C + "/experiments/{experiment_id}"


def _not_found(what: str) -> Problem:
    return Problem(404, "RESOURCE_NOT_FOUND", "Not Found", f"{what} not found.")


def _encode_cursor(last_id: str) -> str:
    return base64.urlsafe_b64encode(last_id.encode("ascii")).decode("ascii")


def _decode_cursor(raw: str) -> str:
    try:
        decoded = base64.urlsafe_b64decode(raw.encode("ascii")).decode("ascii")
        UUID(decoded)  # cursors are record ids; anything else is invalid
        return decoded
    except (ValueError, binascii.Error, UnicodeDecodeError) as error:
        raise Problem(400, "INVALID_CURSOR", "Bad Request",
                      "Pagination cursor is not valid.") from error


def create_app(verifier: TokenVerifier, store: Store | None = None,
               *, service: CampaignService | None = None,
               run_in_background: bool = False, model_runtime=None,
               report_catalog: PostgresReportCatalog | None = None,
               knowledge_index: OpenSearchKnowledgeIndex | None = None, embedding_meter=None,
               runtime_mode: ApiMode | None = None) -> FastAPI:
    if runtime_mode is ApiMode.DURABLE and report_catalog is None:
        raise ValueError("Durable mode requires a PostgreSQL catalog.")
    if runtime_mode is ApiMode.DEMO and any(
        dependency is not None for dependency in (report_catalog, model_runtime, knowledge_index, embedding_meter)
    ):
        raise ValueError("Demo mode cannot use durable or model dependencies.")
    if knowledge_index is not None and report_catalog is None:
        raise ValueError("Durable knowledge requires a PostgreSQL catalog.")
    store = store or Store()
    service = service or CampaignService(publish_report=store.publish_report)
    app = FastAPI(title="Recursion API", version="1.0.0")
    app.state.store = store
    app.state.service = service

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request.state.request_id = f"req-{uuid4().hex}"
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        if runtime_mode is not None:
            response.headers["X-Recursion-Mode"] = runtime_mode.value
        return response

    @app.exception_handler(Problem)
    async def problem_handler(request: Request, error: Problem):
        return JSONResponse(
            status_code=error.status,
            content=error.to_dict(getattr(request.state, "request_id", None)))

    @app.exception_handler(ObjectStorageError)
    async def storage_handler(request: Request, error: ObjectStorageError):
        problem = Problem(503, "OBJECT_STORAGE_UNAVAILABLE", "Service Unavailable", str(error))
        return await problem_handler(request, problem)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, error: RequestValidationError):
        errors = [
            {"loc": [str(part) for part in item["loc"]], "msg": item["msg"], "type": item["type"]}
            for item in error.errors()
        ]
        problem = Problem(422, "VALIDATION_FAILED", "Validation Failed",
                          "Request payload failed validation.", errors=errors)
        return JSONResponse(status_code=422, content=problem.to_dict(
            getattr(request.state, "request_id", None)))

    @app.exception_handler(StarletteHTTPException)
    async def http_handler(request: Request, error: StarletteHTTPException):
        problem = Problem(error.status_code, "HTTP_ERROR", "HTTP Error", str(error.detail))
        return JSONResponse(status_code=error.status_code, content=problem.to_dict(
            getattr(request.state, "request_id", None)))

    # --- auth + scope helpers -------------------------------------------------

    def principal(request: Request) -> Principal:
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise Problem(401, "UNAUTHENTICATED", "Unauthorized", "Missing bearer <redacted>")
        try:
            identity = verifier.verify(header.removeprefix("Bearer ").strip())
        except TokenError as error:
            raise Problem(401, "TOKEN_INVALID", "Unauthorized", str(error)) from error
        with store.mutation_lock:
            store.users.add(identity.subject)
        return identity

    def require_role(workspace_id: UUID, who: Principal, *roles: str) -> None:
        member = store.memberships.get(workspace_id, {}).get(who.subject)
        if member is None:
            raise _not_found("Workspace")
        if member.role not in roles:
            raise Problem(403, "INSUFFICIENT_ROLE", "Forbidden", "Your workspace role cannot perform this action.")

    def require_active_project(proj: ProjectRecord) -> None:
        if proj.archived:
            raise Problem(409, "PROJECT_ARCHIVED", "Conflict", "The project is archived.")

    def workspace(request: Request, workspace_id: UUID, who: Principal = Depends(principal)):
        if runtime_mode is ApiMode.DURABLE:
            raise _not_found("Workspace")
        record = store.workspaces.get(workspace_id)
        if record is None:
            raise _not_found("Workspace")
        if request.method in ("GET", "HEAD"):
            require_role(workspace_id, who, "owner", "developer", "viewer")
        else:
            require_role(workspace_id, who, "owner", "developer")
        return record

    def owner(ws=Depends(workspace), who: Principal = Depends(principal)):
        require_role(ws.id, who, "owner")
        return ws

    def project(request: Request, project_id: UUID, ws=Depends(workspace)):
        record = store.projects.get(project_id)
        if record is None or record.workspace_id != ws.id:
            raise _not_found("Project")
        if request.method == "POST":
            require_active_project(record)
        return record

    def campaign(campaign_id: UUID, proj=Depends(project)):
        try:
            return service.get(campaign_id, workspace_id=proj.workspace_id, project_id=proj.id)
        except UnknownCampaign:
            raise _not_found("Campaign") from None

    def campaign_read(request: Request, workspace_id: UUID, project_id: UUID, campaign_id: UUID,
                      who: Principal = Depends(principal)):
        try:
            return campaign(campaign_id, project(request, project_id, workspace(request, workspace_id, who))), None
        except Problem as error:
            if error.status != 404 or report_catalog is None:
                raise
        try:
            published = report_catalog.get(Scope(workspace_id=workspace_id, project_id=project_id), campaign_id, who)
        except Exception:
            raise Problem(503, "REPORT_CATALOG_UNAVAILABLE", "Service Unavailable",
                          "The published report catalog could not be read.") from None
        if published is None:
            raise _not_found("Campaign")
        return None, published

    def resolve_corpus(corpus_version_id: UUID, workspace_id: UUID, project_id: UUID) -> CorpusRecord:
        record = store.corpora.get(corpus_version_id)
        if record is None or (record.workspace_id, record.project_id) != (workspace_id, project_id):
            raise _not_found("Corpus version")
        return record

    def resolve_source_version(version_id: UUID, workspace_id: UUID, project_id: UUID):
        entry = store.source_versions.get(version_id)
        if entry is None or (entry[0].workspace_id, entry[0].project_id) != (workspace_id, project_id):
            raise _not_found("Source version")
        return entry

    def drive_queued(record) -> None:
        # A cancel can arrive after the 202 and before the task begins.
        try:
            service.run_campaign(record.id, workspace_id=record.workspace_id,
                                 project_id=record.project_id)
        except InvalidTransition:
            if record.status not in ("cancelling", "cancelled"):
                raise

    def idempotent(request: Request, who: Principal, route: str, payload: bytes, produce, *,
                   required: bool = False, roles: tuple[str, ...] = ("owner", "developer"),
                   prepare=None):
        """Creates: same key + same payload replays; different payload 409.
        (Commands use the stricter run_command below: key required.)"""
        key = request.headers.get("Idempotency-Key")
        if required and not key:
            raise Problem(400, "IDEMPOTENCY_KEY_REQUIRED", "Bad Request", "Supply an Idempotency-Key header.")
        if key and (not key.strip() or len(key) > 128):
            raise Problem(400, "INVALID_IDEMPOTENCY_KEY", "Bad Request",
                          "Idempotency-Key must contain 1 to 128 characters.")
        digest = hashlib.sha256(payload).hexdigest() if key else None
        slot = (who.subject, route, key)

        def authorize_and_replay():
            if workspace_id := request.path_params.get("workspace_id"):
                require_role(UUID(workspace_id), who, *roles)
            if project_id := request.path_params.get("project_id"):
                require_active_project(store.projects[UUID(project_id)])
            if key and slot in store.idempotency:
                old_digest, status, body = store.idempotency[slot]
                if old_digest != digest:
                    raise Problem(409, "IDEMPOTENCY_MISMATCH", "Conflict",
                                  "Idempotency-Key was already used with a different payload.")
                return JSONResponse(status_code=status, content=body)

        if prepare is not None:
            with store.mutation_lock:
                replay = authorize_and_replay()
                if replay is not None:
                    return replay
            # The storage writes are content-addressed. Concurrent preparations
            # can reuse the same blob, and only one response is committed per key.
            prepared = prepare()

        with store.mutation_lock:
            replay = authorize_and_replay()
            if replay is not None:
                return replay
            response = produce() if prepare is None else produce(prepared)
            if key:
                store.idempotency[slot] = (digest, response.status_code, json.loads(response.body))
            return response

    def keyset_page(items: list[dict], limit: int, cursor: str | None, key: str = "id") -> dict:
        """Keyset pagination over insertion order, keyed by record id.
        ``next_cursor`` is set exactly when more records remain."""
        if cursor is not None:
            last_id = _decode_cursor(cursor)
            index = next((i for i, item in enumerate(items) if item[key] == last_id), None)
            if index is None:
                raise Problem(400, "INVALID_CURSOR", "Bad Request",
                              "Pagination cursor does not match any record in this list.")
            items = items[index + 1:]
        page_items = items[:limit]
        next_cursor = _encode_cursor(page_items[-1][key]) if len(items) > limit else None
        return {"items": page_items, "next_cursor": next_cursor}

    def model_page(items: list, limit: int, cursor: str | None) -> JSONResponse:
        return JSONResponse(content=keyset_page(
            [item.model_dump(mode="json") for item in items], limit, cursor))

    def catalog_page(limit: int, cursor: str | None) -> dict:
        # Include the scoped anchor and one lookahead row so keyset_page
        # can reject missing anchors and emit the existing cursor format.
        if cursor is None:
            return {"limit": limit + 1}
        return {"after": UUID(_decode_cursor(cursor)), "limit": limit + 2}

    def check_if_match(request: Request, campaign_record) -> None:
        if_match = request.headers.get("If-Match")
        if if_match is None:
            raise Problem(428, "PRECONDITION_REQUIRED", "Precondition Required",
                          "Campaign commands require an If-Match header.")
        try:
            expected = int(if_match.strip().strip('"').removeprefix("W/"))
        except ValueError:
            expected = -1
        if expected != campaign_record.revision:
            raise Problem(412, "ETAG_MISMATCH", "Precondition Failed",
                          "If-Match does not match the campaign's current version.")

    async def run_command(request: Request, who: Principal, campaign_record,
                          command: str, produce, *, prepare=None) -> JSONResponse:
        """The C-3 command gate, in order: Idempotency-Key required
        (400) -> replay answered BEFORE If-Match -> If-Match (428/412)
        -> the service transition (409 on an invalid one)."""
        key = request.headers.get("Idempotency-Key")
        if not key:
            raise Problem(400, "IDEMPOTENCY_KEY_REQUIRED", "Bad Request",
                          "Campaign commands require an Idempotency-Key header.")
        payload = await request.body()
        def guarded(*args):
            check_if_match(request, campaign_record)
            return produce(*args)

        def prepare_if_current():
            check_if_match(request, campaign_record)
            return prepare()

        return await run_in_threadpool(idempotent, request, who, f"campaign_{command}:{campaign_record.id}",
                                       payload, guarded, prepare=prepare_if_current if prepare else None)

    def service_call(fn):
        """Map service errors onto C-3 problems."""
        try:
            return fn()
        except InvalidTransition as error:
            raise Problem(409, "CAMPAIGN_STATE_CONFLICT", "Conflict", str(error)) from error
        except ValidationError as error:
            errors = [{"loc": [str(p) for p in item["loc"]], "msg": item["msg"],
                       "type": item["type"]} for item in error.errors()]
            raise Problem(422, "VALIDATION_FAILED", "Validation Failed",
                          "Request payload failed validation.", errors=errors) from error
        except ValueError as error:
            raise Problem(409, "CAMPAIGN_STATE_CONFLICT", "Conflict", str(error)) from error

    # --- views ------------------------------------------------------------------

    def campaign_view(record) -> dict:
        return CampaignView(
            id=record.id, workspace_id=record.workspace_id, project_id=record.project_id,
            objective=record.objective, hypothesis=record.hypothesis,
            created_at=record.created_at, baseline_config=validate_candidate(record.baseline_config),
            status=record.status, outcome=record.outcome, frozen=record.frozen,
            candidate_limit=record.candidate_limit,
            budget_limit_micros=str(record.budget_limit_micros),
            minimum_gain=record.minimum_gain, row_version=str(record.revision),
            event_sequence=service.last_event_sequence(record),
            protocol_id=record.protocol_id, wait_reason=record.wait_reason,
        ).model_dump(mode="json", exclude={
            "updated_at", *(field for field in ("protocol_id", "wait_reason") if getattr(record, field) is None)
        })

    def corpus_view(record: CorpusRecord) -> CorpusView:
        return CorpusView(id=record.id, name=record.name, documents=[
            CorpusDocumentView(document_id=source_id, source_version_id=version_id,
                               content_sha256=store.source_versions[version_id][1].blob.sha256)
            for source_id, version_id in record.source_versions
        ])

    def project_view(record: ProjectRecord) -> ProjectView:
        return ProjectView(id=record.id, workspace_id=record.workspace_id, name=record.name,
                           status="archived" if record.archived else "active")

    def approval_view(approval: BudgetApproval, now: datetime) -> ApprovalView:
        return ApprovalView(
            id=approval.id, base_budget_limit_micros=str(approval.base_limit_micros),
            proposed_budget_limit_micros=str(approval.proposed_budget_limit_micros),
            reason=approval.reason, requested_by=approval.requested_by, action_sha256=approval.action_sha256,
            status=approval.status_at(now), expires_at=approval.expires_at,
            decided_by=approval.decided_by, decision_reason=approval.decision_reason)

    def membership_view(subject: str, member: MembershipRecord) -> MembershipView:
        return MembershipView(id=member.id, user_id=subject, role=member.role, revision=member.revision)

    def preserve_last_owner(members: dict[str, MembershipRecord], previous: MembershipRecord | None):
        if (previous is not None and previous.role == "owner"
                and sum(member.role == "owner" for member in members.values()) == 1):
            raise Problem(409, "LAST_WORKSPACE_OWNER", "Conflict", "A workspace must retain an owner.")

    def public_evaluations(record, experiment_id: UUID):
        return [
            item for item in service.evaluation_writer.evaluations_for(
                record.workspace_id, record.project_id, record.id, experiment_id)
            if item.stage in VISIBLE_EVALUATION_STAGES
        ]

    def public_attempts(record, experiment_id: UUID):
        return [
            item for item in service.evaluation_writer.attempts_for(
                record.workspace_id, record.project_id, record.id, experiment_id)
            if item.purpose in VISIBLE_EVALUATION_STAGES
        ]

    def evaluation_view(row) -> EvaluationView:
        return EvaluationView(
            id=row.attempt_id, attempt_id=row.attempt_id, stage=row.stage,
            evaluator_build=row.evaluator_build, passed=row.passed,
            metrics=[MetricView(**asdict(metric)) for metric in row.metrics])

    def attempt_view(row) -> AttemptView:
        return AttemptView(id=row.id, purpose=row.purpose, status=row.status)

    def experiment_views(record):
        if not record.frozen:
            return
        experiments = [(record.baseline_experiment_id, "baseline", record.baseline)]
        experiments.extend(
            (experiment_id, "candidate", config)
            for experiment_id, config in zip(record.candidate_experiment_ids, record.candidates, strict=True)
        )
        for experiment_id, kind, config in experiments:
            evaluations = public_evaluations(record, experiment_id)
            attempts = public_attempts(record, experiment_id)
            validation = next((row for row in reversed(evaluations) if row.stage == "validation"), None)
            attempt = next((row for row in reversed(attempts) if row.purpose == "validation"), None)
            status = "planned"
            if evaluations:
                status = "succeeded"
            elif any(item.status == "failed" for item in attempts):
                status = "failed"
            yield ExperimentView(
                id=experiment_id, kind=kind, config=config, status=status,
                validation=evaluation_view(validation) if validation else None,
                latest_validation_attempt=attempt_view(attempt) if attempt else None)

    def experiment(experiment_id: UUID, record=Depends(campaign)) -> ExperimentView:
        match = next((item for item in experiment_views(record) if item.id == experiment_id), None)
        if match is None:
            raise _not_found("Experiment")
        return match

    # --- health + identity ------------------------------------------------------

    @app.exception_handler(OpenSearchError)
    async def search_unavailable(request: Request, error: OpenSearchError):
        problem = Problem(503, "SEARCH_UNAVAILABLE", "Service Unavailable",
                          "The configured search backend could not complete the operation.")
        return JSONResponse(status_code=503, content=problem.to_dict(request.state.request_id))

    @app.exception_handler(EmbeddingError)
    async def embedding_unavailable(request: Request, error: EmbeddingError):
        if getattr(error, "code", None) == "embedding_quota_exhausted":
            response = await problem_handler(
                request, Problem(429, "EMBEDDING_QUOTA_EXHAUSTED", "Too Many Requests", str(error)))
            if (retry_at := getattr(error, "retry_at", None)) is not None:
                response.headers["Retry-After"] = str(max(1, ceil((retry_at - datetime.now(timezone.utc)).total_seconds())))
            return response
        problem = Problem(503, "EMBEDDING_UNAVAILABLE", "Service Unavailable",
                          str(error))
        return JSONResponse(status_code=503, content=problem.to_dict(request.state.request_id))

    @app.get("/health/live")
    def live():
        return {"status": "alive"}

    @app.get("/health/ready")
    def ready():
        store.objects.check_ready()
        service.check_search_ready()
        if report_catalog is not None:
            try:
                report_catalog.check_ready()
            except Exception:
                raise Problem(503, "CATALOG_UNAVAILABLE", "Service Unavailable",
                              "The PostgreSQL catalog is unavailable.") from None
        if knowledge_index is not None:
            knowledge_index.check_ready()
        return {"status": "ready"}

    def catalog_workspaces(who):
        return report_catalog.workspaces(who) if report_catalog is not None else []

    def creation_key(request):
        key = request.headers.get("Idempotency-Key")
        if key and (not key.strip() or len(key) > 128):
            raise Problem(400, "INVALID_IDEMPOTENCY_KEY", "Bad Request",
                          "Idempotency-Key must contain 1 to 128 characters.")
        return key

    @app.get("/api/v1/users/me", response_model=UserView)
    def me(who: Principal = Depends(principal)):
        if report_catalog is not None:
            report_catalog.register_account(who)
        memberships = {workspace_id: member.role
                       for workspace_id, subjects in store.memberships.copy().items()
                       if (member := subjects.get(who.subject)) is not None}
        memberships.update((item.id, role) for item, role in catalog_workspaces(who))
        return UserView(id=who.subject, display_name=who.display_name,
                        workspace_ids=sorted(memberships, key=str), workspace_roles=memberships)

    @app.get("/api/v1/workspaces")
    def list_workspaces(who: Principal = Depends(principal),
                        limit: int = Query(default=50, ge=1, le=100), cursor: str | None = Query(default=None)):
        if runtime_mode is ApiMode.DURABLE:
            persisted = report_catalog.workspaces(who, **catalog_page(limit, cursor))
            return keyset_page([item.model_dump(mode="json") for item, _ in persisted], limit, cursor)
        items = [WorkspaceView(id=record.id, name=record.name).model_dump(mode="json")
                 for record in store.workspaces.copy().values()
                 if who.subject in store.memberships.get(record.id, ())]
        if report_catalog is not None:
            persisted = [item.model_dump(mode="json") for item, _ in catalog_workspaces(who)]
            items = sorted({item["id"]: item for item in (*items, *persisted)}.values(), key=lambda item: item["id"])
        return keyset_page(items, limit, cursor)

    # --- workspaces + projects --------------------------------------------------

    @app.post("/api/v1/workspaces", status_code=201)
    async def create_workspace(request: Request, body: WorkspaceCreate,
                               who: Principal = Depends(principal)):
        if report_catalog is not None:
            key = creation_key(request)
            view = await run_in_threadpool(service_call, lambda: report_catalog.create_workspace(who, body.name, key))
            if view is None:
                raise Problem(403, "ACCOUNT_UNAVAILABLE", "Forbidden", "An enabled account is required.")
            return JSONResponse(status_code=201, content=view.model_dump(mode="json"))
        payload = await request.body()
        def produce():
            record = store.add_workspace(body.name, who.subject)
            view = WorkspaceView(id=record.id, name=record.name).model_dump(mode="json")
            return JSONResponse(status_code=201, content=view)
        return idempotent(request, who, "create_workspace", payload, produce)

    @app.get("/api/v1/workspaces/{workspace_id}", response_model=WorkspaceView)
    def get_workspace(request: Request, workspace_id: UUID, who: Principal = Depends(principal)):
        try:
            ws = workspace(request, workspace_id, who)
        except Problem as error:
            if error.status != 404 or report_catalog is None:
                raise
            stored = next((item for item, _ in catalog_workspaces(who) if item.id == workspace_id), None)
            if stored is None:
                raise
            return stored
        return WorkspaceView(id=ws.id, name=ws.name)

    def local_workspace_owner(request, workspace_id, who):
        try:
            return owner(workspace(request, workspace_id, who), who)
        except Problem as error:
            if error.status != 404 or report_catalog is None:
                raise
            return None

    @app.get(W + "/members", response_model=Page[MembershipView])
    def list_members(request: Request, workspace_id: UUID, limit: int = Query(default=50, ge=1, le=100),
                     cursor: str | None = Query(default=None), who: Principal = Depends(principal)):
        ws = local_workspace_owner(request, workspace_id, who)
        if ws is None:
            rows = report_catalog.administration.memberships(workspace_id, who)
            if rows is None:
                raise _not_found("Workspace")
            return model_page(rows, limit, cursor)
        return model_page([membership_view(subject, member) for subject, member in
                           store.memberships[ws.id].copy().items()], limit, cursor)

    @app.put(W + "/members/{user_id}", response_model=MembershipView, responses={201: {"model": MembershipView}})
    def assign_member(user_id: str, body: RoleAssignment, request: Request, workspace_id: UUID,
                      who: Principal = Depends(principal)):
        ws = local_workspace_owner(request, workspace_id, who)
        if ws is None:
            result = report_catalog.administration.membership_command(workspace_id, who, user_id, role=body.role)
            if result is None:
                raise _not_found("User or workspace")
            view, created = result
            return JSONResponse(status_code=201 if created else 200, headers={"ETag": f'"{view.revision}"'},
                                content=view.model_dump(mode="json"))
        with store.mutation_lock:
            require_role(ws.id, who, "owner")
            if user_id not in store.users:
                raise _not_found("User")
            members = store.memberships[ws.id]
            previous = members.get(user_id)
            if previous is not None and previous.role == body.role:
                member = previous
            else:
                preserve_last_owner(members, previous)
                member = MembershipRecord(previous.id if previous else uuid4(), body.role, uuid4())
                members[user_id] = member
            return JSONResponse(status_code=200 if previous else 201,
                                headers={"ETag": f'"{member.revision}"'},
                                content=membership_view(user_id, member).model_dump(mode="json"))

    @app.delete(W + "/members/{user_id}", status_code=204)
    def remove_member(user_id: str, request: Request, workspace_id: UUID,
                      who: Principal = Depends(principal)):
        ws = local_workspace_owner(request, workspace_id, who)
        if ws is None:
            result = report_catalog.administration.membership_command(
                workspace_id, who, user_id, match=request.headers.get("If-Match"))
            if result is None:
                raise _not_found("Membership")
            return Response(status_code=204)
        with store.mutation_lock:
            require_role(ws.id, who, "owner")
            members = store.memberships[ws.id]
            member = members.get(user_id)
            if member is None:
                raise _not_found("Membership")
            if "If-Match" not in request.headers:
                raise Problem(428, "PRECONDITION_REQUIRED", "Precondition Required",
                              "Membership removal requires an If-Match header.")
            if request.headers["If-Match"] != f'"{member.revision}"':
                raise Problem(412, "ETAG_MISMATCH", "Precondition Failed",
                              "If-Match does not match the membership revision.")
            preserve_last_owner(members, member)
            del members[user_id]
        return Response(status_code=204)

    @app.get("/api/v1/workspaces/{workspace_id}/projects")
    def list_projects(request: Request, workspace_id: UUID, who: Principal = Depends(principal),
                      limit: int = Query(default=50, ge=1, le=100),
                      cursor: str | None = Query(default=None),
                      status: Literal["active", "archived"] | None = None):
        try:
            workspace(request, workspace_id, who)
        except Problem as error:
            if error.status != 404 or report_catalog is None:
                raise
            items = report_catalog.projects(workspace_id, who, status=status, **catalog_page(limit, cursor))
            if items is None:
                raise
            return model_page(items, limit, cursor)
        else:
            items = [project_view(p) for p in store.projects.copy().values() if p.workspace_id == workspace_id]
        return model_page([item for item in items if status is None or item.status == status], limit, cursor)

    @app.post("/api/v1/workspaces/{workspace_id}/projects", status_code=201)
    async def create_project(request: Request, body: ProjectCreate, workspace_id: UUID,
                             who: Principal = Depends(principal)):
        try:
            ws = workspace(request, workspace_id, who)
        except Problem as error:
            if error.status != 404 or report_catalog is None:
                raise
            key = creation_key(request)
            view = await run_in_threadpool(
                service_call, lambda: report_catalog.create_project(workspace_id, who, body.name, key))
            if view is None:
                raise _not_found("Workspace")
            return JSONResponse(status_code=201, content=view.model_dump(mode="json"))
        payload = await request.body()
        def produce():
            record = store.add_project(ws.id, body.name)
            view = project_view(record).model_dump(mode="json")
            return JSONResponse(status_code=201, content=view)
        return idempotent(request, who, f"create_project:{ws.id}", payload, produce)

    @app.get(P, response_model=ProjectView)
    def get_project(request: Request, workspace_id: UUID, project_id: UUID,
                    who: Principal = Depends(principal)):
        record = content_project(request, workspace_id, project_id, who)
        return record if isinstance(record, ProjectView) else project_view(record)

    def content_project(request: Request, workspace_id: UUID, project_id: UUID,
                        who: Principal = Depends(principal)):
        try:
            return project(request, project_id, workspace(request, workspace_id, who))
        except Problem as error:
            if error.status != 404 or report_catalog is None:
                raise
        persisted = report_catalog.project(Scope(workspace_id=workspace_id, project_id=project_id), who)
        if persisted is None:
            raise _not_found("Project")
        return persisted

    def content_scope(record: ProjectView) -> Scope:
        return Scope(workspace_id=record.workspace_id, project_id=record.id)

    @app.patch(P, response_model=ProjectView)
    def patch_project(body: ProjectPatch, proj=Depends(content_project), who: Principal = Depends(principal)):
        if not body.name and not body.status:
            raise Problem(422, "EMPTY_PROJECT_PATCH", "Validation Failed", "Supply a name or archive the project.")
        if isinstance(proj, ProjectView):
            saved = report_catalog.patch_project(content_scope(proj), who, body)
            if saved is None:
                raise _not_found("Writable project")
            return saved
        with store.mutation_lock:
            require_role(proj.workspace_id, who, "owner", "developer")
            if body.status == "archived":
                require_role(proj.workspace_id, who, "owner")
                campaigns = service.list_campaigns(workspace_id=proj.workspace_id, project_id=proj.id)
                if any(record.status in ACTIVE_STATES for record in campaigns):
                    raise Problem(409, "PROJECT_HAS_ACTIVE_CAMPAIGNS", "Conflict",
                                  "End active campaigns before archiving the project.")
            if body.name is not None:
                require_active_project(proj)
                proj.name = body.name
            if body.status == "archived":
                proj.archived = True
            return project_view(proj)

    @app.post(P + "/corpora", response_model=CorpusView, status_code=201)
    async def create_corpus(request: Request, body: CorpusCreate, proj=Depends(content_project),
                            who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            key = creation_key(request)
            if not key:
                raise Problem(400, "IDEMPOTENCY_KEY_REQUIRED", "Bad Request", "An Idempotency-Key header is required.")
            scope = content_scope(proj)
            corpus = await run_in_threadpool(report_catalog.content.freeze, scope, who, store.write_blob,
                                             body, key, MAX_CORPUS_BYTES)
            if corpus is None:
                raise _not_found("Writable project")
            return corpus
        payload = await request.body()

        def produce():
            entries = [
                resolve_source_version(version_id, proj.workspace_id, proj.id)
                for version_id in body.source_version_ids
            ]
            if len({source.id for source, _ in entries}) != len(entries):
                raise Problem(422, "DUPLICATE_CORPUS_SOURCE", "Validation Failed",
                              "A corpus can contain one revision of each source.")
            if sum(version.blob.size_bytes for _, version in entries) > MAX_CORPUS_BYTES:
                raise Problem(413, "CORPUS_TOO_LARGE", "Content Too Large",
                              "A corpus cannot exceed 100 MiB.")
            record = CorpusRecord(
                id=uuid4(), workspace_id=proj.workspace_id, project_id=proj.id, name=body.name,
                source_versions=tuple((source.id, version.id) for source, version in entries))
            view = corpus_view(record).model_dump(mode="json")
            store.corpora[record.id] = record
            return JSONResponse(status_code=201, content=view)

        return idempotent(request, who, f"create_corpus:{proj.workspace_id}:{proj.id}", payload, produce,
                          required=True)

    @app.get(P + "/corpora", response_model=Page[CorpusView])
    def list_corpora(proj=Depends(content_project), limit: int = Query(default=50, ge=1, le=100),
                     cursor: str | None = Query(default=None), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.corpora(content_scope(proj), who, **catalog_page(limit, cursor))
            return model_page(rows, limit, cursor)
        items = [
            corpus_view(item) for item in store.corpora.copy().values()
            if (item.workspace_id, item.project_id) == (proj.workspace_id, proj.id)
        ]
        return model_page(items, limit, cursor)

    @app.get(P + "/corpora/{corpus_version_id}", response_model=CorpusView)
    def get_corpus(corpus_version_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.corpora(content_scope(proj), who, corpus_version_id)
            if not rows:
                raise _not_found("Corpus")
            return rows[0]
        return corpus_view(resolve_corpus(corpus_version_id, proj.workspace_id, proj.id))

    def dataset_view(row) -> DatasetVersionView:
        return DatasetVersionView(id=row.id, dataset_id=row.dataset_id, name=row.name,
                                  corpus_version_id=row.corpus_version_id, splits=[
            SplitSummary(split=split, question_count=count, sha256=digest)
            for split, count, digest in row.splits
        ])

    def resolve_protocol(workspace_id: UUID, project_id: UUID, protocol_id: UUID) -> ProtocolView:
        entry = store.protocols.get(protocol_id)
        if entry is None or entry[:2] != (workspace_id, project_id):
            raise _not_found("Protocol")
        return entry[2]

    @app.get(P + "/dataset-imports", response_model=list[DatasetImportView])
    def list_dataset_imports(proj=Depends(content_project), who: Principal = Depends(principal)):
        if not isinstance(proj, ProjectView):
            return []
        return report_catalog.content.dataset_imports(content_scope(proj), who)

    @app.get(P + "/dataset-imports/{import_id}", response_model=DatasetImportView)
    def get_dataset_import(import_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.dataset_imports(content_scope(proj), who, import_id)
            if rows:
                return rows[0]
        raise _not_found("Benchmark import")

    @app.post(P + "/datasets", response_model=DatasetVersionView | DatasetImportView, status_code=202)
    async def import_dataset(
        request: Request, file: UploadFile = File(...), name: str = Form(..., min_length=1, max_length=120),
        corpus_version_id: UUID = Form(...), data_classification: Literal["public", "synthetic"] = Form(...),
        dataset_id: UUID | None = Form(default=None), proj=Depends(content_project), who: Principal = Depends(principal),
    ):
        name = name.strip()
        if not name or not (file.filename or "").lower().endswith(".jsonl"):
            raise Problem(422, "INVALID_BENCHMARK_FILE", "Validation Failed",
                          "Supply a benchmark name and a UTF-8 JSONL file.")
        content = await file.read(2 * 1024 * 1024 + 1)
        if len(content) > 2 * 1024 * 1024:
            raise Problem(413, "BENCHMARK_TOO_LARGE", "Content Too Large", "Benchmark JSONL is limited to 2 MiB.")
        if isinstance(proj, ProjectView):
            key = creation_key(request)
            if not key:
                raise Problem(400, "IDEMPOTENCY_KEY_REQUIRED", "Bad Request", "An Idempotency-Key header is required.")
            if not content.strip():
                raise Problem(422, "INVALID_BENCHMARK_FILE", "Validation Failed", "The benchmark file is empty.")
            result = await run_in_threadpool(
                report_catalog.content.queue_dataset_import, content_scope(proj), who, key, name=name,
                corpus_id=corpus_version_id, dataset_id=dataset_id, content=content, classification=data_classification)
            if result is None:
                raise _not_found("Writable project")
            location = f"/api/v1/workspaces/{proj.workspace_id}/projects/{proj.id}/dataset-imports/{result.id}"
            return JSONResponse(status_code=202, content=result.model_dump(mode="json"), headers={"Location": location})
        scope = (proj.workspace_id, proj.id)
        payload = json.dumps([name, str(corpus_version_id), str(dataset_id), data_classification,
                              sha256_hex(content)]).encode()

        def produce():
            corpus = resolve_corpus(corpus_version_id, *scope)
            if dataset_id is not None:
                existing = next((row for row in service.datasets.versions(scope) if row.dataset_id == dataset_id), None)
                if existing is None:
                    raise _not_found("Dataset")
                if existing.name != name:
                    raise Problem(422, "DATASET_NAME_MISMATCH", "Validation Failed", "Use the existing dataset name.")
            try:
                version = service.datasets.import_jsonl(
                    scope, name, corpus.id, {str(source) for source, _ in corpus.source_versions},
                    content, dataset_id=dataset_id)
            except ValueError as error:
                raise Problem(422, "INVALID_BENCHMARK", "Validation Failed", str(error)) from error
            return JSONResponse(status_code=202, content=dataset_view(version).model_dump(mode="json"))

        return await run_in_threadpool(idempotent, request, who, f"import_dataset:{scope}", payload, produce,
                                       required=True)

    @app.get(P + "/datasets", response_model=Page[DatasetView])
    def list_datasets(proj=Depends(content_project), limit: int = Query(default=50, ge=1, le=100),
                      cursor: str | None = Query(default=None), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.datasets(content_scope(proj), who, **catalog_page(limit, cursor))
            return model_page([DatasetView(id=row.dataset_id, name=row.name, latest=row) for row in rows], limit, cursor)
        latest = {row.dataset_id: row for row in service.datasets.versions((proj.workspace_id, proj.id))}
        return model_page([DatasetView(id=row.dataset_id, name=row.name, latest=dataset_view(row))
                           for row in latest.values()], limit, cursor)

    @app.get(P + "/datasets/{dataset_id}/versions", response_model=Page[DatasetVersionView])
    def list_dataset_versions(dataset_id: UUID, proj=Depends(content_project),
                              limit: int = Query(default=50, ge=1, le=100), cursor: str | None = Query(default=None),
                              who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.datasets(content_scope(proj), who, dataset_id, **catalog_page(limit, cursor))
            if not rows and cursor is None:
                raise _not_found("Dataset")
            return model_page(rows, limit, cursor)
        items = [dataset_view(row) for row in service.datasets.versions((proj.workspace_id, proj.id))
                 if row.dataset_id == dataset_id]
        if not items:
            raise _not_found("Dataset")
        return model_page(items, limit, cursor)

    @app.get(P + "/datasets/{dataset_id}/versions/{version_id}", response_model=DatasetVersionView)
    def get_dataset_version(dataset_id: UUID, version_id: UUID, proj=Depends(content_project),
                            who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.datasets(content_scope(proj), who, dataset_id, version_id=version_id, limit=1)
            if rows:
                return rows[0]
            raise _not_found("Dataset version")
        try:
            row = service.datasets.get((proj.workspace_id, proj.id), version_id)
        except KeyError:
            raise _not_found("Dataset version") from None
        if row.dataset_id != dataset_id:
            raise _not_found("Dataset version")
        return dataset_view(row)

    @app.post(P + "/protocols", response_model=ProtocolView, status_code=201)
    async def create_protocol(request: Request, body: ProtocolCreate, proj=Depends(content_project),
                              who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            key = creation_key(request)
            if not key:
                raise Problem(400, "IDEMPOTENCY_KEY_REQUIRED", "Bad Request", "An Idempotency-Key header is required.")
            result = await run_in_threadpool(report_catalog.content.create_protocol, content_scope(proj), who, body, key)
            if result is None:
                raise _not_found("Writable project")
            return result
        if body.retrieval_operator != "bm25":
            raise Problem(422, "DURABLE_PROTOCOL_REQUIRED", "Validation Failed",
                          "A semantic operator requires a durable protocol.")
        if body.constraints.model_dump(exclude_none=True):
            raise Problem(422, "DURABLE_PROTOCOL_REQUIRED", "Validation Failed",
                          "Evaluation constraints require a durable protocol.")
        scope = (proj.workspace_id, proj.id)

        def produce():
            try:
                version = service.datasets.get(scope, body.dataset_version_id)
            except KeyError:
                raise _not_found("Dataset version") from None
            protocol = ProtocolView(id=uuid4(), corpus_version_id=version.corpus_version_id,
                                    splits=dataset_view(version).splits, **body.model_dump())
            store.protocols[protocol.id] = (*scope, protocol)
            return JSONResponse(status_code=201, content=protocol.model_dump(mode="json"))

        return idempotent(request, who, f"create_protocol:{scope}", await request.body(), produce, required=True)

    @app.get(P + "/protocols", response_model=Page[ProtocolView])
    def list_protocols(proj=Depends(content_project), limit: int = Query(default=50, ge=1, le=100),
                       cursor: str | None = Query(default=None), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.protocols(content_scope(proj), who, **catalog_page(limit, cursor))
            return model_page(rows, limit, cursor)
        return model_page([protocol for workspace_id, project_id, protocol in store.protocols.copy().values()
                           if (workspace_id, project_id) == (proj.workspace_id, proj.id)], limit, cursor)

    @app.get(P + "/protocols/{protocol_id}", response_model=ProtocolView)
    def get_protocol(protocol_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.protocols(content_scope(proj), who, protocol_id)
            if not rows:
                raise _not_found("Protocol")
            return rows[0]
        return resolve_protocol(proj.workspace_id, proj.id, protocol_id)

    # --- campaigns (thin adapter over CampaignService) --------------------------

    @app.post(P + "/campaigns", status_code=201)
    async def create_campaign(request: Request, body: CampaignCreate, workspace_id: UUID, project_id: UUID,
                              who: Principal = Depends(principal)):
        if runtime_mode is ApiMode.DURABLE and body.durable is None:
            raise Problem(422, "REGISTERED_PROTOCOL_REQUIRED", "Validation Failed",
                          "Durable campaigns require a saved evaluation protocol.")
        if body.durable is not None:
            if report_catalog is None:
                raise Problem(503, "DURABLE_CATALOG_UNAVAILABLE", "Service Unavailable",
                              "The durable campaign catalog is unavailable.")
            key = request.headers.get("Idempotency-Key", "")
            if not key.strip() or len(key) > 128:
                raise Problem(400, "INVALID_IDEMPOTENCY_KEY", "Bad Request",
                              "Supply an Idempotency-Key of 1 to 128 characters.")
            scope = Scope(workspace_id=workspace_id, project_id=project_id)
            view = await run_in_threadpool(
                service_call, lambda: report_catalog.create_campaign(scope, who, body, key))
            if view is None:
                raise _not_found("Project")
            return JSONResponse(status_code=201, content=view.model_dump(mode="json"))
        proj = project(request, project_id, workspace(request, workspace_id, who))
        payload = await request.body()
        def produce():
            record = service.create(CampaignSpec(
                workspace_id=proj.workspace_id, project_id=proj.id,
                objective=body.objective, hypothesis=body.hypothesis,
                candidate_limit=body.candidate_limit,
                budget_limit_micros=body.budget_limit_micros,
                minimum_gain=body.minimum_gain))
            return JSONResponse(status_code=201, content=campaign_view(record))
        return idempotent(request, who, f"create_campaign:{proj.workspace_id}:{proj.id}", payload, produce)

    @app.get(P + "/campaigns")
    def list_campaigns(request: Request, workspace_id: UUID, project_id: UUID,
                       who: Principal = Depends(principal), limit: int = Query(default=50, ge=1, le=100),
                       cursor: str | None = Query(default=None), status: str | None = Query(default=None, max_length=32)):
        view = get_project(request, workspace_id, project_id, who)
        if view.durable:
            records = report_catalog.campaigns(Scope(workspace_id=workspace_id, project_id=project_id), who,
                                               status=status, **catalog_page(limit, cursor))
            if records is None:
                raise _not_found("Project")
            return model_page(records, limit, cursor)
        items = [campaign_view(c) for c in service.list_campaigns(
            workspace_id=workspace_id, project_id=project_id) if status is None or c.status == status]
        return keyset_page(items, limit, cursor)

    @app.get(P + "/durable-protocols")
    def durable_protocols(request: Request, workspace_id: UUID, project_id: UUID,
                          who: Principal = Depends(principal)):
        if not get_project(request, workspace_id, project_id, who).durable:
            raise _not_found("Project")
        records = report_catalog.protocols(Scope(workspace_id=workspace_id, project_id=project_id), who)
        if records is None:
            raise _not_found("Project")
        return {"items": records}

    @app.get(P + "/campaigns/{campaign_id}")
    def get_campaign(request: Request, workspace_id: UUID, project_id: UUID, campaign_id: UUID,
                     who: Principal = Depends(principal)):
        try:
            record, published = campaign_read(request, workspace_id, project_id, campaign_id, who)
        except Problem as error:
            if error.status != 404 or report_catalog is None:
                raise
            records = report_catalog.campaigns(
                Scope(workspace_id=workspace_id, project_id=project_id), who, campaign_id)
            if not records:
                raise
            return JSONResponse(content=records[0].model_dump(mode="json"),
                                headers={"ETag": f'"{records[0].row_version}"'})
        if published is not None:
            report = published.report
            manifest = report.reproducibility
            view = CampaignView(
                id=report.campaign_id, workspace_id=workspace_id, project_id=project_id,
                objective=published.objective, hypothesis="", status="completed", outcome=report.outcome,
                created_at=published.created_at, updated_at=published.updated_at,
                baseline_config=manifest.baseline_config, frozen=True, durable=True,
                candidate_limit=max(0, published.candidate_limit - 1),
                budget_limit_micros=str(published.budget_limit_micros), minimum_gain=report.minimum_gain,
                row_version=str(report.revision), event_sequence=published.event_sequence,
                protocol_id=manifest.protocol_id, verification_status=report.verification_status)
            return JSONResponse(content=view.model_dump(mode="json"), headers={"ETag": f'"{report.revision}"'})
        response = JSONResponse(content=campaign_view(record))
        response.headers["ETag"] = f'"{record.revision}"'
        return response

    @app.patch(P + "/campaigns/{campaign_id}")
    def patch_campaign(campaign_id: UUID, request: Request, body: CampaignPatch,
                       proj=Depends(content_project), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            if not report_catalog.campaigns(content_scope(proj), who, campaign_id):
                raise _not_found("Campaign")
            raise Problem(409, "DURABLE_DRAFT_INPUTS_PINNED", "Conflict",
                          "Create a new durable draft to change the registered inputs.")
        record = campaign(campaign_id, proj)
        with store.mutation_lock:
            require_role(proj.workspace_id, who, "owner", "developer")
            require_active_project(proj)
            check_if_match(request, record)
            updated = service_call(lambda: service.update_draft(
                record.id, workspace_id=record.workspace_id, project_id=record.project_id,
                **body.model_dump(exclude_unset=True)))
        response = JSONResponse(content=campaign_view(updated))
        response.headers["ETag"] = f'"{updated.revision}"'
        return response

    def development_context(body: BaselinePreviewRequest, record, who: Principal):
        require_role(record.workspace_id, who, "owner", "developer")
        if record.status != "draft" or record.frozen:
            raise Problem(409, "CAMPAIGN_STATE_CONFLICT", "Conflict", "Preview requires a draft campaign.")
        if body.baseline_config.retrieval_mode != "bm25":
            raise Problem(422, "UNSUPPORTED_BASELINE", "Validation Failed", "Preview requires a BM25 baseline.")
        scope = (record.workspace_id, record.project_id)
        protocol = resolve_protocol(*scope, body.protocol_id)
        corpus = resolve_corpus(protocol.corpus_version_id, *scope)
        development = service.datasets.development_inputs(scope, protocol.dataset_version_id)
        queries = dict(islice(development.queries.items(), 25))
        documents = {}
        references = {}
        for source_id, version_id in corpus.source_versions:
            source, version = resolve_source_version(version_id, *scope)
            doc_id = str(source_id)
            documents[doc_id] = store.objects.read(version.blob).decode("utf-8")
            references[doc_id] = EvidenceDocument(
                document_id=doc_id, source_version_id=version_id, name=source.name)
        return development, queries, documents, references

    @app.get(C + "/development-reviews")
    @app.post(C + "/development-reviews", status_code=202)
    def review_durable_development(request: Request, campaign_id: UUID, proj=Depends(content_project),
                                   who: Principal = Depends(principal)):
        if not isinstance(proj, ProjectView):
            raise _not_found("Durable campaign")
        reviews = report_catalog.development_reviews(
            content_scope(proj), who, campaign_id, queue=request.method == "POST")
        if reviews is None:
            raise _not_found("Campaign")
        return {"items": reviews}

    @app.get(C + "/research-rounds")
    def read_draft_research(campaign_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal)):
        if not isinstance(proj, ProjectView):
            raise _not_found("Durable campaign")
        view = report_catalog.draft_research(content_scope(proj), who, campaign_id)
        if view is None:
            raise _not_found("Campaign")
        return view

    @app.get(P + "/worker-capabilities", response_model=WorkerCapabilitiesView)
    def worker_capabilities(proj=Depends(content_project), who: Principal = Depends(principal)):
        if not isinstance(proj, ProjectView):
            raise _not_found("Durable project")
        capabilities = report_catalog.worker_capabilities(content_scope(proj), who)
        if capabilities is None:
            raise _not_found("Project")
        return {"items": capabilities}

    @app.post(C + "/research-rounds", status_code=202)
    def queue_draft_research(body: DraftResearchRequest, campaign_id: UUID, proj=Depends(content_project),
                             who: Principal = Depends(principal)):
        if not isinstance(proj, ProjectView):
            raise _not_found("Durable campaign")
        scope = content_scope(proj)
        existing = report_catalog.draft_research(scope, who, campaign_id)
        if existing is None:
            raise _not_found("Campaign")
        if existing["status"] != "unrequested":
            if existing["max_rounds"] != body.rounds:
                raise Problem(409, "RESEARCH_ALREADY_REQUESTED", "Conflict",
                              "This draft already has a research run with a different round limit.")
            replay = report_catalog.draft_research(scope, who, campaign_id, rounds=body.rounds)
            if replay is None:
                raise _not_found("Writable campaign")
            return replay
        if model_runtime is None:
            raise Problem(503, "MODEL_RUNTIME_UNAVAILABLE", "Service Unavailable",
                          "Configure the research model and launch the project research worker.")
        capabilities = report_catalog.worker_capabilities(scope, who) or ()
        if not any(item["capability"] == "research" and item["state"] in ("ready", "busy")
                   for item in capabilities):
            raise Problem(503, "RESEARCH_WORKER_UNAVAILABLE", "Service Unavailable",
                          "The scoped research worker has not reported readiness.")
        view = report_catalog.draft_research(scope, who, campaign_id, rounds=body.rounds)
        if view is None:
            raise _not_found("Writable campaign")
        return view

    @app.patch(C + "/research-rounds")
    def change_draft_research(body: DraftResearchControl, campaign_id: UUID, proj=Depends(content_project),
                              who: Principal = Depends(principal),
                              key: str | None = Header(default=None, alias="Idempotency-Key"),
                              match: str | None = Header(default=None, alias="If-Match")):
        if not isinstance(proj, ProjectView):
            raise _not_found("Durable campaign")
        if key is None or not 1 <= len(key.strip()) <= 128:
            raise Problem(400, "IDEMPOTENCY_KEY_REQUIRED", "Bad Request", "Supply a valid Idempotency-Key header.")
        try:
            revision = None if match is None else int(match.strip().removeprefix("W/").strip('"'))
        except ValueError:
            revision = -1
        view = report_catalog.draft_research(content_scope(proj), who, campaign_id, action=body.action,
                                             key=key.strip(), expected_revision=revision)
        if view is None:
            raise _not_found("Writable campaign")
        return view

    @app.post(C + "/baseline-preview", response_model=BaselinePreview)
    def preview_baseline(body: BaselinePreviewRequest, record=Depends(campaign),
                         who: Principal = Depends(principal)):
        development, queries, documents, references = development_context(body, record, who)
        rankings = service.rank_candidates(documents, queries, body.baseline_config)
        examples = []
        questions_with_misses = 0
        for query_id, query in queries.items():
            retrieved = rankings[query_id]
            missed = development.labels[query_id] - set(retrieved)
            if missed:
                questions_with_misses += 1
                if len(examples) < 5:
                    examples.append(BaselineMiss(
                        query_id=query_id, query=query,
                        retrieved=[references[doc_id] for doc_id in retrieved],
                        missed=[references[doc_id] for doc_id in sorted(missed)]))
        return BaselinePreview(
            questions_checked=len(queries), development_questions=len(development.queries),
            questions_with_misses=questions_with_misses, examples=examples)

    @app.post(C + "/development-comparison", response_model=DevelopmentComparison)
    def compare_development(body: DevelopmentComparisonRequest, record=Depends(campaign),
                            who: Principal = Depends(principal)):
        development, queries, documents, references = development_context(body, record, who)
        if body.candidate.retrieval_mode != "bm25":
            raise Problem(422, "UNSUPPORTED_CANDIDATE", "Validation Failed", "Comparison requires a BM25 candidate.")
        rank = service.rank_candidates
        baseline = rank(documents, queries, body.baseline_config)
        candidate = rank(documents, queries, body.candidate)
        improved = regressed = 0
        examples = []
        for query_id, query in queries.items():
            relevant = development.labels[query_id]
            before = relevant.intersection(baseline[query_id])
            after = relevant.intersection(candidate[query_id])
            improved += len(after) > len(before)
            regressed += len(after) < len(before)
            if before != after:
                examples.append(DevelopmentChange(
                    query_id=query_id, query=query,
                    gained=[references[doc_id] for doc_id in sorted(after - before)],
                    lost=[references[doc_id] for doc_id in sorted(before - after)]))
        return DevelopmentComparison(questions_checked=len(queries), improved=improved,
                                     regressed=regressed, examples=examples)

    @app.post(C + "/candidate-proposal", response_model=CandidateProposal)
    def propose_candidate(request: Request, body: BaselinePreviewRequest,
                          record=Depends(campaign), proj=Depends(project),
                          who: Principal = Depends(principal)):
        with store.mutation_lock:
            require_role(record.workspace_id, who, "owner", "developer")
            check_if_match(request, record)
            revision, objective = record.revision, record.objective
        if model_runtime is None:
            raise Problem(503, "MODEL_RUNTIME_UNAVAILABLE", "Service Unavailable",
                          "Configure a research model for the API to generate proposals.")

        from ..agents.contracts import AgentSpec, ResearchScope, RetrievalEvidence, RetrievalMiss, TaskSpec
        from ..campaigns.budget import BudgetDenied, UnexpectedCharge, settle_from_usage
        from ..intelligence.gateway import GatewayRequest
        from ..intelligence.gateway_errors import GatewayError, ProviderDispatchError, ProviderRateLimit

        preview = preview_baseline(body, record, who)
        if not preview.examples:
            raise Problem(422, "NO_DEVELOPMENT_MISSES", "Validation Failed",
                          "The checked queries contain no misses to diagnose.")
        profile = "research" if "research" in model_runtime.model_profiles else "reasoning"
        model_id = model_runtime.model_profiles[profile]
        scope = ResearchScope(workspace_id=record.workspace_id, project_id=record.project_id,
                              campaign_id=record.id)
        task_key = fingerprint([str(record.id), revision, body.model_dump(mode="json")])
        task_id = uuid5(NAMESPACE_URL, task_key)
        operation_key = f"candidate-proposal:{task_id}"
        evidence = RetrievalEvidence(baseline_config=body.baseline_config, misses=[
            RetrievalMiss(query_id=item.query_id, query=item.query,
                          retrieved_document_ids=[doc.document_id for doc in item.retrieved],
                          missed_document_ids=[doc.document_id for doc in item.missed[:10]])
            for item in preview.examples
        ])
        task = TaskSpec(id=task_id, agent_id=task_id, scope=scope, model_id=model_id,
                        spec=AgentSpec(role="Retrieval investigator", objective=objective,
                                       model_profile=profile, max_output_tokens=1000),
                        retrieval_evidence=evidence)
        reservation = None
        card = admitted_at = None

        def reserve(estimate, pricing, now):
            nonlocal reservation, card, admitted_at
            with store.mutation_lock:
                require_role(record.workspace_id, who, "owner", "developer")
                require_active_project(proj)
                check_if_match(request, record)
                if record.status != "draft" or record.frozen:
                    raise Problem(409, "CAMPAIGN_STATE_CONFLICT", "Conflict", "Proposal requires a draft campaign.")
                reservation = record.budget.reserve(record.id, operation_key, estimate)
                card, admitted_at = pricing, now

        failure = None
        try:
            with model_runtime.ledger.capture() as usage:
                result = model_runtime.gateway.invoke(
                    model_runtime.specialist_route_by_logical_model[model_id],
                    GatewayRequest(kind="specialist", task=task),
                    scope=Scope(workspace_id=record.workspace_id, project_id=record.project_id),
                    operation_key=operation_key, reserve_spend=reserve)
        except BudgetDenied:
            raise Problem(409, "BUDGET_DENIED", "Conflict", "The proposal exceeds the remaining campaign budget.") from None
        except GatewayError as error:
            failure = error
        finally:
            if reservation is not None:
                with store.mutation_lock:
                    if usage:
                        try:
                            settle_from_usage(record.budget, reservation.id, card, usage, at=admitted_at)
                        except UnexpectedCharge:
                            pass  # Gateway suspended the route and the ledger recorded the charge.
                    elif isinstance(failure, ProviderRateLimit):
                        record.budget.release(reservation.id)
                    else:
                        record.budget.mark_uncertain(reservation.id)
        if failure is not None:
            status = 502 if isinstance(failure, ProviderDispatchError) else 409
            raise Problem(status, "PROPOSAL_MODEL_FAILED", "Candidate Proposal Failed",
                          "The model gateway could not complete this proposal. Check the model route and budget.") from None
        require_role(record.workspace_id, who, "owner", "developer")
        check_if_match(request, record)
        finding = result.result
        config = finding.proposed_config
        if not isinstance(config, CandidateConfig) or config.retrieval_mode != "bm25" or config == body.baseline_config:
            config = None
        return CandidateProposal(summary=finding.summary, config=config,
                                 evidence_query_ids=[item.query_id for item in preview.examples])

    @app.post(P + "/campaigns/{campaign_id}/freeze", status_code=202)
    async def freeze_campaign(campaign_id: UUID, request: Request, body: FreezeRequest,
                              proj=Depends(content_project), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            records = await run_in_threadpool(report_catalog.campaigns, content_scope(proj), who, campaign_id)
            if not records:
                raise _not_found("Campaign")
            raise Problem(409, "DURABLE_PROTOCOL_ALREADY_PINNED", "Conflict",
                          "The durable draft already has a frozen protocol. Use Start to admit its candidates.")
        record = campaign(campaign_id, proj)
        def prepare():
            documents = dict(body.documents)
            source_versions = dict(body.source_versions)
            protocol = None
            corpus_id = body.corpus_version_id
            if body.protocol_id is not None:
                if (corpus_id is not None or documents or source_versions or body.validation_queries
                        or body.holdout_queries or body.validation_labels or body.holdout_labels):
                    raise Problem(422, "AMBIGUOUS_PROTOCOL", "Validation Failed",
                                  "A saved protocol supplies its own corpus and benchmark splits.")
                protocol = resolve_protocol(record.workspace_id, record.project_id, body.protocol_id)
                corpus_id = protocol.corpus_version_id
            if corpus_id is not None:
                if documents or source_versions:
                    raise Problem(422, "AMBIGUOUS_CORPUS", "Validation Failed",
                                  "Choose a corpus version or supply individual documents.")
                corpus = resolve_corpus(corpus_id, record.workspace_id, record.project_id)
                source_versions = {str(source): version for source, version in corpus.source_versions}
            if documents.keys() & source_versions.keys():
                raise Problem(422, "DUPLICATE_DOCUMENT_ID", "Validation Failed",
                              "Each document ID must identify one inline document or source version.")
            for doc_id, version_id in source_versions.items():
                _, version = resolve_source_version(version_id, record.workspace_id, record.project_id)
                documents[doc_id] = store.objects.read(version.blob).decode("utf-8")
            return documents, source_versions, protocol

        def produce(prepared):
            if any(item.status == "reserved" and item.operation_key.startswith("candidate-proposal:")
                   for item in record.budget.reservations.values()):
                raise Problem(409, "PROPOSAL_IN_PROGRESS", "Conflict", "Wait for the candidate proposal to finish.")
            documents, source_versions, protocol = prepared
            frozen = service_call(lambda: service.freeze(
                record.id, workspace_id=record.workspace_id, project_id=record.project_id,
                documents=documents, source_versions=source_versions,
                baseline_config=body.baseline_config, validation_queries=body.validation_queries,
                holdout_queries=body.holdout_queries,
                validation_labels=body.validation_labels,
                holdout_labels=body.holdout_labels, candidates=body.candidates,
                protocol_id=protocol.id if protocol else None,
                dataset_version_id=protocol.dataset_version_id if protocol else None,
                protocol_minimum_gain=protocol.minimum_gain if protocol else None))
            return JSONResponse(status_code=202, content=campaign_view(frozen))
        return await run_command(request, who, record, "freeze", produce, prepare=prepare)

    @app.post(P + "/campaigns/{campaign_id}/start", status_code=202)
    async def start_campaign(request: Request, tasks: BackgroundTasks, campaign_id: UUID, proj=Depends(content_project),
                             who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            return await control_persisted_campaign(request, who, proj, campaign_id, "start")
        record = campaign(campaign_id, proj)
        def produce():
            def execute():
                started = service.start(record.id, workspace_id=record.workspace_id,
                                        project_id=record.project_id)
                if run_in_background:
                    tasks.add_task(drive_queued, started)
                else:
                    drive_queued(started)
                return started
            return JSONResponse(status_code=202, content=campaign_view(service_call(execute)))
        return await run_command(request, who, record, "start", produce)

    async def control_persisted_campaign(request, who, proj, campaign_id, action):
        key = creation_key(request)
        if not key:
            raise Problem(400, "IDEMPOTENCY_KEY_REQUIRED", "Bad Request",
                          "Campaign commands require an Idempotency-Key header.")
        match = request.headers.get("If-Match")
        try:
            revision = None if match is None else int(match.removeprefix("W/").strip().strip('"'))
        except ValueError:
            revision = -1
        snapshot = await run_in_threadpool(
            report_catalog.control_campaign, content_scope(proj), who, campaign_id,
            action, key, sha256_hex(await request.body()), revision,
        )
        if snapshot is None:
            raise _not_found("Writable campaign")
        return JSONResponse(status_code=202, content=snapshot, headers={"ETag": f'"{snapshot["row_version"]}"'})

    @app.post(P + "/campaigns/{campaign_id}/pause", status_code=202)
    async def pause_campaign(request: Request, campaign_id: UUID, proj=Depends(content_project),
                             who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            return await control_persisted_campaign(request, who, proj, campaign_id, "pause")
        record = campaign(campaign_id, proj)
        def produce():
            paused = service_call(lambda: service.pause(
                record.id, workspace_id=record.workspace_id, project_id=record.project_id))
            return JSONResponse(status_code=202, content=campaign_view(paused))
        return await run_command(request, who, record, "pause", produce)

    @app.post(P + "/campaigns/{campaign_id}/resume", status_code=202)
    async def resume_campaign(request: Request, tasks: BackgroundTasks, campaign_id: UUID, proj=Depends(content_project),
                              who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            return await control_persisted_campaign(request, who, proj, campaign_id, "resume")
        record = campaign(campaign_id, proj)
        def produce():
            resumed = service_call(lambda: service.resume(
                record.id, workspace_id=record.workspace_id, project_id=record.project_id))
            if run_in_background:
                tasks.add_task(drive_queued, resumed)
            return JSONResponse(status_code=202, content=campaign_view(resumed))
        return await run_command(request, who, record, "resume", produce)

    @app.post(P + "/campaigns/{campaign_id}/cancel", status_code=202)
    async def cancel_campaign(request: Request, campaign_id: UUID, proj=Depends(content_project),
                              who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            return await control_persisted_campaign(request, who, proj, campaign_id, "cancel")
        record = campaign(campaign_id, proj)
        def produce():
            cancelled = service_call(lambda: service.cancel(
                record.id, workspace_id=record.workspace_id, project_id=record.project_id))
            return JSONResponse(status_code=202, content=campaign_view(cancelled))
        return await run_command(request, who, record, "cancel", produce)

    @app.get(C + "/hypotheses", response_model=Page[HypothesisView])
    def list_hypotheses(campaign_id: UUID, proj=Depends(content_project), limit: int = Query(default=50, ge=1, le=100),
                        cursor: str | None = Query(default=None), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.campaigns(content_scope(proj), who, campaign_id)
            if not rows:
                raise _not_found("Campaign")
            return model_page([HypothesisView(id=campaign_id, text=rows[0].hypothesis, frozen=rows[0].frozen)],
                              limit, cursor)
        record = campaign(campaign_id, proj)
        return model_page([HypothesisView(id=record.hypothesis_id, text=record.hypothesis, frozen=record.frozen)],
                          limit, cursor)

    @app.get(C + "/experiments", response_model=Page[ExperimentView])
    def list_experiments(campaign_id: UUID, proj=Depends(content_project), limit: int = Query(default=50, ge=1, le=100),
                         cursor: str | None = Query(default=None),
                         status: Literal["planned", "succeeded", "failed"] | None = None,
                         kind: Literal["baseline", "candidate"] | None = None, who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.inspection.experiments(content_scope(proj), who, campaign_id,
                                                         **catalog_page(limit, cursor), status=status, kind=kind)
            if rows is None:
                raise _not_found("Campaign")
            return model_page(rows, limit, cursor)
        rows = experiment_views(campaign(campaign_id, proj))
        return model_page([item for item in rows
                           if (status is None or item.status == status) and (kind is None or item.kind == kind)],
                          limit, cursor)

    @app.get(E, response_model=ExperimentView)
    def get_experiment(campaign_id: UUID, experiment_id: UUID, proj=Depends(content_project),
                       who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.inspection.experiments(content_scope(proj), who, campaign_id, experiment_id)
            if not rows:
                raise _not_found("Experiment")
            return rows[0]
        return experiment(experiment_id, campaign(campaign_id, proj))

    @app.get(E + "/attempts", response_model=Page[AttemptView])
    def list_attempts(campaign_id: UUID, experiment_id: UUID, proj=Depends(content_project),
                      limit: int = Query(default=50, ge=1, le=100), cursor: str | None = Query(default=None),
                      who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.inspection.experiment_history(content_scope(proj), who, campaign_id,
                                                                 experiment_id, attempts=True,
                                                                 **catalog_page(limit, cursor))
            if rows is None:
                raise _not_found("Experiment")
            return model_page(rows, limit, cursor)
        record = campaign(campaign_id, proj)
        item = experiment(experiment_id, record)
        return model_page([attempt_view(attempt) for attempt in public_attempts(record, item.id)], limit, cursor)

    @app.get(E + "/evaluations", response_model=Page[EvaluationView])
    def list_evaluations(campaign_id: UUID, experiment_id: UUID, proj=Depends(content_project),
                         limit: int = Query(default=50, ge=1, le=100), cursor: str | None = Query(default=None),
                         who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.inspection.experiment_history(content_scope(proj), who, campaign_id, experiment_id,
                                                                 **catalog_page(limit, cursor))
            if rows is None:
                raise _not_found("Experiment")
            return model_page(rows, limit, cursor)
        record = campaign(campaign_id, proj)
        item = experiment(experiment_id, record)
        return model_page([evaluation_view(row) for row in public_evaluations(record, item.id)], limit, cursor)

    def research_activity(proj, who, campaign_id, kind, limit, cursor, **filters):
        if isinstance(proj, ProjectView):
            rows = report_catalog.inspection.activity(content_scope(proj), who, campaign_id, kind,
                                                      **catalog_page(limit, cursor), **filters)
            if rows is None:
                raise _not_found("Campaign")
        else:
            campaign(campaign_id, proj)
            rows = []
        return keyset_page(rows, limit, cursor)

    @app.get(C + "/agents")
    def list_campaign_agents(campaign_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal),
                             limit: int = Query(default=50, ge=1, le=100), cursor: str | None = Query(default=None),
                             status: Literal["created", "active", "retired", "failed"] | None = None):
        return research_activity(proj, who, campaign_id, "agents", limit, cursor, status=status)

    @app.get(C + "/tasks")
    def list_campaign_tasks(campaign_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal),
                             limit: int = Query(default=50, ge=1, le=100), cursor: str | None = Query(default=None),
                             status: Literal["pending", "queued", "running", "succeeded", "failed", "cancelled"] | None = None,
                             agent_id: UUID | None = None):
        return research_activity(proj, who, campaign_id, "tasks", limit, cursor, status=status, agent_id=agent_id)

    @app.get(C + "/findings")
    def list_campaign_findings(campaign_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal),
                               limit: int = Query(default=50, ge=1, le=100), cursor: str | None = Query(default=None)):
        return research_activity(proj, who, campaign_id, "findings", limit, cursor)

    @app.get(C + "/budget", response_model=BudgetView)
    def get_budget(campaign_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            view = report_catalog.administration.budget(content_scope(proj), who, campaign_id)
            if view is None:
                raise _not_found("Campaign")
            return view
        record = campaign(campaign_id, proj)
        ledger = record.budget
        limit, spent, reserved = ledger.limit_micros, ledger.spent_micros, ledger.reserved_micros
        uncertain = sum((row.estimate_micros if row.actual_micros is None else row.actual_micros)
                        for row in ledger.reservations.copy().values()
                        if row.status == "uncertain")
        return BudgetView(limit_micros=str(limit), spent_micros=str(spent),
                          reserved_micros=str(reserved), remaining_micros=str(max(0, limit - spent - reserved)),
                          uncertain_micros=str(uncertain))

    async def durable_budget_command(request, who, proj, campaign_id, body, *, approval_id=None):
        key = creation_key(request)
        if not key:
            raise Problem(400, "IDEMPOTENCY_KEY_REQUIRED", "Bad Request", "An Idempotency-Key header is required.")
        row = await run_in_threadpool(report_catalog.administration.budget_command, content_scope(proj), who,
                                      campaign_id, body, key, approval_id=approval_id)
        if row is None:
            raise _not_found("Campaign approval" if approval_id else "Writable campaign")
        return row

    @app.post(C + "/approvals", response_model=ApprovalView, status_code=201)
    async def request_budget_approval(request: Request, body: BudgetChangeRequest,
                                      campaign_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            return await durable_budget_command(request, who, proj, campaign_id, body)
        record = campaign(campaign_id, proj)
        def produce():
            approval = service_call(lambda: service.request_budget_increase(
                record.id, workspace_id=record.workspace_id, project_id=record.project_id,
                proposed_limit=body.proposed_budget_limit_micros, reason=body.reason, requested_by=who.subject))
            return JSONResponse(status_code=201, content=approval_view(
                approval, datetime.now(timezone.utc)).model_dump(mode="json"))
        return idempotent(request, who, f"request_budget:{record.id}", await request.body(), produce,
                          required=True)

    @app.get(C + "/approvals", response_model=Page[ApprovalView])
    def list_budget_approvals(campaign_id: UUID, proj=Depends(content_project), limit: int = Query(default=50, ge=1, le=100),
                              cursor: str | None = Query(default=None), status: ApprovalStatus | None = None,
                              who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            items = report_catalog.administration.approvals(content_scope(proj), who, campaign_id)
            if items is None:
                raise _not_found("Campaign")
        else:
            now = datetime.now(timezone.utc)
            record = campaign(campaign_id, proj)
            items = [approval_view(row, now) for row in record.budget_approvals.copy().values()]
        return model_page([item for item in items if status is None or item.status == status], limit, cursor)

    @app.post(C + "/approvals/{approval_id}/decision", response_model=ApprovalView)
    async def decide_budget_approval(approval_id: UUID, request: Request, body: ApprovalDecision,
                                     tasks: BackgroundTasks, campaign_id: UUID, proj=Depends(content_project),
                                     who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            return await durable_budget_command(request, who, proj, campaign_id, body, approval_id=approval_id)
        record = campaign(campaign_id, proj)
        require_role(proj.workspace_id, who, "owner")
        def produce():
            try:
                approval = service_call(lambda: service.decide_budget_increase(
                    record.id, approval_id, workspace_id=proj.workspace_id, project_id=record.project_id,
                    action_sha256=body.action_sha256, decision=body.decision,
                    decided_by=who.subject, reason=body.reason))
            except KeyError:
                raise _not_found("Approval") from None
            if record.status == "queued":
                if run_in_background:
                    tasks.add_task(drive_queued, record)
                else:
                    drive_queued(record)
            return JSONResponse(content=approval_view(approval, datetime.now(timezone.utc)).model_dump(mode="json"))
        return idempotent(request, who, f"decide_budget:{record.id}:{approval_id}",
                          await request.body(), produce, required=True, roles=("owner",))

    @app.get(P + "/campaigns/{campaign_id}/report", response_model=CampaignReport)
    def get_report(result=Depends(campaign_read)):
        record, published = result
        if published is not None:
            return published.report
        if record.report is None:
            if record.status not in ("cancelled", "failed"):
                raise Problem(409, "REPORT_PENDING", "Conflict", "The campaign report has not been published.")
            raise Problem(404, "REPORT_NOT_FOUND", "Not Found",
                          "This campaign has no published report.")
        return record.report

    @app.get(P + "/campaigns/{campaign_id}/report/download")
    def download_report(result=Depends(campaign_read)):
        record, published = result
        report = get_report(result)
        ref = published.object_ref if published is not None else store.reports.get(record.id)
        if ref is None:
            if not isinstance(store.objects, MemoryObjectStorage):
                raise ObjectStorageError("The campaign report is missing its object reference.")
            content = report_bytes(report)
            digest = sha256_hex(content)
        else:
            content, digest = store.objects.read(ref), ref.sha256
        return attachment(content, f"campaign-{report.campaign_id}.json", "application/json", digest)

    @app.get(P + "/campaigns/{campaign_id}/events")
    def campaign_events(request: Request, campaign_id: UUID, proj=Depends(content_project),
                        who: Principal = Depends(principal)):
        raw = request.headers.get("Last-Event-ID")
        if raw is None:
            raw = request.query_params.get("after", "0")
        try:
            after = int(raw)
        except ValueError:
            raise Problem(400, "INVALID_EVENT_CURSOR", "Bad Request",
                          "Last-Event-ID must be an integer sequence.") from None
        if after < 0:
            raise Problem(400, "INVALID_EVENT_CURSOR", "Bad Request",
                          "Last-Event-ID must not be negative.")
        if isinstance(proj, ProjectView):
            try:
                replay = report_catalog.campaign_events(content_scope(proj), who, campaign_id, after)
            except Exception:
                raise Problem(503, "CAMPAIGN_EVENTS_UNAVAILABLE", "Service Unavailable",
                              "The campaign event history could not be read.") from None
            if replay is None:
                raise _not_found("Campaign")
            view, events = replay
            snapshot = view.model_dump(mode="json")
            last = view.event_sequence
        else:
            record = campaign(campaign_id, proj)
            events = service.events_for(record.id, workspace_id=record.workspace_id, project_id=record.project_id)
            snapshot = campaign_view(record)
            last = events[-1].sequence if events else 0

        def stream():
            if after > last:
                # Stale cursor (AUDIT m7): one snapshot_reset carrying
                # the current snapshot, then the stream closes.
                data = json.dumps(snapshot, sort_keys=True)
                yield f"event: snapshot_reset\ndata: {data}\n\n"
                return
            for event in events:
                if event.sequence > after:
                    envelope = event.to_dict()
                    if event.event_type == "attempt.completed" and event.payload.get("stage") == "confirmation":
                        envelope["payload"] = {}
                    data = json.dumps(envelope, sort_keys=True)
                    yield f"id: {event.sequence}\nevent: {event.event_type}\ndata: {data}\n\n"
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    # --- sources ------------------------------------------------------------------

    def source_view(source, version) -> dict:
        return SourceVersionView(
            id=version.id, source_id=source.id, workspace_id=source.workspace_id,
            project_id=source.project_id, name=source.name, kind=source.kind,
            revision=version.revision, content_sha256=version.blob.sha256,
            size_bytes=version.blob.size_bytes).model_dump(mode="json")

    async def read_upload(file: UploadFile) -> bytes:
        content = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            raise Problem(413, "UPLOAD_TOO_LARGE", "Payload Too Large",
                          "Source upload exceeds the per-document size limit.")
        media = (file.content_type or "").split(";")[0].strip()
        filename = file.filename or ""
        if media not in TEXT_MEDIA_TYPES and not filename.lower().endswith((".txt", ".md", ".markdown")):
            raise Problem(415, "UNSUPPORTED_MEDIA_TYPE", "Unsupported Media Type",
                          "Only UTF-8 text or Markdown sources are supported.")
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise Problem(422, "INVALID_SOURCE_CONTENT", "Validation Failed",
                          "Source content is not valid UTF-8.") from error
        if not text.strip():
            raise Problem(422, "INVALID_SOURCE_CONTENT", "Validation Failed", "Source content is empty.")
        return content

    def scoped_source(source_id, proj):
        source = store.sources.get(source_id)
        if source is None or (source.workspace_id, source.project_id) != (proj.workspace_id, proj.id):
            raise _not_found("Source")
        return source

    @app.get(P + "/sources")
    def list_sources(proj=Depends(content_project), limit: int = Query(default=50, ge=1, le=100),
                     cursor: str | None = Query(default=None), who: Principal = Depends(principal),
                     kind: str | None = Query(default=None, max_length=32),
                     status: Literal["active", "archived"] | None = None):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.sources(content_scope(proj), who, **catalog_page(limit, cursor),
                                                  kind=kind, status=status)
            return keyset_page([row.model_dump(mode="json") for row in rows], limit, cursor, key="source_id")
        with store.mutation_lock:
            items = [source_view(src, src.revisions[-1]) for src in store.sources.values()
                     if (src.workspace_id, src.project_id) == (proj.workspace_id, proj.id)
                     and (kind is None or src.kind == kind) and status != "archived"]
        return keyset_page(items, limit, cursor, key="source_id")

    def durable_knowledge():
        if knowledge_index is None:
            raise Problem(503, "KNOWLEDGE_NOT_CONFIGURED", "Service Unavailable",
                          "Configure OpenSearch for durable knowledge indexing and search.")
        return knowledge_index

    @app.get(P + "/knowledge/corpora", response_model=list[KnowledgeCorpusView] | Page[KnowledgeCorpusView])
    def list_knowledge_corpora(workspace_id: UUID, project_id: UUID, who: Principal = Depends(principal),
                              paged: bool = False, limit: int = Query(50, ge=1, le=100), cursor: str | None = None):
        scope = Scope(workspace_id=workspace_id, project_id=project_id)
        if report_catalog is None or report_catalog.project(scope, who) is None:
            raise _not_found("Project")
        if paged or cursor is not None:
            corpora = report_catalog.knowledge_corpora(scope, who, **catalog_page(limit, cursor)) or []
            return model_page([KnowledgeCorpusView(**row) for row in corpora], limit, cursor)
        return report_catalog.knowledge_corpora(scope, who) or []

    @app.get(P + "/knowledge/index/{corpus_version_id}", response_model=KnowledgeBuildView,
             response_model_exclude_none=True)
    def read_knowledge_index(workspace_id: UUID, project_id: UUID, corpus_version_id: UUID,
                             who: Principal = Depends(principal)):
        scope = Scope(workspace_id=workspace_id, project_id=project_id)
        status = report_catalog.knowledge_status(scope, who, corpus_version_id, knowledge_index) if report_catalog else None
        if status is None:
            raise _not_found("Frozen corpus")
        modes = getattr(knowledge_index, "retrieval_modes", None)
        if isinstance(modes, tuple):
            status = {**status, "retrieval_modes": list(modes)}
        return status

    @app.put(P + "/knowledge/index/{corpus_version_id}", status_code=202, response_model=KnowledgeBuildView,
             response_model_exclude_none=True, responses={200: {"model": KnowledgeBuildView}})
    def build_knowledge_index(workspace_id: UUID, project_id: UUID, corpus_version_id: UUID,
                              who: Principal = Depends(principal)):
        scope = Scope(workspace_id=workspace_id, project_id=project_id)
        if report_catalog is None or report_catalog.project(scope, who) is None:
            raise _not_found("Project")
        index = durable_knowledge()
        status = report_catalog.queue_knowledge_build(scope, who, corpus_version_id, index)
        if status is None:
            raise _not_found("Writable frozen corpus")
        modes = getattr(index, "retrieval_modes", None)
        if isinstance(modes, tuple):
            status = {**status, "retrieval_modes": list(modes)}
        if status["status"] == "ready":
            return JSONResponse(content=KnowledgeBuildView(**status).model_dump(mode="json", exclude_none=True))
        return status

    @app.get(P + "/knowledge/search")
    def search_project_knowledge(workspace_id: UUID, project_id: UUID, request: Request,
                                 q: str = Query(min_length=1, max_length=1000),
                                 limit: int = Query(default=10, ge=1, le=100),
                                 corpus_version_id: UUID | None = None, who: Principal = Depends(principal),
                                 mode: Literal["bm25", "vector", "hybrid"] | None = None, index_id: UUID | None = None):
        if corpus_version_id is not None:
            scope = Scope(workspace_id=workspace_id, project_id=project_id)
            if report_catalog is None or report_catalog.project(scope, who) is None:
                raise _not_found("Project")
            index = durable_knowledge()
            build = report_catalog.knowledge_build(scope, who, corpus_version_id, index.settings)
            if build is None:
                raise _not_found("Ready knowledge index")
            if index_id is not None and index_id != build[0]:
                raise Problem(409, "KNOWLEDGE_INDEX_CHANGED", "Conflict", "The ready index changed. Search again.")
            if not q.strip():
                raise Problem(422, "EMPTY_KNOWLEDGE_QUERY", "Validation Failed", "Enter a search query.")
            def embed(text):
                if embedding_meter is None:
                    raise Problem(503, "EMBEDDING_ACCOUNTING_UNAVAILABLE", "Service Unavailable",
                                  "Configure embedding limits before running a semantic search.")
                return embedding_meter.embed(scope, [text])[0]
            modes = getattr(index, "retrieval_modes", ("bm25", "vector", "hybrid"))
            if not isinstance(modes, tuple):
                modes = ("bm25", "vector", "hybrid")
            effective_mode = mode or ("vector" if "vector" in modes else "bm25")
            if effective_mode not in modes:
                raise Problem(422, "KNOWLEDGE_MODE_UNAVAILABLE", "Validation Failed",
                              "The ready knowledge generation does not support that retrieval mode.")
            try:
                return {"items": index.search(scope, build[0], q.strip(), limit,
                                              embed=None if getattr(index, "local_embedding", False) is True else embed,
                                              mode=effective_mode)}
            except NoVectorSignal:
                raise Problem(422, "KNOWLEDGE_QUERY_NO_VECTOR_SIGNAL", "Validation Failed",
                              "The local semantic profile could not represent this query. Choose Keyword to search it.") from None
        if mode not in (None, "bm25"):
            raise Problem(422, "KNOWLEDGE_MODE_UNAVAILABLE", "Validation Failed",
                          "Choose a persisted corpus for vector or hybrid retrieval.")
        proj = project(request, project_id, workspace(request, workspace_id, who))
        scope = Scope(workspace_id=proj.workspace_id, project_id=proj.id)
        with store.mutation_lock:
            hits = search_knowledge(store.knowledge, scope, q,
                                    KnowledgeRetrievalSettings(retrieval_mode="bm25", top_k=limit, rrf_k=None))
            items = []
            for hit in hits:
                source = store.sources[UUID(hit.document_id)]
                items.append({"chunk_id": hit.chunk_id, "source_id": source.id,
                              "source_version_id": source.revisions[-1].id, "source_name": source.name,
                              "excerpt": hit.text, "score": hit.score})
            return {"items": items}

    @app.get(P + "/knowledge/usage")
    def knowledge_embedding_usage(workspace_id: UUID, project_id: UUID, who: Principal = Depends(principal)):
        scope = Scope(workspace_id=workspace_id, project_id=project_id)
        if report_catalog is None or report_catalog.project(scope, who) is None:
            raise _not_found("Project")
        rows = report_catalog.knowledge_usage(scope, who)
        if rows is None:
            raise _not_found("Project")
        return {"items": rows}

    @app.get(P + "/knowledge/findings")
    def search_findings(workspace_id: UUID, project_id: UUID, who: Principal = Depends(principal),
                        q: str = Query(min_length=1, max_length=1000), limit: int = Query(default=10, ge=1, le=100)):
        scope = Scope(workspace_id=workspace_id, project_id=project_id)
        if report_catalog is None or report_catalog.project(scope, who) is None:
            raise _not_found("Project")
        if not q.strip():
            raise Problem(422, "EMPTY_KNOWLEDGE_QUERY", "Validation Failed", "Enter a search query.")
        return {"items": durable_knowledge().search_findings(scope, q.strip(), limit)}

    @app.post(P + "/sources", status_code=202)
    async def upload_source(request: Request, proj=Depends(content_project), who: Principal = Depends(principal),
                            file: UploadFile = File(...),
                            name: str | None = Form(default=None),
                            kind: str = Form(default="text")):
        if kind not in TEXT_KINDS:
            raise Problem(422, "INVALID_SOURCE_KIND", "Validation Failed",
                          "Source kind must be 'text' or 'markdown'.")
        content = await read_upload(file)
        source_name = (name or file.filename or "source").strip()
        if not source_name or len(source_name) > 120:
            raise Problem(422, "INVALID_SOURCE_NAME", "Validation Failed", "Source name must be 1–120 characters.")
        if isinstance(proj, ProjectView):
            version = await run_in_threadpool(report_catalog.content.upload, content_scope(proj), who,
                                               store.write_blob, content, creation_key(request),
                                               name=source_name, kind=kind)
            if version is None:
                raise _not_found("Writable project")
            return version
        payload = json.dumps([source_name, kind, sha256_hex(content)]).encode()
        def produce(blob):
            source, version = store.add_source_version(proj.workspace_id, proj.id, source_name, kind, content, blob)
            return JSONResponse(status_code=202, content=source_view(source, version))
        return await run_in_threadpool(
            idempotent, request, who, f"upload_source:{proj.workspace_id}:{proj.id}", payload, produce,
            prepare=lambda: store.write_blob("ar-sources", proj.workspace_id, proj.id, content))

    @app.post(P + "/sources/{source_id}/versions", status_code=202)
    async def upload_source_version(request: Request, source_id: UUID, proj=Depends(content_project),
                                    who: Principal = Depends(principal),
                                    file: UploadFile = File(...)):
        if isinstance(proj, ProjectView):
            content = await read_upload(file)
            version = await run_in_threadpool(report_catalog.content.upload, content_scope(proj), who,
                                               store.write_blob, content, creation_key(request), source_id=source_id)
            if version is None:
                raise _not_found("Writable source")
            return version
        source = scoped_source(source_id, proj)
        content = await read_upload(file)
        def produce(blob):
            _, version = store.add_source_version(
                proj.workspace_id, proj.id, source.name, source.kind, content, blob, source=source)
            return JSONResponse(status_code=202, content=source_view(source, version))
        return await run_in_threadpool(
            idempotent, request, who, f"upload_version:{source.id}", sha256_hex(content).encode(), produce,
            prepare=lambda: store.write_blob("ar-sources", proj.workspace_id, proj.id, content))

    @app.get(P + "/sources/{source_id}")
    def get_source(source_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.sources(content_scope(proj), who, source_id, limit=1)
            if not rows:
                raise _not_found("Source")
            return rows[0]
        source = scoped_source(source_id, proj)
        return source_view(source, source.revisions[-1])

    @app.get(P + "/sources/{source_id}/versions")
    def list_source_versions(source_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal),
                             limit: int = Query(default=50, ge=1, le=100), cursor: str | None = Query(default=None)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.sources(content_scope(proj), who, source_id, **catalog_page(limit, cursor))
            if not rows and cursor is None:
                raise _not_found("Source")
            return model_page(rows, limit, cursor)
        source = scoped_source(source_id, proj)
        return keyset_page([source_view(source, version) for version in source.revisions], limit, cursor)

    @app.get(P + "/sources/{source_id}/versions/{version_id}")
    def get_source_version(source_id: UUID, version_id: UUID, proj=Depends(content_project),
                           who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.sources(content_scope(proj), who, source_id, version_id)
            if not rows:
                raise _not_found("Source version")
            return rows[0]
        source = scoped_source(source_id, proj)
        entry = store.source_versions.get(version_id)
        if entry is None or entry[0].id != source.id:
            raise _not_found("Source version")
        return source_view(source, entry[1])

    # --- artifacts ------------------------------------------------------------------

    def artifact_view(record) -> dict:
        return ArtifactView(id=record.id, workspace_id=record.workspace_id,
                            project_id=record.project_id, name=record.name,
                            media_type=record.media_type, content_sha256=record.blob.sha256,
                            size_bytes=record.blob.size_bytes).model_dump(mode="json")

    @app.get(P + "/artifacts")
    def list_artifacts(proj=Depends(content_project), limit: int = Query(default=50, ge=1, le=100),
                       cursor: str | None = Query(default=None), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.artifacts(content_scope(proj), who, **catalog_page(limit, cursor))
            return model_page([row for row, _ in rows], limit, cursor)
        return keyset_page([artifact_view(item) for item in store.artifacts.values()
                            if (item.workspace_id, item.project_id) == (proj.workspace_id, proj.id)], limit, cursor)

    def attachment(content: bytes, name: str, media_type: str, digest: str) -> Response:
        ascii_name = "".join(char if char.isascii() and (char.isalnum() or char in " ._-") else "_"
                             for char in name)
        return Response(content=content, media_type=media_type, headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}",
            "X-Content-SHA256": digest, "ETag": f'"{digest}"', "X-Content-Type-Options": "nosniff",
        })

    @app.post(P + "/artifacts", status_code=201)
    async def create_artifact(request: Request, body: ArtifactCreate, proj=Depends(content_project),
                              who: Principal = Depends(principal)):
        try:
            content = base64.b64decode(body.content_base64, validate=True)
        except (binascii.Error, ValueError) as error:
            raise Problem(422, "INVALID_ARTIFACT_CONTENT", "Validation Failed",
                          "content_base64 is not valid base64.") from error
        if len(content) > MAX_UPLOAD_BYTES:
            raise Problem(413, "UPLOAD_TOO_LARGE", "Payload Too Large",
                          "Artifact exceeds the size limit.")
        if isinstance(proj, ProjectView):
            key = creation_key(request)
            if not key:
                raise Problem(400, "IDEMPOTENCY_KEY_REQUIRED", "Bad Request", "An Idempotency-Key header is required.")
            view = await run_in_threadpool(report_catalog.content.register_artifact, content_scope(proj), who,
                                           store.objects, body, content, key)
            if view is None:
                raise _not_found("Writable project")
            return view
        payload = json.dumps([body.name, body.media_type, sha256_hex(content)]).encode()
        def produce(blob):
            record = store.add_artifact(proj.workspace_id, proj.id, body.name, body.media_type, blob)
            return JSONResponse(status_code=201, content=artifact_view(record))
        return await run_in_threadpool(idempotent, request, who, f"create_artifact:{proj.workspace_id}:{proj.id}",
                                       payload, produce,
                                       prepare=lambda: store.write_blob("ar-artifacts", proj.workspace_id, proj.id, content))

    @app.get(P + "/artifacts/{artifact_id}/download")
    def download_artifact(artifact_id: UUID, proj=Depends(content_project), who: Principal = Depends(principal)):
        if isinstance(proj, ProjectView):
            rows = report_catalog.content.artifacts(content_scope(proj), who, artifact=artifact_id, limit=1)
            if not rows:
                raise _not_found("Artifact")
            view, ref = rows[0]
            return attachment(store.objects.read(ref), view.name, view.media_type, ref.sha256)
        record = store.artifacts.get(artifact_id)
        if record is None or (record.workspace_id, record.project_id) != (proj.workspace_id, proj.id):
            raise _not_found("Artifact")
        return attachment(store.objects.read(record.blob), record.name, record.media_type, record.blob.sha256)

    return app
