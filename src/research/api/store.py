"""In-memory repositories for the API's own resources.

Campaigns are NOT stored here: the API is a thin adapter over
CampaignService (contract C-3), which owns campaign state, the C-4
event log and reports. This store keeps only what the API itself owns
— workspaces, projects, sources, artifacts, workspace memberships and
the HTTP idempotency records.

Named integration gate: the production store is PostgreSQL (migrations
0001-0005, scoped composite FKs, forced RLS). This store keeps the
same composite scope shape in dicts so routes and authorization can be
exercised end to end without a database.
"""

import json
from dataclasses import dataclass, field
from threading import Lock
from uuid import UUID, uuid4

from ..campaigns.reporting import CampaignReport
from ..kernel import Scope
from ..knowledge.ingestion import KnowledgeIndex
from .contracts import ProtocolView, WorkspaceRole
from .object_storage import MemoryObjectStorage, ObjectRef, ObjectStorage, sha256_hex


@dataclass
class WorkspaceRecord:
    id: UUID
    name: str


@dataclass
class ProjectRecord:
    id: UUID
    workspace_id: UUID
    name: str
    archived: bool = False


@dataclass(frozen=True)
class MembershipRecord:
    id: UUID
    role: WorkspaceRole
    revision: UUID


@dataclass
class SourceRecord:
    id: UUID
    workspace_id: UUID
    project_id: UUID
    name: str
    kind: str
    revisions: list["SourceVersionRecord"] = field(default_factory=list)


@dataclass
class SourceVersionRecord:
    id: UUID
    revision: int
    blob: ObjectRef


@dataclass(frozen=True)
class CorpusRecord:
    id: UUID
    workspace_id: UUID
    project_id: UUID
    name: str
    source_versions: tuple[tuple[UUID, UUID], ...]


@dataclass
class ArtifactRecord:
    id: UUID
    workspace_id: UUID
    project_id: UUID
    name: str
    media_type: str
    blob: ObjectRef


class Store:
    """The API layer's own state. One instance per app; no globals."""

    def __init__(
        self, objects: ObjectStorage | None = None, *, fresh_knowledge_workspace: UUID | None = None, fresh_knowledge_workspaces=(),
    ) -> None:
        self._fresh_knowledge_workspaces = frozenset(fresh_knowledge_workspaces) | (
            {fresh_knowledge_workspace} if fresh_knowledge_workspace is not None else set()
        )
        self.objects = objects if objects is not None else MemoryObjectStorage()
        self.workspaces: dict[UUID, WorkspaceRecord] = {}
        self.projects: dict[UUID, ProjectRecord] = {}
        self.sources: dict[UUID, SourceRecord] = {}
        self.source_versions: dict[UUID, tuple[SourceRecord, SourceVersionRecord]] = {}
        self.corpora: dict[UUID, CorpusRecord] = {}
        self.protocols: dict[UUID, tuple[UUID, UUID, ProtocolView]] = {}
        self.knowledge = KnowledgeIndex()
        self.artifacts: dict[UUID, ArtifactRecord] = {}
        self.reports: dict[UUID, ObjectRef] = {}
        # The verified subject is the stable local user identifier.
        self.users: set[str] = set()
        self.memberships: dict[UUID, dict[str, MembershipRecord]] = {}
        # (subject, route, key) -> (request digest, status, JSON body)
        self.idempotency: dict[tuple[str, str, str], tuple[str, int, dict]] = {}
        self.mutation_lock = Lock()

    def add_workspace(self, name: str, owner_subject: str) -> WorkspaceRecord:
        record = WorkspaceRecord(id=uuid4(), name=name)
        self.workspaces[record.id] = record
        self.memberships[record.id] = {owner_subject: MembershipRecord(uuid4(), "owner", uuid4())}
        return record

    def add_project(self, workspace_id: UUID, name: str) -> ProjectRecord:
        record = ProjectRecord(id=uuid4(), workspace_id=workspace_id, name=name)
        self.projects[record.id] = record
        return record

    def add_source_version(
        self, workspace_id: UUID, project_id: UUID, name: str, kind: str, content: bytes,
        blob: ObjectRef, source: SourceRecord | None = None,
    ) -> tuple[SourceRecord, SourceVersionRecord]:
        if source is None:
            source = SourceRecord(id=uuid4(), workspace_id=workspace_id,
                                  project_id=project_id, name=name, kind=kind)
        text = content.decode("utf-8")
        self.knowledge.ingest(Scope(workspace_id=workspace_id, project_id=project_id),
                              str(source.id), text)
        version = SourceVersionRecord(
            id=uuid4(), revision=len(source.revisions) + 1,
            blob=blob,
        )
        source.revisions.append(version)
        self.sources[source.id] = source
        self.source_versions[version.id] = (source, version)
        return source, version

    def add_artifact(self, workspace_id: UUID, project_id: UUID, name: str,
                     media_type: str, blob: ObjectRef) -> ArtifactRecord:
        record = ArtifactRecord(id=uuid4(), workspace_id=workspace_id, project_id=project_id,
                                name=name, media_type=media_type,
                                blob=blob)
        self.artifacts[record.id] = record
        return record

    def write_blob(self, bucket: str, workspace_id: UUID, project_id: UUID, content: bytes) -> ObjectRef:
        digest = sha256_hex(content)
        key = f"{workspace_id}/{project_id}/{digest}"
        if bucket == "ar-sources" and workspace_id in self._fresh_knowledge_workspaces:
            key = "project-knowledge-v1/" + key
        version = self.objects.put(bucket, key, content)
        return ObjectRef(bucket, key, version, digest, len(content))

    def publish_report(self, workspace_id: UUID, project_id: UUID, report: CampaignReport) -> None:
        content = report_bytes(report)
        self.reports[report.campaign_id] = self.write_blob("ar-reports", workspace_id, project_id, content)


def report_bytes(report: CampaignReport) -> bytes:
    return json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False).encode("utf-8")
