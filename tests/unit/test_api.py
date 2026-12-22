"""API acceptance (Slice 0, contract C-3): the API as a thin adapter
over CampaignService — real campaign creates, commands with required
Idempotency-Key and replay-before-ETag, keyset pagination, PATCH
draft editing, SSE over the service's C-4 log, scope denial, and the
OpenAPI snapshot drift gate.
"""

import base64
import hashlib
import io
import json
import os
import time
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from research.api import Hs256Verifier, Store, create_app, sign_hs256_token
from research.api.contracts import (
    CampaignView, CorpusDocumentView, CorpusView, DatasetImportView, DatasetVersionView, ProjectView, ProtocolView,
    SourceVersionView, WorkspaceView,
)
from research.api.durable_content import PostgresContentCatalog
from research.api.durable_reports import PostgresReportCatalog, PublishedCampaign
from research.api.object_storage import MemoryObjectStorage, MinioObjectStorage, ObjectRef, ObjectStorageError, sha256_hex
from research.campaigns import CampaignService
from research.campaigns.events import CampaignEvent
from research.campaigns.reporting import ReproducibilityManifest, make_report
from research.evaluation.smoke import load_synthetic_fixture
from research.experiments.candidate import OpenSearchCandidateRanker
from research.experiments.config import CandidateConfig
from research.experiments.opensearch import OpenSearchError, OpenSearchOperator
from research.knowledge.embeddings import LiteLLMEmbedder
from research.knowledge.opensearch import OpenSearchKnowledgeIndex
from research.knowledge.embeddings import EmbeddingError
from research.kernel.research_contracts import GlobalResearchSearchHit, ResearchSearchHit, ResearchSearchResults

SECRET = "test-secret"
ISSUER = "https://idp.local/realms/recursion"
AUDIENCE = "recursion-api"


def _headers(subject="alice", workspaces=()):
    token = sign_hs256_token(SECRET, {
        "iss": ISSUER, "aud": AUDIENCE, "sub": subject, "name": subject,
        "exp": int(time.time()) + 3600, "workspaces": [str(w) for w in workspaces]})
    return {"Authorization": f"Bearer {token}"}


def _fixture_payload():
    fixture = load_synthetic_fixture()
    return {
        "documents": fixture["documents"],
        "validation_queries": fixture["questions"],
        "holdout_queries": fixture["questions"],
        "validation_labels": fixture["relevance"],
        "holdout_labels": fixture["relevance"],
        "candidates": [{"bm25_b": 0.0}, {"bm25_b": 0.75}],
    }


class ApiTestCase(unittest.TestCase):
    run_in_background = False

    def setUp(self):
        self.service = CampaignService()
        verifier = Hs256Verifier(SECRET, ISSUER, AUDIENCE)
        self._connect(create_app(verifier, service=self.service, run_in_background=self.run_in_background))

    def _connect(self, app):
        self.client = TestClient(app)
        self.headers = _headers()
        ws = self.client.post("/api/v1/workspaces", headers=self.headers,
                              json={"name": "ws"})
        self.assertEqual(ws.status_code, 201, ws.text)
        self.ws_id = ws.json()["id"]
        pr = self.client.post(f"/api/v1/workspaces/{self.ws_id}/projects",
                              headers=self.headers, json={"name": "proj"})
        self.assertEqual(pr.status_code, 201, pr.text)
        self.pr_id = pr.json()["id"]
        self.base = f"/api/v1/workspaces/{self.ws_id}/projects/{self.pr_id}"

    def create_campaign(self, **overrides):
        body = {"objective": "Beat baseline recall",
                "hypothesis": "Length normalization helps",
                "candidate_limit": 2, "budget_limit_micros": 1000000,
                "minimum_gain": 0.0}
        body.update(overrides)
        response = self.client.post(f"{self.base}/campaigns", headers=self.headers,
                                    json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def command(self, campaign_id, command, *, key="key-1", if_match="1", **kwargs):
        headers = {**self.headers}
        if key is not None:
            headers["Idempotency-Key"] = key
        if if_match is not None:
            headers["If-Match"] = f'"{if_match}"'
        return self.client.post(f"{self.base}/campaigns/{campaign_id}/{command}",
                                headers=headers, **kwargs)


class TestDurableKnowledge(unittest.TestCase):
    def test_durable_benchmark_reads_and_protocol_creation_use_the_project_catalog(self):
        workspace, project, dataset, version, corpus, protocol = (uuid4() for _ in range(6))
        base = f"/api/v1/workspaces/{workspace}/projects/{project}"
        catalog = Mock(spec=PostgresReportCatalog)
        catalog.content = Mock(spec=PostgresContentCatalog)
        catalog.project.side_effect = lambda scope, who: (
            ProjectView(id=project, workspace_id=workspace, name="Durable", durable=True)
            if (scope.workspace_id, scope.project_id, who.subject) == (workspace, project, "alice") else None
        )
        catalog.knowledge_corpora.return_value = [{"id": corpus, "name": "Frozen corpus"}]
        catalog.content.datasets.return_value = [DatasetVersionView(
            id=version, dataset_id=dataset, name="Benchmark", corpus_version_id=corpus,
            splits=[], verification_status="frozen")]
        saved = ProtocolView(id=protocol, name="Protocol", dataset_version_id=version,
                             corpus_version_id=corpus, minimum_gain=0.05, splits=[], verification_status="frozen")
        catalog.content.create_protocol.return_value = saved
        catalog.content.protocols.return_value = [saved]
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog))
        self.assertEqual(client.get(base + "/datasets", headers=_headers()).json()["items"][0]["id"], str(dataset))
        self.assertEqual(client.get(base + f"/datasets/{dataset}/versions/{version}",
                                    headers=_headers()).json()["id"], str(version))
        next_version = DatasetVersionView(id=uuid4(), dataset_id=dataset, name="Benchmark",
                                          corpus_version_id=corpus, splits=[], verification_status="frozen")
        catalog.content.datasets.return_value = [catalog.content.datasets.return_value[0], next_version]
        versions_url = base + f"/datasets/{dataset}/versions"
        first = client.get(versions_url, headers=_headers(), params={"limit": 1}).json()
        self.assertEqual(catalog.content.datasets.call_args.kwargs, {"limit": 2})
        second = client.get(versions_url, headers=_headers(), params={"limit": 1, "cursor": first["next_cursor"]})
        self.assertEqual(catalog.content.datasets.call_args.kwargs, {"limit": 3, "after": version})
        self.assertEqual(second.json()["items"][0]["id"], str(next_version.id))
        self.assertIsNone(second.json()["next_cursor"])
        invalid = base64.urlsafe_b64encode(str(uuid4()).encode()).decode()
        self.assertEqual(client.get(versions_url, headers=_headers(), params={"cursor": invalid}).status_code, 400)
        body = {"name": "Protocol", "dataset_version_id": str(version), "minimum_gain": 0.05}
        self.assertEqual(client.post(base + "/protocols", headers=_headers(), json=body).status_code, 400)
        created = client.post(base + "/protocols", headers={**_headers(), "Idempotency-Key": "p-1"}, json=body)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(client.get(base + f"/protocols/{protocol}", headers=_headers()).json(), created.json())
        self.assertEqual(client.get(base + "/protocols", headers=_headers("outsider", (workspace,))).status_code, 404)
        catalog.knowledge_status.return_value = {"status": "unconfigured"}
        self.assertEqual(client.get(base + f"/knowledge/index/{corpus}", headers=_headers()).json(),
                         {"status": "unconfigured"})

    def test_durable_benchmark_upload_returns_a_scoped_operation(self):
        workspace, project, dataset, corpus, operation = (uuid4() for _ in range(5))
        base = f"/api/v1/workspaces/{workspace}/projects/{project}"
        catalog = Mock(spec=PostgresReportCatalog)
        catalog.content = Mock(spec=PostgresContentCatalog)
        catalog.project.side_effect = lambda scope, who: (
            ProjectView(id=project, workspace_id=workspace, name="Durable", durable=True)
            if (scope.workspace_id, scope.project_id, who.subject) == (workspace, project, "alice") else None
        )
        queued = DatasetImportView(id=operation, dataset_id=dataset, name="Benchmark", status="queued")
        catalog.content.queue_dataset_import.return_value = queued
        catalog.content.dataset_imports.return_value = [queued]
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog))
        content = b'{"id":"development"}'
        data = {"name": "Benchmark", "corpus_version_id": str(corpus), "data_classification": "synthetic"}
        files = {"file": ("benchmark.jsonl", content)}
        self.assertEqual(client.post(base + "/datasets", headers=_headers(), data=data, files=files).status_code, 400)
        headers = {**_headers(), "Idempotency-Key": "b-1"}
        result = client.post(base + "/datasets", headers=headers, data=data, files=files)
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(result.json(), queued.model_dump(mode="json"))
        args, kwargs = catalog.content.queue_dataset_import.call_args
        self.assertEqual((args[0].project_id, args[1].subject, args[2]), (project, "alice", "b-1"))
        self.assertEqual((kwargs["corpus_id"], kwargs["content"]), (corpus, content))
        status_url = base + f"/dataset-imports/{operation}"
        self.assertEqual(result.headers["Location"], status_url)
        self.assertEqual(client.get(status_url, headers=headers).json(), result.json())
        self.assertEqual(client.get(status_url, headers=_headers("outsider", (workspace,))).status_code, 404)
        self.assertEqual(client.get(base + "/dataset-imports", headers=headers).json(), [result.json()])

    def test_numeric_dataset_upload_is_scoped_and_fails_closed(self):
        workspace, project, dataset, operation = (uuid4() for _ in range(4))
        path = f"/api/v1/workspaces/{workspace}/projects/{project}/datasets/development-inputs"
        catalog = Mock(spec=PostgresReportCatalog)
        catalog.content = Mock(spec=PostgresContentCatalog)
        catalog.project.side_effect = lambda scope, who: (
            ProjectView(id=project, workspace_id=workspace, name="Durable", durable=True)
            if (scope.workspace_id, scope.project_id, who.subject) == (workspace, project, "alice") else None
        )
        queued = DatasetImportView(id=operation, dataset_id=dataset, name="Forecast", status="queued")
        catalog.content.queue_development_inputs.return_value = queued
        catalog.content.numeric_import_ready.return_value = True
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog))
        content = json.dumps({
            "source": {"origin": "synthetic", "reference": "test rows", "license": "CC0-1.0",
                       "source_sha256": "a"*64},
            "feature_schema": {"items": "candidate identifiers"},
            "features": [{"items": ["item-a", "item-b"]}],
            "development_cases": [{"sample_id":"test", "candidate_ids":["item-a","item-b"],
                                   "target":{"item-b":1}}],
        }).encode()
        data = {"name": "Forecast"}
        headers = {**_headers(), "Idempotency-Key": "forecast-1"}
        files = {"file": ("forecast.json", content)}
        with patch.dict("os.environ", {"RECURSION_ENABLE_NUMERIC_IMPORT": "0"}):
            self.assertIs(client.get(path, headers=headers).json(), False)
            self.assertEqual(client.post(path, headers=headers, data=data, files=files).status_code, 409)
        with patch.dict("os.environ", {"RECURSION_ENABLE_NUMERIC_IMPORT": "1"}):
            self.assertIs(client.get(path, headers=headers).json(), True)
            self.assertEqual(client.post(path, headers=_headers("outsider"), data=data, files=files).status_code, 404)
            self.assertEqual(client.post(path, headers=headers, data=data,
                                         files={"file": ("bad.json", b"[]")}).status_code, 422)
            result = client.post(path, headers=headers, data=data, files=files)
            self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(result.json(), queued.model_dump(mode="json"))
        args, kwargs = catalog.content.queue_development_inputs.call_args
        self.assertEqual((args[0].workspace_id, args[0].project_id, args[1].subject, args[2]),
                         (workspace, project, "alice", "forecast-1"))
        self.assertEqual(kwargs["spec"]["source_sha256"], sha256_hex(content))
        self.assertEqual(kwargs["content"], content)
        catalog.content.queue_development_inputs.assert_called_once()

    def test_durable_project_upload_and_freeze_use_existing_browser_routes(self):
        workspace, project, source, version, corpus = (uuid4() for _ in range(5))
        base = f"/api/v1/workspaces/{workspace}/projects/{project}"
        store = Store()
        catalog = Mock(spec=PostgresReportCatalog)
        catalog.content = Mock(spec=PostgresContentCatalog)
        catalog.project.side_effect = lambda scope, who: (
            ProjectView(id=project, workspace_id=workspace, name="Durable", durable=True)
            if (scope.workspace_id, scope.project_id, who.subject) == (workspace, project, "alice") else None
        )
        saved_corpora = []
        catalog.knowledge_corpora.side_effect = lambda scope, who: [
            {"id": row.id, "name": row.name} for row in saved_corpora
        ]

        def upload(scope, who, storage, content, key, *, name, kind):
            self.assertEqual((who.subject, name, kind, key), ("alice", "Source", "markdown", "upload-1"))
            blob = storage("ar-sources", scope.workspace_id, scope.project_id, content)
            self.assertEqual(store.objects.read(blob), b"# Source")
            row = SourceVersionView(id=version, source_id=source, workspace_id=workspace, project_id=project,
                                    name=name, kind=kind, revision=1, content_sha256=blob.sha256, size_bytes=blob.size_bytes)
            catalog.content.sources.return_value = [row]
            return row

        def freeze(scope, who, storage, body, key, max_bytes):
            self.assertEqual((body.source_version_ids, key), ([version], "corpus-1"))
            self.assertEqual(max_bytes, 100 * 1024 * 1024)
            result = CorpusView(id=corpus, name=body.name, documents=[
                CorpusDocumentView(document_id=source, source_version_id=version, content_sha256=sha256_hex(b"# Source"))
            ])
            saved_corpora.append(result)
            catalog.content.corpora.return_value = [result]
            return result

        catalog.content.upload.side_effect = upload
        catalog.content.freeze.side_effect = freeze
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), store=store, report_catalog=catalog))
        uploaded = client.post(base + "/sources", headers={**_headers(), "Idempotency-Key": "upload-1"},
                               files={"file": ("source.md", b"# Source", "text/markdown")},
                               data={"name": "Source", "kind": "markdown"})
        self.assertEqual(uploaded.status_code, 202, uploaded.text)
        self.assertEqual(uploaded.json()["id"], str(version))
        self.assertEqual(client.get(base + "/sources", headers=_headers()).json()["items"][0]["id"], str(version))
        body = {"name": "Frozen", "source_version_ids": [str(version)]}
        self.assertEqual(client.post(base + "/corpora", headers=_headers(), json=body).status_code, 400)
        frozen = client.post(base + "/corpora", headers={**_headers(), "Idempotency-Key": "corpus-1"}, json=body)
        self.assertEqual(frozen.status_code, 201, frozen.text)
        self.assertEqual(client.get(base + f"/corpora/{corpus}", headers=_headers()).json(), frozen.json())
        self.assertEqual(client.get(base + "/knowledge/corpora", headers=_headers()).json(),
                         [{"id": str(corpus), "name": "Frozen"}])
        self.assertEqual(client.get(base + "/sources", headers=_headers("outsider", (workspace,))).status_code, 404)
        self.assertFalse(store.sources)
        self.assertFalse(store.corpora)

    def test_index_publish_replay_scoped_search_and_provider_failure(self):
        workspace, project, corpus, source, version = (uuid4() for _ in range(5))
        base = f"/api/v1/workspaces/{workspace}/projects/{project}/knowledge"
        catalog = Mock(spec=PostgresReportCatalog)

        def authorized(scope, who):
            return scope.workspace_id == workspace and scope.project_id == project and who.subject == "alice"

        catalog.project.side_effect = lambda scope, who: True if authorized(scope, who) else None
        catalog.knowledge_corpora.return_value = [{"id": corpus, "name": "Frozen"}]
        build_id, job_id = uuid4(), uuid4()
        catalog.knowledge_build.return_value = None
        catalog.queue_knowledge_build.return_value = {"id": job_id, "status": "queued"}
        catalog.knowledge_status.return_value = {"id": job_id, "status": "queued"}
        provider = Mock(return_value=SimpleNamespace(data=[{"index": 0, "embedding": [1.0] * 1536}]))
        operator = Mock(spec=OpenSearchOperator)
        records = []

        bulk_item_valid = True

        def request(method, path, payload=None):
            self.assertTrue(path.startswith(f"/ar-knowledge-{workspace.hex}-{project.hex}-"))
            if method == "PUT":
                self.assertEqual(payload["mappings"]["properties"]["vector"]["dimension"], 1536)
                return {"acknowledged": True}
            if method == "DELETE":
                return {"acknowledged": True}
            if path.endswith("/_bulk"):
                chunk = json.loads(payload.splitlines()[1])
                self.assertEqual(len(chunk.pop("vector")), 1536)
                records.append(chunk)
                ident = chunk["chunk_id"] if bulk_item_valid else "different-chunk"
                return {"errors": False, "items": [{"index": {"_id": ident, "status": 201}}]}
            if path.endswith("/_refresh"):
                return {"_shards": {"failed": 0}}
            self.assertEqual(len(payload["query"]["knn"]["vector"]["vector"]), 1536)
            return {"timed_out": False, "_shards": {"failed": 0},
                    "hits": {"hits": [{"_source": records[0], "_score": 0.95}]}}

        operator._request.side_effect = request
        from research.experiments.opensearch import OpenSearchError
        from research.kernel import Scope

        embedder = LiteLLMEmbedder("test/model", request=provider)
        index = OpenSearchKnowledgeIndex(operator, embedder)
        meter = Mock()
        meter.embed.side_effect = lambda scope, texts: embedder.embed_many(texts)
        app = create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog,
                         knowledge_index=index, embedding_meter=meter)
        client = TestClient(app)
        payload = {"q": "Frozen", "corpus_version_id": str(corpus)}
        self.assertEqual(client.get(f"{base}/corpora", headers=_headers()).json()[0]["id"], str(corpus))
        self.assertEqual(client.get(f"{base}/corpora", params={"paged": True, "limit": 1},
                                    headers=_headers()).json(),
                         {"items": [{"id": str(corpus), "name": catalog.knowledge_corpora.return_value[0]["name"]}],
                          "next_cursor": None})
        self.assertEqual(catalog.knowledge_corpora.call_args.kwargs, {"limit": 2})
        self.assertEqual(client.get(f"{base}/search", headers=_headers(), params=payload).status_code, 404)
        self.assertEqual(client.put(f"{base}/index/{corpus}", headers=_headers("outsider", (workspace,))).status_code, 404)

        queued = client.put(f"{base}/index/{corpus}", headers=_headers())
        self.assertEqual((queued.status_code, queued.json()),
                         (202, {"id": str(job_id), "status": "queued", "retrieval_modes": ["bm25", "vector", "hybrid"]}))
        self.assertEqual(client.get(f"{base}/index/{corpus}", headers=_headers()).json(), queued.json())
        provider.assert_not_called()
        scope = Scope(workspace_id=workspace, project_id=project)
        documents = [(source, version, "Source", "Frozen source text.")]

        provider.return_value = SimpleNamespace(data=[{"index": 0, "embedding": [1.0] * 768}])
        with self.assertRaises(EmbeddingError):
            index.build(scope, build_id, documents)
        self.assertEqual(operator._request.call_args.args[0], "DELETE")

        provider.return_value = SimpleNamespace(data=[{"index": 0, "embedding": [1.0] * 1536}])
        bulk_item_valid = False
        with self.assertRaises(OpenSearchError):
            index.build(scope, build_id, documents)
        self.assertEqual(operator._request.call_args.args[0], "DELETE")
        bulk_item_valid = True
        self.assertEqual(index.build(scope, build_id, documents), 1)
        ready = {"id": build_id, "status": "ready", "chunk_count": 1}
        catalog.queue_knowledge_build.return_value = ready
        catalog.knowledge_build.return_value = (build_id, 1)
        built = client.put(f"{base}/index/{corpus}", headers=_headers())
        self.assertEqual(built.status_code, 200, built.text)
        self.assertEqual(built.json()["chunk_count"], 1)
        self.assertEqual(client.put(f"{base}/index/{corpus}", headers=_headers()).json(), built.json())
        hits = client.get(f"{base}/search", headers=_headers(), params=payload).json()["items"]
        self.assertEqual(hits[0]["source_version_id"], str(version))
        self.assertEqual(hits[0]["excerpt"], "Frozen source text.")
        self.assertNotIn("vector", hits[0])
        self.assertEqual(client.get(f"{base}/search", headers=_headers("outsider", (workspace,)),
                                    params=payload).status_code, 404)


    def test_lexical_knowledge_build_and_search_require_no_embedder(self):
        from research.kernel import Scope
        from research.knowledge.opensearch import OpenSearchKnowledgeIndex

        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        build, source, version, corpus = (uuid4() for _ in range(4))
        operator = Mock()
        indexed = []

        def search_backend(method, path, body=None):
            if method == "PUT":
                self.assertNotIn("vector", body["mappings"]["properties"])
                return {"acknowledged": True}
            if path.endswith("/_bulk"):
                chunk = json.loads(body.splitlines()[1])
                self.assertNotIn("vector", chunk)
                indexed.append(chunk)
                return {"errors": False, "items": [{"index": {"_id": chunk["chunk_id"], "status": 201}}]}
            if path.endswith("/_refresh"):
                return {"_shards": {"failed": 0}}
            self.assertEqual(body["query"], {"match": {"excerpt": "orchid"}})
            return {"timed_out": False, "_shards": {"failed": 0},
                    "hits": {"hits": [{"_source": indexed[0], "_score": 1.0}]}}

        operator._request.side_effect = search_backend
        knowledge = OpenSearchKnowledgeIndex(operator)
        self.assertEqual(knowledge.build(scope, build, [(source, version, "Orchids", "Water the orchid.")]), 1)
        catalog = Mock(spec=PostgresReportCatalog)
        catalog.project.return_value = True
        catalog.knowledge_build.return_value = (build, 1)
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog,
                                       knowledge_index=knowledge))
        path = f"/api/v1/workspaces/{scope.workspace_id}/projects/{scope.project_id}/knowledge/search"
        params = {"q": "orchid", "corpus_version_id": str(corpus)}
        hits = client.get(path, headers=_headers(), params=params)
        self.assertEqual(hits.status_code, 200, hits.text)
        self.assertEqual(hits.json()["items"][0]["source_version_id"], str(version))
        denied = client.get(path, headers=_headers(), params={**params, "mode": "vector"})
        self.assertEqual(denied.status_code, 422, denied.text)
        self.assertEqual(denied.json()["code"], "KNOWLEDGE_MODE_UNAVAILABLE")


class TestPublishedCampaignRoutes(ApiTestCase):
    def test_workspace_removal_and_restore_are_scoped_and_require_authentication(self):
        catalog = Mock(spec=PostgresReportCatalog)
        workspace = WorkspaceView(id=uuid4(), name="Research", durable=True)
        catalog.workspace_lifecycle.side_effect = lambda ws, who, action: ws == workspace.id and who.subject == "alice"
        catalog.workspaces.return_value = [(workspace, "owner")]
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog))
        path = f"/api/v1/workspaces/{workspace.id}/lifecycle"
        self.assertEqual(client.patch(path, json={"action": "remove"}).status_code, 401)
        self.assertEqual(client.patch(path, headers=_headers("bob", [workspace.id]), json={"action": "remove"}).status_code, 404)
        self.assertEqual(client.patch(path, headers=self.headers, json={"action": "purge"}).status_code, 422)
        self.assertEqual(client.patch(path, headers=self.headers, json={"action": "remove"}).status_code, 204)
        removed = client.get("/api/v1/workspaces?removed=true", headers=self.headers)
        self.assertEqual(removed.json()["items"], [workspace.model_dump(mode="json")])
        self.assertTrue(catalog.workspaces.call_args.kwargs["removed"])
        self.assertEqual(client.patch(path, headers=self.headers, json={"action": "restore"}).status_code, 204)

    def test_workspace_discovery_and_creation_use_durable_membership(self):
        catalog = Mock(spec=PostgresReportCatalog)
        workspace_id, project_id = uuid4(), uuid4()
        workspace = WorkspaceView(id=workspace_id, name="Research")
        project = ProjectView(id=project_id, workspace_id=workspace_id, name="Search", durable=True)
        catalog.workspaces.side_effect = lambda who, **page: [(workspace, "owner")] if who.subject == "alice" else []
        catalog.projects.side_effect = lambda ws, who, **page: [project] if (
            ws == workspace_id and who.subject == "alice") else None
        catalog.create_workspace.return_value = workspace
        catalog.create_project.return_value = project
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog))
        headers = {**self.headers, "Idempotency-Key": "test-key"}
        workspaces = "/api/v1/workspaces"
        created = client.post(workspaces, headers=headers, json={"name": "Research"})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(catalog.create_workspace.call_args.args[2], "test-key")
        self.assertEqual(client.get(workspaces, headers=headers).json()["items"], [created.json()])
        self.assertEqual(client.get("/api/v1/users/me", headers=headers).json()["workspace_roles"],
                         {str(workspace_id): "owner"})
        projects = f"{workspaces}/{workspace_id}/projects"
        self.assertEqual(client.post(projects, headers=headers, json={"name": "Search"}).status_code, 201)
        self.assertEqual(client.get(projects, headers=headers).json()["items"][0]["id"], str(project_id))
        self.assertEqual(client.get(projects, headers=_headers("bob", [workspace_id])).status_code, 404)

    def test_browser_can_queue_persisted_protocol_in_durable_project(self):
        catalog = Mock(spec=PostgresReportCatalog)
        ws, project_id, campaign_id, protocol_id = (uuid4() for _ in range(4))
        catalog.project.return_value = ProjectView(id=project_id, workspace_id=ws, name="Durable", durable=True)
        view = CampaignView(
            id=campaign_id, workspace_id=ws, project_id=project_id, objective="Compare BM25",
            hypothesis="Length normalization changes recall", created_at=datetime.now(timezone.utc),
            status="queued", baseline_config=CandidateConfig(), durable=True, frozen=True,
            candidate_limit=1, minimum_gain=0.1, budget_limit_micros="0",
            row_version="1", event_sequence=1, protocol_id=protocol_id)
        catalog.create_campaign.side_effect = lambda scope, who, body, key: view if who.subject == "alice" else None
        catalog.campaigns.return_value = [view]
        catalog.get.return_value = None
        catalog.protocols.return_value = [{"id": str(protocol_id), "name": "Frozen", "minimum_gain": 0.1}]
        self.client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog))
        project = f"/api/v1/workspaces/{ws}/projects/{project_id}"
        self.assertTrue(self.client.get(project, headers=self.headers).json()["durable"])
        self.assertEqual(self.client.get(project + "/durable-protocols", headers=self.headers).json()["items"][0]["id"],
                         str(protocol_id))
        body = {
            "objective": view.objective, "hypothesis": view.hypothesis, "budget_limit_micros": 0,
            "durable": {"protocol_id": str(protocol_id), "baseline_config": {}, "candidates": [{"bm25_b": 0.0}]},
        }
        self.assertEqual(self.client.post(project + "/campaigns", headers=self.headers, json=body).status_code, 400)
        result = self.client.post(project + "/campaigns", headers={**self.headers, "Idempotency-Key": "queue"}, json=body)
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(result.json()["status"], "queued")
        self.assertEqual(self.client.get(project + f"/campaigns/{campaign_id}", headers=self.headers).headers["ETag"], '"1"')
        self.assertEqual(self.client.post(project + "/campaigns",
            headers={**_headers("bob"), "Idempotency-Key": "queue"}, json=body).status_code, 404)
        queued = CampaignEvent(ws, project_id, campaign_id, 1, "campaign.queued", {"status": "queued"})
        catalog.campaign_events.side_effect = lambda scope, who, ident, after: (
            (view, [queued] if after == 0 else []) if who.subject == "alice" and ident == campaign_id else None
        )
        events_url = project + f"/campaigns/{campaign_id}/events"
        replay = self.client.get(events_url, headers=self.headers)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertIn("id: 1\nevent: campaign.queued", replay.text)
        self.assertEqual(self.client.get(events_url, headers={**self.headers, "Last-Event-ID": "1"}).text, "")
        stale = self.client.get(events_url, headers={**self.headers, "Last-Event-ID": "5"})
        self.assertIn("event: snapshot_reset", stale.text)
        self.assertEqual(self.client.get(events_url, headers=_headers("bob")).status_code, 404)

    def test_completed_report_is_available_through_its_campaign_url(self):
        objects = MemoryObjectStorage()
        catalog = Mock(spec=PostgresReportCatalog)
        campaign_id, workspace_id, project_id = (uuid4() for _ in range(3))
        report = make_report(
            campaign_id=campaign_id, outcome="verified_improvement", minimum_gain=0.1, spent_micros=0,
            verification_status="independently_evaluated", revision=7,
            reproducibility=ReproducibilityManifest(
                frozen_fingerprint="fixture", source_versions={}, baseline_config=CandidateConfig(),
                evaluator_build="fixture"))
        content = report.model_dump_json().encode()
        objects.put("ar-reports", "fixture", content)
        published = PublishedCampaign(
            report, ObjectRef("ar-reports", "fixture", "memory", sha256_hex(content), len(content)),
            "Improve search", datetime.now(timezone.utc), 2, 2, 0)
        catalog.get.side_effect = lambda scope, key, who: published if (
            (scope.workspace_id, scope.project_id, key) == (workspace_id, project_id, campaign_id)
            and who.subject == "alice" and who.issuer == ISSUER) else None
        self.client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE),
                                           store=Store(objects=objects), report_catalog=catalog))
        path = f"/api/v1/workspaces/{workspace_id}/projects/{project_id}/campaigns/{campaign_id}"
        detail = self.client.get(path, headers=self.headers)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.headers["ETag"], '"7"')
        self.assertEqual(detail.json()["status"], "completed")
        self.assertEqual(self.client.get(path + "/report", headers=self.headers).json(), report.model_dump(mode="json"))
        self.assertEqual(self.client.get(path + "/report/download", headers=self.headers).content, content)
        self.assertEqual(self.client.get(path + "/report", headers=_headers("bob", [workspace_id])).status_code, 404)


class TestReadiness(ApiTestCase):
    def test_local_timing_is_opt_in_and_never_logs_probe_error_text(self):
        class UnavailableStorage(MemoryObjectStorage):
            def check_ready(self):
                raise ObjectStorageError("dummy-sensitive-probe-details")

        verifier = Hs256Verifier(SECRET, ISSUER, AUDIENCE)
        self._connect(create_app(verifier, store=Store(objects=UnavailableStorage())))
        with patch.dict(os.environ, {"RECURSION_LOCAL_READINESS_TIMING": "0"}):
            with self.assertNoLogs("uvicorn.error", level="INFO"):
                disabled = self.client.get("/health/ready")
        with patch.dict(os.environ, {"RECURSION_LOCAL_READINESS_TIMING": "1"}):
            with self.assertLogs("uvicorn.error", level="INFO") as captured:
                enabled = self.client.get("/health/ready")
        self.assertEqual((disabled.status_code, enabled.status_code), (503, 503))
        self.assertEqual(len(captured.output), 1)
        self.assertRegex(captured.output[0], r"Readiness component=object_storage elapsed_ms=\d+\.\d+$")

    def test_required_storage_failure_and_recovery(self):
        class RecoveringStorage(MemoryObjectStorage):
            available = False

            def check_ready(self):
                if not self.available:
                    raise ObjectStorageError("Storage unavailable")

        storage = RecoveringStorage()
        verifier = Hs256Verifier(SECRET, ISSUER, AUDIENCE)
        self._connect(create_app(verifier, store=Store(objects=storage)))
        self.assertEqual(self.client.get("/health/live").status_code, 200)
        self.assertEqual(self.client.get("/health/ready").status_code, 503)
        storage.available = True
        self.assertEqual(self.client.get("/health/ready").status_code, 200)

    def test_configured_campaign_search_is_used_for_evaluation_and_readiness(self):
        operator = Mock(spec=OpenSearchOperator)
        calls = []

        def rank(chunks, queries, *, b, limit):
            calls.append((list(chunks), dict(queries), b, limit))
            return {query_id: [] for query_id in queries}

        operator.rank_chunks.side_effect = rank
        service = CampaignService(candidate_ranker=OpenSearchCandidateRanker(operator))
        verifier = Hs256Verifier(SECRET, ISSUER, AUDIENCE)
        self._connect(create_app(verifier, service=service))
        self.assertEqual(self.client.get("/health/ready").status_code, 200)
        operator.version.side_effect = OpenSearchError("unavailable")
        self.assertEqual(self.client.get("/health/ready").status_code, 503)
        campaign = self.create_campaign()
        frozen = self.command(campaign["id"], "freeze", json=_fixture_payload())
        self.assertEqual(frozen.status_code, 202, frozen.text)
        started = self.command(campaign["id"], "start", key="start", if_match=frozen.json()["row_version"])
        self.assertEqual(started.json()["status"], "completed")
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(len(chunk) == 3 for chunk in calls[0][0]))
        report = self.client.get(f"{self.base}/campaigns/{campaign['id']}/report", headers=self.headers)
        self.assertEqual(report.json()["retrieval_backend"], "opensearch-bm25")

class TestMinioStorage(ApiTestCase):
    def setUp(self):
        try:
            from botocore.exceptions import ClientError
        except ImportError:
            self.skipTest("storage extra required")
        self.client_error = ClientError
        self.saved = {}
        self.reads = []
        self.unavailable_bucket = None
        storage = MinioObjectStorage(self)
        app = create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), store=Store(objects=storage))
        self._connect(app)

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch, ServerSideEncryption):
        self.assertEqual((IfNoneMatch, ServerSideEncryption), ("*", "AES256"))
        if Bucket == self.unavailable_bucket:
            raise self.client_error({"Error": {"Code": "ServiceUnavailable"}}, "PutObject")
        if (Bucket, Key) in self.saved:
            raise self.client_error({"ResponseMetadata": {"HTTPStatusCode": 412}}, "PutObject")
        version = f"test-version-{len(self.saved)}"
        self.saved[Bucket, Key] = (version, Body)
        return {"VersionId": version, "ServerSideEncryption": "AES256"}

    def head_object(self, *, Bucket, Key):
        return {"VersionId": self.saved[Bucket, Key][0]}

    def get_bucket_versioning(self, *, Bucket):
        return {"Status": "Suspended" if Bucket == self.unavailable_bucket else "Enabled"}

    def test_readiness_requires_versioning_on_all_api_buckets(self):
        self.assertEqual(self.client.get("/health/ready").status_code, 200)
        self.unavailable_bucket = "ar-reports"
        self.assertEqual(self.client.get("/health/ready").status_code, 503)

    def get_object(self, *, Bucket, Key, VersionId):
        version, content = self.saved[Bucket, Key]
        self.assertEqual(VersionId, version)
        self.reads.append(Bucket)
        return {"VersionId": version, "Body": io.BytesIO(content),
                "ServerSideEncryption": "AES256"}

    def test_source_artifact_and_published_report_use_exact_minio_versions(self):
        uploaded = self.client.post(
            f"{self.base}/sources", headers=self.headers,
            files={"file": ("notes.txt", b"orchid planting instructions", "text/plain")})
        self.assertEqual(uploaded.status_code, 202, uploaded.text)
        artifact = self.client.post(
            f"{self.base}/artifacts", headers=self.headers,
            json={"name": "notes.txt", "content_base64": base64.b64encode(b"evidence").decode()})
        self.assertEqual(artifact.status_code, 201, artifact.text)
        artifact_url = f"{self.base}/artifacts/{artifact.json()['id']}/download"
        self.assertEqual(self.client.get(artifact_url, headers=self.headers).content, b"evidence")

        cid = self.create_campaign()["id"]
        payload = _fixture_payload()
        payload["documents"] = {}
        payload["source_versions"] = {"doc": uploaded.json()["id"]}
        payload["validation_labels"] = {qid: ["doc"] for qid in payload["validation_queries"]}
        payload["holdout_labels"] = {qid: ["doc"] for qid in payload["holdout_queries"]}
        frozen = self.command(cid, "freeze", key="frozen", json=payload)
        self.assertEqual(frozen.status_code, 202, frozen.text)
        started = self.command(cid, "start", key="started", if_match=frozen.json()["row_version"])
        self.assertEqual(started.json()["status"], "completed")
        downloaded = self.client.get(f"{self.base}/campaigns/{cid}/report/download", headers=self.headers)
        self.assertEqual(downloaded.status_code, 200, downloaded.text)
        self.assertEqual(downloaded.json()["campaign_id"], cid)
        self.assertEqual(self.reads, ["ar-artifacts", "ar-sources", "ar-reports"])
        self.assertEqual({bucket for bucket, _ in self.saved}, set(self.reads))
        self.assertTrue(all(key.startswith(f"{self.ws_id}/{self.pr_id}/") for _, key in self.saved))
        artifact_key = next(key for key in self.saved if key[0] == "ar-artifacts")
        version, _ = self.saved[artifact_key]
        self.saved[artifact_key] = version, b"tampered"
        self.assertEqual(self.client.get(artifact_url, headers=self.headers).status_code, 503)

    def test_slow_storage_does_not_block_unrelated_authentication(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch

        started, release = Event(), Event()
        put = self.put_object

        def stall(**kwargs):
            started.set()
            self.assertTrue(release.wait(5))
            return put(**kwargs)

        with patch.object(self, "put_object", side_effect=stall), ThreadPoolExecutor(2) as pool:
            upload = pool.submit(self.client.post, f"{self.base}/artifacts", headers=self.headers,
                                 json={"name": "notes.txt", "content_base64": "dGVzdA=="})
            try:
                self.assertTrue(started.wait(3))
                me = pool.submit(self.client.get, "/api/v1/users/me", headers=_headers("bob"))
                self.assertEqual(me.result(timeout=2).status_code, 200)
            finally:
                release.set()
            self.assertEqual(upload.result(timeout=3).status_code, 201)

    def test_minio_failure_publishes_neither_upload_nor_report(self):
        self.unavailable_bucket = "ar-artifacts"
        body = {"name": "notes.txt", "content_base64": base64.b64encode(b"evidence").decode()}
        headers = {**self.headers, "Idempotency-Key": "artifact"}
        failed_upload = self.client.post(f"{self.base}/artifacts", headers=headers, json=body)
        self.assertEqual(failed_upload.status_code, 503, failed_upload.text)
        self.assertEqual(self.client.get(f"{self.base}/artifacts", headers=self.headers).json()["items"], [])
        self.unavailable_bucket = "ar-reports"
        self.assertEqual(self.client.post(f"{self.base}/artifacts", headers=headers, json=body).status_code, 201)

        cid = self.create_campaign()["id"]
        frozen = self.command(cid, "freeze", key="frozen", json=_fixture_payload())
        self.assertEqual(frozen.status_code, 202, frozen.text)
        started = self.command(cid, "start", key="started", if_match=frozen.json()["row_version"])
        self.assertEqual(started.json()["status"], "failed")
        self.assertEqual(self.client.get(f"{self.base}/campaigns/{cid}/report", headers=self.headers).status_code, 404)


class TestAuthAndScope(ApiTestCase):
    def test_invalid_jwt_shapes_and_expirations_return_401(self):
        valid = {"iss": ISSUER, "aud": AUDIENCE, "sub": "alice", "exp": int(time.time()) + 60}
        encode = lambda value: base64.urlsafe_b64encode(value).decode().rstrip("=")
        bad_header = ".".join(encode(part) for part in (b"[]", b"{}", b"signature"))
        tokens = [bad_header, sign_hs256_token(SECRET, []),
                  *(sign_hs256_token(SECRET, {**valid, "exp": value})
                    for value in (float("nan"), float("inf"), True))]
        for token in tokens:
            response = self.client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(response.status_code, 401)

    def test_missing_token_is_401_problem(self):
        response = self.client.get("/api/v1/users/me")
        self.assertEqual(response.status_code, 401)
        body = response.json()
        self.assertEqual(body["code"], "UNAUTHENTICATED")
        self.assertIn("request_id", body)

    def test_me_returns_principal(self):
        response = self.client.get("/api/v1/users/me", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], "alice")
        self.assertEqual(response.json()["workspace_ids"], [self.ws_id])
        self.assertEqual(response.json()["workspace_roles"], {self.ws_id: "owner"})

    def test_cross_workspace_access_is_404_no_leak(self):
        campaign = self.create_campaign()
        bob = _headers("bob")
        response = self.client.get(
            f"{self.base}/campaigns/{campaign['id']}", headers=bob)
        self.assertEqual(response.status_code, 404)
        other_ws = self.client.post("/api/v1/workspaces", headers=bob,
                                    json={"name": "bob-ws"})
        response = self.client.get(
            f"/api/v1/workspaces/{other_ws.json()['id']}/projects/{self.pr_id}"
            f"/campaigns/{campaign['id']}", headers=bob)
        self.assertEqual(response.status_code, 404)


class TestV1ResourceRoutes(ApiTestCase):
    def test_import_version_and_freeze_protocol_without_exposing_labels(self):
        from .test_model_runtime import ENV, NOW, FakeCompletion, config_dict
        from research.intelligence.model_runtime import ModelRuntimeConfig, build_model_runtime

        class ProposalCompletion(FakeCompletion):
            def __call__(self, **kwargs):
                response = super().__call__(**kwargs)
                response.choices[0].message.content = json.dumps({
                    "summary": "Test length normalization for development case d.",
                    "proposed_config": {"bm25_b": 0.0},
                })
                return response

        completion = ProposalCompletion()
        config = config_dict(spend_mode="performance")
        config["routes"][1]["charge_class"] = "metered"
        config["rate_cards"][0]["routes"][1].update(
            charge_class="metered", input_micros_per_1k_tokens="1000", output_micros_per_1k_tokens="1000")
        runtime = build_model_runtime(ModelRuntimeConfig.model_validate(config), environ=ENV,
                                      now_fn=lambda: NOW, completion_fn=completion)
        self._connect(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), service=self.service,
                                 model_runtime=runtime))
        headers = {**self.headers, "Idempotency-Key": "fixture"}
        src = self.client.post(f"{self.base}/sources", headers=headers,
                               files={"file": ("source.txt", b"orchid planting instructions", "text/plain")}).json()
        corpus = self.client.post(f"{self.base}/corpora", headers=headers,
                                  json={"name": "Garden", "source_version_ids": [src["id"]]}).json()
        rows = [
            {"id": "d", "split": "development", "query": "when should I sow seedlings", "relevant_document_ids": [src["source_id"]]},
            {"id": "v", "split": "validation", "query": "orchid instructions", "relevant_document_ids": [src["source_id"]]},
            {"id": "h", "split": "holdout", "query": "orchid planting", "relevant_document_ids": [src["source_id"]]},
        ]
        form = {"name": "Garden questions", "corpus_version_id": corpus["id"], "data_classification": "synthetic"}

        def upload(records, key, **fields):
            content = "\n".join(json.dumps(row) for row in records)
            return self.client.post(f"{self.base}/datasets",
                headers={**self.headers, "Idempotency-Key": key}, data={**form, **fields},
                files={"file": ("data.jsonl", content, "application/jsonl")})

        self.assertEqual(upload(rows, "private", data_classification="private").status_code, 422)
        duplicated = [*rows[:2], {**rows[2], "query": "ORCHID instructions!"}]
        self.assertIn("overlapping split query", upload(duplicated, "overlap").json()["detail"])
        response = upload(rows, "first")
        self.assertEqual(response.status_code, 202, response.text)
        self.assertNotIn(rows[2]["query"], response.text)
        self.assertNotIn("relevant_document_ids", response.text)
        dataset = response.json()
        self.assertEqual([row["question_count"] for row in dataset["splits"]], [1, 1, 1])
        self.assertEqual(upload(rows, "first").json(), dataset)
        second = upload(rows, "second", dataset_id=dataset["dataset_id"])
        self.assertEqual(second.status_code, 202, second.text)
        path = f"{self.base}/datasets/{dataset['dataset_id']}/versions"
        self.assertEqual(len(self.client.get(path, headers=self.headers).json()["items"]), 2)
        self.assertEqual(self.client.get(f"{path}/{dataset['id']}", headers=self.headers).json(), dataset)
        self.assertEqual(self.client.get(f"{path}/{dataset['id']}", headers=_headers("bob")).status_code, 404)
        result = self.client.post(f"{self.base}/protocols", headers=headers,
                                  json={"name": "Fixed evaluation", "dataset_version_id": dataset["id"], "minimum_gain": 0.1})
        self.assertEqual(result.status_code, 201, result.text)
        protocol = result.json()
        self.assertEqual(self.client.get(f"{self.base}/protocols/{protocol['id']}", headers=self.headers).json(), protocol)
        self.assertEqual(self.client.get(f"{self.base}/protocols", headers=self.headers).json()["items"], [protocol])
        self.assertEqual(self.client.get(f"{self.base}/datasets", headers=self.headers).json()["items"][0]["latest"]["id"],
                         second.json()["id"])
        campaign = self.create_campaign()
        preview_path = f"{self.base}/campaigns/{campaign['id']}/baseline-preview"
        preview_body = {"protocol_id": protocol["id"], "baseline_config": {"retrieval_mode": "bm25"}}
        self.assertEqual(self.client.post(preview_path, headers=_headers("bob"), json=preview_body).status_code, 404)
        preview = self.client.post(preview_path, headers=self.headers, json=preview_body)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json(), {
            "questions_checked": 1, "development_questions": 1, "questions_with_misses": 1,
            "examples": [{
                "query_id": "d", "query": rows[0]["query"], "retrieved": [],
                "missed": [{"document_id": src["source_id"], "source_version_id": src["id"], "name": "source.txt"}],
            }],
        })
        proposal_path = f"{self.base}/campaigns/{campaign['id']}/candidate-proposal"
        proposal_headers = {**self.headers, "If-Match": campaign["row_version"]}
        limited = self.create_campaign(budget_limit_micros=0)
        denied = self.client.post(f"{self.base}/campaigns/{limited['id']}/candidate-proposal",
                                  headers=proposal_headers, json=preview_body)
        self.assertEqual(denied.json()["code"], "BUDGET_DENIED")
        self.assertEqual(completion.calls, [])
        proposal = self.client.post(proposal_path, headers=proposal_headers, json=preview_body)
        self.assertEqual(proposal.status_code, 200, proposal.text)
        self.assertEqual(proposal.json()["evidence_query_ids"], ["d"])
        self.assertEqual(proposal.json()["config"]["bm25_b"], 0.0)
        replay = self.client.post(proposal_path, headers={**proposal_headers, "If-Match": '"1"'}, json=preview_body)
        self.assertEqual(replay.json(), proposal.json())
        self.assertEqual(len(completion.calls), 1)
        prompt = json.loads(completion.calls[0]["messages"][1]["content"])
        self.assertEqual(prompt["objective"], "Beat baseline recall")
        self.assertEqual([row["query"] for row in prompt["development_evidence"]["misses"]], [rows[0]["query"]])
        run_state = self.service.get(UUID(campaign["id"]), workspace_id=UUID(self.ws_id), project_id=UUID(self.pr_id))
        self.assertEqual([entry.status for entry in run_state.budget.reservations.values()], ["settled"])
        self.assertEqual(run_state.budget.spent_micros, 150)
        budget_patch = self.client.patch(f"{self.base}/campaigns/{campaign['id']}", headers=proposal_headers,
                                         json={"budget_limit_micros": 149})
        self.assertEqual(budget_patch.status_code, 409)
        comparison = self.client.post(f"{self.base}/campaigns/{campaign['id']}/development-comparison",
                                      headers=self.headers, json={**preview_body, "candidate": proposal.json()["config"]})
        self.assertEqual(comparison.status_code, 200, comparison.text)
        self.assertEqual(comparison.json(), {"questions_checked": 1, "improved": 0, "regressed": 0, "examples": []})
        body = {"protocol_id": protocol["id"], "candidates": [proposal.json()["config"]]}
        mixed = self.command(campaign["id"], "freeze", key="mixed", json={**body, "validation_queries": {"a": "override"}})
        self.assertEqual(mixed.json()["code"], "AMBIGUOUS_PROTOCOL")
        frozen = self.command(campaign["id"], "freeze", json=body)
        self.assertEqual(frozen.status_code, 202, frozen.text)
        self.assertEqual(frozen.json()["protocol_id"], protocol["id"])
        self.assertEqual(frozen.json()["minimum_gain"], 0.1)
        self.assertEqual(self.client.post(preview_path, headers=self.headers, json=preview_body).status_code, 409)
        run = self.command(campaign["id"], "start", key="start", if_match=frozen.json()["row_version"])
        self.assertEqual(run.status_code, 202, run.text)
        self.assertEqual(run.json()["status"], "completed")
        report = self.client.get(f"{self.base}/campaigns/{campaign['id']}/report", headers=self.headers).json()
        self.assertEqual(report["reproducibility"]["protocol_id"], protocol["id"])
        self.assertEqual(report["reproducibility"]["dataset_version_id"], dataset["id"])
        self.assertEqual(report["reproducibility"]["source_versions"], {src["source_id"]: src["id"]})
        self.assertTrue(run_state.report.verify_fingerprint())

    def test_membership_roles_and_revocation(self):
        members = f"/api/v1/workspaces/{self.ws_id}/members"
        bob = _headers("bob", workspaces=[UUID(self.ws_id)])
        self.assertEqual(self.client.get(f"{self.base}", headers=bob).status_code, 404)
        self.assertEqual(self.client.put(f"{members}/unregistered", headers=self.headers,
                                         json={"role": "viewer"}).status_code, 404)
        invited = self.client.put(f"{members}/bob", headers=self.headers, json={"role": "viewer"})
        self.assertEqual(invited.status_code, 201, invited.text)
        self.assertEqual(self.client.get(self.base, headers=bob).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/users/me", headers=bob).json()["workspace_roles"],
                         {self.ws_id: "viewer"})
        self.assertEqual(self.client.get(members, headers=bob).status_code, 403)
        self.assertEqual(self.client.patch(self.base, headers=bob, json={"name": "blocked"}).status_code, 403)
        page = self.client.get(members, headers=self.headers, params={"limit": 1}).json()
        self.assertEqual(page["items"][0]["role"], "owner")
        self.assertTrue(page["next_cursor"])
        self.assertEqual(self.client.put(f"{members}/alice", headers=self.headers,
                                         json={"role": "developer"}).status_code, 409)
        changed = self.client.put(f"{members}/bob", headers=self.headers, json={"role": "developer"})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(self.client.patch(self.base, headers=bob, json={"name": "renamed"}).status_code, 200)
        self.assertEqual(self.client.patch(self.base, headers=bob, json={"status": "archived"}).status_code, 403)
        self.assertEqual(self.client.delete(f"{members}/bob", headers=self.headers).status_code, 428)
        self.assertEqual(self.client.delete(f"{members}/bob", headers={
            **self.headers, "If-Match": invited.headers["ETag"]}).status_code, 412)
        self.assertEqual(self.client.delete(f"{members}/bob", headers={
            **self.headers, "If-Match": changed.headers["ETag"]}).status_code, 204)
        self.assertEqual(self.client.get(self.base, headers=bob).status_code, 404)
        self.assertEqual(self.client.get("/api/v1/users/me", headers=bob).json()["workspace_ids"], [])

    def test_archive_preserves_reads_and_blocks_draft_commands(self):
        campaign = self.create_campaign()
        internal = self.service.campaigns[UUID(campaign["id"])]
        self.service.freeze(internal.id, workspace_id=internal.workspace_id,
                            project_id=internal.project_id, **_fixture_payload())
        self.service.start(internal.id, workspace_id=internal.workspace_id, project_id=internal.project_id)
        blocked = self.client.patch(self.base, headers=self.headers, json={"status": "archived"})
        self.assertEqual(blocked.json()["code"], "PROJECT_HAS_ACTIVE_CAMPAIGNS")
        cancelled = self.command(campaign["id"], "cancel", if_match=str(internal.revision))
        self.assertEqual(cancelled.status_code, 202)
        draft_id = self.create_campaign()["id"]
        archive = self.client.patch(self.base, headers=self.headers, json={"status": "archived"})
        self.assertEqual(archive.status_code, 200, archive.text)
        self.assertEqual(archive.json()["status"], "archived")
        self.assertEqual(self.client.get(self.base, headers=self.headers).json()["status"], "archived")
        self.assertEqual(self.command(draft_id, "freeze", json=_fixture_payload()).json()["code"],
                         "PROJECT_ARCHIVED")
        response = self.client.patch(f"{self.base}/campaigns/{draft_id}",
                                     headers={**self.headers, "If-Match": '"1"'}, json={"objective": "blocked"})
        self.assertEqual(response.json()["code"], "PROJECT_ARCHIVED")

    def test_corpus_version_freezes_exact_revisions_and_scope(self):
        file = {"file": ("evidence.txt", b"original corpus evidence", "text/plain")}
        initial = self.client.post(f"{self.base}/sources", headers=self.headers, files=file).json()
        source_id = initial["source_id"]
        payload = {"name": "Pinned corpus", "source_version_ids": [initial["id"]]}
        headers = {**self.headers, "Idempotency-Key": "corpus-1"}
        self.assertEqual(self.client.post(f"{self.base}/corpora", headers=self.headers,
                                          json=payload).status_code, 400)
        created = self.client.post(f"{self.base}/corpora", headers=headers, json=payload)
        self.assertEqual(created.status_code, 201, created.text)
        corpus_id = created.json()["id"]
        self.assertEqual(self.client.post(f"{self.base}/corpora", headers=headers, json=payload).json(),
                         created.json())
        latest = self.client.post(f"{self.base}/sources/{source_id}/versions", headers=self.headers,
                                  files={"file": ("new.txt", b"newer evidence", "text/plain")}).json()
        duplicate = self.client.post(f"{self.base}/corpora", headers={**headers, "Idempotency-Key": "duplicate"},
                                     json={**payload, "source_version_ids": [initial["id"], latest["id"]]})
        self.assertEqual(duplicate.json()["code"], "DUPLICATE_CORPUS_SOURCE")
        self.assertEqual(self.client.get(f"{self.base}/corpora", headers=self.headers).json()["items"],
                         [created.json()])
        self.assertEqual(self.client.get(f"{self.base}/corpora/{corpus_id}", headers=self.headers).json(),
                         created.json())
        other = self.create_campaign()
        freeze = {"corpus_version_id": corpus_id, "validation_queries": {"v": "original evidence"},
                  "holdout_queries": {"h": "corpus evidence"}, "validation_labels": {"v": [source_id]},
                  "holdout_labels": {"h": [source_id]}, "candidates": []}
        self.assertEqual(self.command(other["id"], "freeze", key="mixed",
                                      json={**freeze, "documents": {"x": "y"}}).json()["code"], "AMBIGUOUS_CORPUS")
        result = self.command(other["id"], "freeze", json=freeze)
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(self.service.campaigns[UUID(other["id"])].run_documents[source_id],
                         "original corpus evidence")
        second_project = self.client.post(f"/api/v1/workspaces/{self.ws_id}/projects", headers=self.headers,
                                          json={"name": "Other"}).json()["id"]
        other_base = f"/api/v1/workspaces/{self.ws_id}/projects/{second_project}"
        self.assertEqual(self.client.get(f"{other_base}/corpora/{corpus_id}", headers=self.headers).status_code, 404)
        self.assertEqual(self.client.post(f"{other_base}/corpora", headers=headers, json=payload).status_code, 404)

    def test_inspection_and_budget_follow_campaign_lifecycle(self):
        campaign = self.create_campaign()
        campaign_id = campaign["id"]
        path = f"{self.base}/campaigns/{campaign_id}"
        get = lambda resource, **kwargs: self.client.get(f"{path}/{resource}", headers=self.headers, **kwargs)
        self.assertEqual(get("experiments").json()["items"], [])
        hypothesis = get("hypotheses").json()["items"][0]
        self.assertFalse(hypothesis["frozen"])
        fixture = _fixture_payload()
        fixture["baseline_config"] = {"bm25_b": 0.75}
        frozen = self.command(campaign_id, "freeze", json=fixture)
        self.assertEqual(frozen.status_code, 202, frozen.text)
        self.assertEqual(get("hypotheses").json()["items"][0], {**hypothesis, "frozen": True})
        page = get("experiments", params={"limit": 1}).json()
        self.assertEqual(page["items"][0]["kind"], "baseline")
        self.assertEqual(page["items"][0]["status"], "planned")
        self.assertEqual(len(get("experiments", params={"cursor": page["next_cursor"]}).json()["items"]), 2)
        self.assertEqual(len(get("experiments", params={"kind": "candidate"}).json()["items"]), 2)
        experiment = f"experiments/{page['items'][0]['id']}"
        self.assertEqual(get(experiment).json(), page["items"][0])
        self.assertEqual(get(f"experiments/{uuid4()}").status_code, 404)
        self.assertEqual(get(f"{experiment}/attempts").json()["items"], [])
        internal = self.service.campaigns[UUID(campaign_id)]
        self.service.start(internal.id, workspace_id=internal.workspace_id, project_id=internal.project_id)

        def favor_candidate(documents, queries, config):
            if config.bm25_b == 0:
                return {query_id: fixture["validation_labels"][query_id] for query_id in queries}
            return {query_id: [] for query_id in queries}

        report = self.service.run_campaign(internal.id, workspace_id=internal.workspace_id,
                                           project_id=internal.project_id, ranker=favor_candidate)
        self.assertIsNotNone(report.baseline_holdout_recall_at_10)
        protected = next(item for item in self.service.evaluation_writer.evaluations_for(
            internal.workspace_id, internal.project_id, internal.id, internal.baseline_experiment_id)
            if item.stage == "confirmation")
        attempts = get(f"{experiment}/attempts").json()["items"]
        evaluations = get(f"{experiment}/evaluations").json()["items"]
        self.assertEqual([item["purpose"] for item in attempts], ["validation"])
        self.assertEqual([item["stage"] for item in evaluations], ["validation"])
        self.assertEqual(evaluations[0]["attempt_id"], attempts[0]["id"])
        self.assertEqual({metric["name"] for metric in evaluations[0]["metrics"]}, {"recall_at_10", "mrr_at_10"})
        detail = get(experiment).json()
        self.assertEqual(detail["status"], "succeeded")
        self.assertEqual(detail["validation"], evaluations[0])
        self.assertEqual(detail["latest_validation_attempt"], attempts[0])
        self.assertEqual(get("budget").json(), {"limit_micros": "1000000", "spent_micros": "0",
                                               "reserved_micros": "0", "remaining_micros": "1000000",
                                               "uncertain_micros": "0"})
        reservation = internal.budget.reserve(internal.id, "overshoot-probe", 3)
        internal.budget.settle(reservation.id, 5)
        internal.budget.reserve(internal.id, "open-probe", 7)
        budget = get("budget").json()
        self.assertEqual([budget[key] for key in ("spent_micros", "reserved_micros", "remaining_micros",
                                                  "uncertain_micros")], ["5", "7", "999988", "5"])
        for resource in ("events", "experiments", experiment, f"{experiment}/attempts", f"{experiment}/evaluations"):
            response = get(resource)
            self.assertNotIn(str(protected.attempt_id), response.text)
            self.assertNotIn("confirmation", response.text)

    def test_budget_increase_is_bounded_owner_authorized_and_consumed_once(self):
        campaign = self.create_campaign()
        path = f"{self.base}/campaigns/{campaign['id']}"
        approvals = f"{path}/approvals"
        members = f"/api/v1/workspaces/{self.ws_id}/members"
        bob = _headers("bob")
        self.client.get("/api/v1/users/me", headers=bob)
        self.client.put(f"{members}/bob", headers=self.headers, json={"role": "developer"})
        proposed = {"proposed_budget_limit_micros": 2_000_000, "reason": "More validation runs"}
        self.assertEqual(self.client.post(approvals, headers=bob, json=proposed).status_code, 400)
        request_key = {**bob, "Idempotency-Key": "budget-request"}
        excessive = self.client.post(approvals, headers=request_key,
                                     json={**proposed, "proposed_budget_limit_micros": 100_000_001})
        self.assertEqual(excessive.status_code, 409)
        request = self.client.post(approvals, headers=request_key, json=proposed)
        self.assertEqual(request.status_code, 201, request.text)
        approval = request.json()
        self.assertEqual(approval["base_budget_limit_micros"], "1000000")
        self.assertEqual(self.client.post(approvals, headers=request_key, json=proposed).json(), approval)
        self.assertEqual(self.client.get(f"{path}/budget", headers=bob).json()["limit_micros"], "1000000")
        self.assertEqual(self.client.get(approvals, headers=bob, params={"status": "pending"}).json()["items"],
                         [approval])
        decision_url = f"{approvals}/{approval['id']}/decision"
        decision = {"decision": "approved", "action_sha256": approval["action_sha256"]}
        self.assertEqual(self.client.post(decision_url, headers=request_key, json=decision).status_code, 403)
        decision_key = {**self.headers, "Idempotency-Key": "budget-decision"}
        invalid = self.client.post(decision_url, headers=decision_key,
                                   json={**decision, "action_sha256": "a" * 64})
        self.assertEqual(invalid.status_code, 409)
        done = self.client.post(decision_url, headers=decision_key, json=decision)
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(done.json()["status"], "approved")
        self.assertEqual(self.client.post(decision_url, headers=decision_key, json=decision).json(), done.json())
        self.assertEqual(self.client.post(decision_url, headers={**self.headers, "Idempotency-Key": "again"},
                                          json=decision).status_code, 409)
        self.assertEqual(self.client.get(f"{path}/budget", headers=bob).json()["limit_micros"], "2000000")

        proposed["proposed_budget_limit_micros"] = 3_000_000
        request = self.client.post(approvals, headers={**bob, "Idempotency-Key": "stale"}, json=proposed)
        self.assertEqual(request.status_code, 201, request.text)
        identifier = UUID(request.json()["id"])
        record = self.service.campaigns[UUID(campaign["id"])]
        record.budget_approvals[identifier] = replace(
            record.budget_approvals[identifier], expires_at=datetime(2000, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(self.client.get(approvals, headers=bob, params={"status": "expired"}).json()["items"][0]["id"],
                         str(identifier))
        expired = self.client.post(f"{approvals}/{identifier}/decision", headers=decision_key,
                                   json={**decision, "action_sha256": request.json()["action_sha256"]})
        self.assertEqual(expired.status_code, 409)

    def test_failed_validation_attempt_is_visible_without_an_evaluation(self):
        campaign = self.create_campaign()
        campaign_id = campaign["id"]
        result = self.command(campaign_id, "freeze", json=_fixture_payload())
        self.assertEqual(result.status_code, 202, result.text)
        internal = self.service.campaigns[UUID(campaign_id)]
        scope = {"workspace_id": internal.workspace_id, "project_id": internal.project_id}
        self.service.start(internal.id, **scope)

        def fail_ranker(*args):
            raise RuntimeError("private provider error")

        self.assertIsNone(self.service.run_campaign(internal.id, ranker=fail_ranker, **scope))
        self.assertEqual(internal.status, "failed")
        path = f"{self.base}/campaigns/{campaign_id}/experiments"
        baseline = self.client.get(path, headers=self.headers, params={"status": "failed"}).json()["items"]
        self.assertEqual([item["kind"] for item in baseline], ["baseline"])
        self.assertIsNone(baseline[0]["validation"])
        self.assertEqual(baseline[0]["latest_validation_attempt"]["status"], "failed")
        experiment = f"{path}/{baseline[0]['id']}"
        attempts = self.client.get(f"{experiment}/attempts", headers=self.headers)
        self.assertEqual(attempts.json()["items"][0]["status"], "failed")
        self.assertNotIn("private provider error", attempts.text)
        self.assertEqual(self.client.get(f"{experiment}/evaluations", headers=self.headers).json()["items"], [])


class TestCampaignCreate(ApiTestCase):
    def test_create_expresses_a_real_campaign(self):
        view = self.create_campaign()
        self.assertEqual(view["status"], "draft")
        self.assertEqual(view["objective"], "Beat baseline recall")
        self.assertEqual(view["hypothesis"], "Length normalization helps")
        self.assertEqual(view["candidate_limit"], 2)
        self.assertEqual(view["budget_limit_micros"], "1000000")  # decimal string
        self.assertEqual(view["row_version"], "1")  # decimal string
        self.assertIsNone(view["outcome"])
        self.assertNotIn("protocol_id", view)
        self.assertIn(view["id"], [str(c.id) for c in self.service.campaigns.values()])

    def test_create_validation_failure_is_422_problem(self):
        response = self.client.post(f"{self.base}/campaigns", headers=self.headers,
                                    json={"objective": "x"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["code"], "VALIDATION_FAILED")
        self.assertTrue(response.json()["errors"])

    def test_get_campaign_exposes_etag(self):
        view = self.create_campaign()
        response = self.client.get(f"{self.base}/campaigns/{view['id']}",
                                   headers=self.headers)
        self.assertEqual(response.headers["ETag"], '"1"')


class TestPatch(ApiTestCase):
    def test_patch_draft_edits_and_bumps_version(self):
        view = self.create_campaign()
        response = self.client.patch(
            f"{self.base}/campaigns/{view['id']}", headers={
                **self.headers, "If-Match": '"1"'},
            json={"objective": "A sharper objective"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["objective"], "A sharper objective")
        self.assertEqual(response.json()["row_version"], "2")
        self.assertEqual(response.headers["ETag"], '"2"')

    def test_patch_preconditions(self):
        view = self.create_campaign()
        missing = self.client.patch(f"{self.base}/campaigns/{view['id']}",
                                    headers=self.headers, json={"objective": "y"})
        self.assertEqual(missing.status_code, 428)
        stale = self.client.patch(f"{self.base}/campaigns/{view['id']}", headers={
            **self.headers, "If-Match": '"9"'}, json={"objective": "y"})
        self.assertEqual(stale.status_code, 412)

    def test_patch_after_completion_is_409(self):
        view = self.create_campaign()
        cid = view["id"]
        self.command(cid, "freeze", key="fz", if_match="1", json=_fixture_payload())
        started = self.command(cid, "start", key="st", if_match="2")
        self.assertEqual(started.json()["status"], "completed")
        response = self.client.patch(
            f"{self.base}/campaigns/{cid}", headers={
                **self.headers, "If-Match": f'"{started.json()["row_version"]}"'},
            json={"objective": "too late"})
        self.assertEqual(response.status_code, 409)


class TestCommands(ApiTestCase):
    def test_missing_idempotency_key_is_400(self):
        view = self.create_campaign()
        response = self.command(view["id"], "cancel", key=None)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "IDEMPOTENCY_KEY_REQUIRED")

    def test_missing_if_match_is_428_and_stale_is_412(self):
        view = self.create_campaign()
        missing = self.command(view["id"], "cancel", if_match=None)
        self.assertEqual(missing.status_code, 428)
        stale = self.command(view["id"], "cancel", if_match="42")
        self.assertEqual(stale.status_code, 412)
        self.assertEqual(stale.json()["code"], "ETAG_MISMATCH")

    def test_cancel_draft_then_conflict(self):
        view = self.create_campaign()
        response = self.command(view["id"], "cancel")
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["status"], "cancelled")
        again = self.command(view["id"], "cancel", key="key-2", if_match="3")
        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.json()["code"], "CAMPAIGN_STATE_CONFLICT")

    def test_idempotent_replay_precedes_if_match(self):
        view = self.create_campaign()
        first = self.command(view["id"], "cancel", key="replay-me", if_match="1")
        self.assertEqual(first.status_code, 202)
        # Same key, now-stale ETag: the replay is answered first.
        replay = self.command(view["id"], "cancel", key="replay-me", if_match="99")
        self.assertEqual(replay.status_code, 202)
        self.assertEqual(replay.json(), first.json())

    def test_freeze_with_typoed_candidate_key_is_422(self):
        view = self.create_campaign()
        payload = _fixture_payload()
        payload["candidates"] = [{"bm25_bb": 0.75}]
        response = self.command(view["id"], "freeze", key="fz-bad", json=payload)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["code"], "VALIDATION_FAILED")

    def test_start_actually_executes_and_report_is_served(self):
        view = self.create_campaign()
        cid = view["id"]
        early = self.client.get(f"{self.base}/campaigns/{cid}/report",
                                headers=self.headers)
        self.assertEqual(early.status_code, 409)
        self.assertEqual(early.json()["code"], "REPORT_PENDING")
        frozen = self.command(cid, "freeze", key="fz", json=_fixture_payload())
        self.assertEqual(frozen.status_code, 202, frozen.text)
        self.assertTrue(frozen.json()["frozen"])
        started = self.command(cid, "start", key="st", if_match="2")
        self.assertEqual(started.status_code, 202, started.text)
        self.assertEqual(started.json()["status"], "completed")
        # The API create contract carries no baseline_config, so the
        # baseline is the canonical default (bm25_b=0.75) — already the
        # fixture's best; execution ran fully and honestly found no
        # verified improvement. (Service-level tests prove the
        # verified_improvement path with an explicit baseline.)
        self.assertEqual(started.json()["outcome"], "no_verified_improvement")
        report = self.client.get(f"{self.base}/campaigns/{cid}/report",
                                 headers=self.headers)
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json()["outcome"], "no_verified_improvement")
        self.assertEqual(report.json()["spent_micros"], 0)


class TestDeployedCommands(ApiTestCase):
    run_in_background = True

    def test_start_acknowledges_queue_before_background_execution_and_replays(self):
        cid = self.create_campaign()["id"]
        frozen = self.command(cid, "freeze", key="freeze", json=_fixture_payload())
        self.assertEqual(frozen.status_code, 202, frozen.text)
        version = frozen.json()["row_version"]
        started = self.command(cid, "start", key="start", if_match=version)
        self.assertEqual(started.status_code, 202, started.text)
        self.assertEqual(started.json()["status"], "queued")
        result = self.client.get(f"{self.base}/campaigns/{cid}/report", headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["verification_status"], "development_only")
        replay = self.command(cid, "start", key="start", if_match=version)
        self.assertEqual(replay.json(), started.json())


class TestPagination(ApiTestCase):
    def test_cursor_walks_all_campaigns(self):
        ids = [self.create_campaign()["id"] for _ in range(5)]
        seen, cursor = [], None
        for page_number in range(3):
            params = {"limit": 2}
            if cursor is not None:
                params["cursor"] = cursor
            response = self.client.get(f"{self.base}/campaigns", headers=self.headers,
                                       params=params)
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            seen.extend(item["id"] for item in body["items"])
            cursor = body["next_cursor"]
            if page_number < 2:
                self.assertIsNotNone(cursor)
        self.assertIsNone(cursor)
        self.assertEqual(seen, ids)

    def test_invalid_cursor_is_400(self):
        self.create_campaign()
        response = self.client.get(f"{self.base}/campaigns", headers=self.headers,
                                   params={"cursor": "not-a-cursor"})
        self.assertEqual(response.status_code, 400)


class TestEvents(ApiTestCase):
    def _completed_campaign(self):
        view = self.create_campaign()
        cid = view["id"]
        self.command(cid, "freeze", key="fz", json=_fixture_payload())
        self.command(cid, "start", key="st", if_match="2")
        return cid

    @staticmethod
    def _parse_sse(text):
        events = []
        for block in text.strip().split("\n\n"):
            if not block.strip():
                continue
            event = {}
            for line in block.splitlines():
                field, _, value = line.partition(": ")
                event[field] = json.loads(value) if field == "data" else value
            events.append(event)
        return events

    def test_sse_replays_the_service_event_log(self):
        cid = self._completed_campaign()
        response = self.client.get(f"{self.base}/campaigns/{cid}/events",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200)
        events = self._parse_sse(response.text)
        service_events = self.service.events_for(
            UUID(cid), workspace_id=UUID(self.ws_id), project_id=UUID(self.pr_id))
        self.assertEqual([int(e["id"]) for e in events],
                         [e.sequence for e in service_events])
        self.assertEqual(events[0]["event"], "campaign.created")
        self.assertEqual(events[-1]["event"], "report.published")
        self.assertEqual(events[0]["data"]["event_type"], "campaign.created")
        self.assertEqual(events[0]["data"]["schema_version"], 1)

    def test_sse_resume_and_stale_cursor_snapshot_reset(self):
        cid = self._completed_campaign()
        all_events = self._parse_sse(self.client.get(
            f"{self.base}/campaigns/{cid}/events", headers=self.headers).text)
        last = int(all_events[-1]["id"])
        resumed = self._parse_sse(self.client.get(
            f"{self.base}/campaigns/{cid}/events",
            headers={**self.headers, "Last-Event-ID": str(last - 1)}).text)
        self.assertEqual([int(e["id"]) for e in resumed], [last])
        stale = self.client.get(f"{self.base}/campaigns/{cid}/events",
                                headers={**self.headers, "Last-Event-ID": "9999"})
        self.assertIn("event: snapshot_reset", stale.text)
        self.assertIn('"status": "completed"', stale.text)

    def test_events_cross_workspace_denied(self):
        cid = self._completed_campaign()
        response = self.client.get(f"{self.base}/campaigns/{cid}/events",
                                   headers=_headers("bob"))
        self.assertEqual(response.status_code, 404)


class TestSourcesAndArtifacts(ApiTestCase):
    def test_retrying_upload_reuses_source_and_freeze_pins_exact_revision(self):
        headers = {**self.headers, "Idempotency-Key": "source-upload"}
        def upload(content):
            return self.client.post(f"{self.base}/sources", headers=headers,
                                    files={"file": ("doc.md", content, "text/markdown")})
        first = upload(b"original text")
        self.assertEqual(first.status_code, 202, first.text)
        self.assertEqual(upload(b"original text").json(), first.json())
        self.assertEqual(upload(b"different text").status_code, 409)
        original = first.json()
        source = f"{self.base}/sources/{original['source_id']}"
        version_headers = {**self.headers, "Idempotency-Key": "source-revision"}
        for _ in range(2):
            response = self.client.post(f"{source}/versions", headers=version_headers,
                                        files={"file": ("doc.md", b"revised", "text/markdown")})
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["revision"], 2)
        catalog = self.client.get(f"{self.base}/sources", headers=self.headers).json()
        self.assertEqual([entry["revision"] for entry in catalog["items"]], [2])
        versions = self.client.get(f"{source}/versions", headers=self.headers).json()
        self.assertEqual([item["revision"] for item in versions["items"]], [1, 2])
        self.assertEqual(self.client.get(f"{source}/versions/{original['id']}", headers=self.headers).json(), original)
        search = f"{self.base}/knowledge/search"
        hits = self.client.get(search, headers=self.headers, params={"q": "revised"}).json()["items"]
        self.assertEqual([hit["source_version_id"] for hit in hits], [versions["items"][1]["id"]])
        self.assertEqual(self.client.get(search, headers=self.headers, params={"q": "original"}).json()["items"], [])
        self.assertEqual(self.client.get(search, headers=_headers("bob"), params={"q": "revised"}).status_code, 404)

        campaign = self.create_campaign()
        body = {"documents": {}, "source_versions": {"doc": original["id"]},
                "baseline_config": {"bm25_b": 0.1}, "validation_queries": {"v": "original"},
                "validation_labels": {"v": ["doc"]}, "holdout_queries": {"h": "text"},
                "holdout_labels": {"h": ["doc"]}, "candidates": [{"bm25_b": 0.75}]}
        frozen = self.command(campaign["id"], "freeze", key="freeze-sources", json=body)
        self.assertEqual(frozen.status_code, 202, frozen.text)
        self.assertEqual(frozen.json()["baseline_config"]["bm25_b"], 0.1)
        record = self.service.get(UUID(campaign["id"]), workspace_id=UUID(self.ws_id), project_id=UUID(self.pr_id))
        self.assertEqual(dict(record.run_documents), {"doc": "original text"})
        started = self.command(campaign["id"], "start", key="start-sources", if_match=frozen.json()["row_version"])
        self.assertEqual(started.status_code, 202, started.text)
        report_url = f"{self.base}/campaigns/{campaign['id']}/report"
        downloaded = self.client.get(f"{report_url}/download", headers=self.headers)
        self.assertEqual(downloaded.status_code, 200, downloaded.text)
        self.assertEqual(downloaded.headers["x-content-sha256"], hashlib.sha256(downloaded.content).hexdigest())
        self.assertEqual(downloaded.json(), self.client.get(report_url, headers=self.headers).json())

    def test_freeze_rejects_source_version_from_a_different_project(self):
        project = self.client.post(f"/api/v1/workspaces/{self.ws_id}/projects", headers=self.headers,
                                   json={"name": "Foreign project"}).json()
        source = self.client.post(f"/api/v1/workspaces/{self.ws_id}/projects/{project['id']}/sources",
                                  headers=self.headers, files={"file": ("doc.txt", b"sample", "text/plain")}).json()
        hits = self.client.get(f"{self.base}/knowledge/search", headers=self.headers, params={"q": "sample"})
        self.assertEqual(hits.json()["items"], [])
        campaign = self.create_campaign()
        response = self.command(campaign["id"], "freeze", key="foreign-source",
                                json={**_fixture_payload(), "source_versions": {"foreign": source["id"]}})
        self.assertEqual(response.status_code, 404, response.text)

    def test_source_upload_and_read(self):
        response = self.client.post(
            f"{self.base}/sources", headers=self.headers,
            files={"file": ("notes.md", b"# Notes\n", "text/markdown")},
            data={"name": "notes", "kind": "markdown"})
        self.assertEqual(response.status_code, 202, response.text)
        source_id = response.json()["source_id"]
        fetched = self.client.get(f"{self.base}/sources/{source_id}",
                                  headers=self.headers)
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["revision"], 1)

    def test_artifact_round_trip(self):
        content = base64.b64encode(b"report-bytes").decode()
        created = self.client.post(f"{self.base}/artifacts", headers=self.headers,
                                   json={"name": "report.txt",
                                         "content_base64": content})
        self.assertEqual(created.status_code, 201, created.text)
        artifact_id = created.json()["id"]
        download = self.client.get(f"{self.base}/artifacts/{artifact_id}/download",
                                   headers=self.headers)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, b"report-bytes")

    def test_artifact_download_distinguishes_policy_denial_from_storage_failure(self):
        from unittest.mock import patch
        from research.api.object_storage import ObjectReadDenied, ObjectStorageError

        artifact = self.client.post(f"{self.base}/artifacts", headers=self.headers,
                                    json={"name": "test", "content_base64": "dGVzdA=="})
        self.assertEqual(artifact.status_code, 201, artifact.text)
        url = f"{self.base}/artifacts/{artifact.json()['id']}/download"
        for error, status, code in (
            (ObjectReadDenied("Not allowed"), 403, "OBJECT_READ_NOT_AUTHORIZED"),
            (ObjectStorageError("Read failed"), 503, "OBJECT_STORAGE_UNAVAILABLE"),
        ):
            with self.subTest(status=status), patch.object(self.client.app.state.store.objects, "read", side_effect=error):
                response = self.client.get(url, headers=self.headers)
                self.assertEqual(response.status_code, status, response.text)
                self.assertEqual(response.json()["code"], code)

    def test_workspace_project_flow_and_listing(self):
        response = self.client.get(f"/api/v1/workspaces/{self.ws_id}/projects",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([p["id"] for p in response.json()["items"]], [self.pr_id])
        self.assertIsNone(response.json()["next_cursor"])


class TestResearchSearch(unittest.TestCase):
    def test_search_returns_only_scoped_summaries_and_requires_authentication(self):
        catalog = Mock(spec=PostgresReportCatalog)
        workspace_id, project_id, plan_id = uuid4(), uuid4(), uuid4()
        catalog.search_research.return_value = ResearchSearchResults(
            items=[ResearchSearchHit(id=plan_id, project_id=project_id, project_name="Capacity",
                                     objective="Measure throughput", revision=2)],
            has_more=False,
        )
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog))
        route = f"/api/v1/workspaces/{workspace_id}/research/search"
        self.assertEqual(client.get(route, params={"q": "throughput"}).status_code, 401)
        catalog.search_research.assert_not_called()
        response = client.get(route, headers=_headers(), params={"q": " throughput ", "limit": 3})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"items": [{"id": str(plan_id), "project_id": str(project_id),
            "project_name": "Capacity", "objective": "Measure throughput", "revision": 2}], "has_more": False})
        call = catalog.search_research.call_args.args
        self.assertEqual((call[0], call[1].subject, call[2], call[3]), (workspace_id, "alice", "throughput", 3))
        catalog.search_research.return_value = None
        self.assertEqual(client.get(route, headers=_headers("bob"), params={"q": "throughput"}).status_code, 404)
        self.assertEqual(client.get(route, headers=_headers(), params={"q": "  "}).status_code, 422)

    def test_catalog_uses_workspace_authorization_and_limits_literal_matches(self):
        from contextlib import nullcontext
        catalog = PostgresReportCatalog(Mock())
        cursor = Mock()
        workspace, actor = uuid4(), uuid4()
        caller = Mock()
        catalog._authorized = Mock(return_value=nullcontext((cursor, actor)))
        now = datetime.now(timezone.utc)
        cursor.fetchall.return_value = [(uuid4(), uuid4(), "One", "Test 50%_done", 1, now),
                                        (uuid4(), uuid4(), "Two", "50%_done", 3, now)]
        results = catalog.search_research(workspace, caller, "50%_", 1)
        catalog._authorized.assert_called_once_with(workspace, caller)
        sql, params = cursor.execute.call_args.args
        self.assertIn("i.workspace_id = %s", sql)
        self.assertIn("strpos", sql)
        self.assertEqual(params, (workspace, "50%_", "50%_", 2))
        self.assertTrue(results.has_more)
        self.assertEqual([result.project_name for result in results.items], ["One"])
        cursor.reset_mock()
        catalog._authorized.return_value = nullcontext(None)
        self.assertIsNone(catalog.search_research(workspace, caller, "50%_", 1))
        cursor.execute.assert_not_called()

    def test_global_search_ranks_authorized_results_and_skips_revoked_workspaces(self):
        catalog = PostgresReportCatalog(Mock())
        scope_a, scope_b, revoked = [WorkspaceView(id=uuid4(), name=name, durable=True)
                                     for name in ("First", "Second", "Revoked")]
        catalog.workspaces = Mock(return_value=[(scope_a, "viewer"), (scope_b, "owner"), (revoked, "viewer")])
        first, second = [ResearchSearchHit(id=uuid4(), project_id=uuid4(), project_name=name, objective="Query", revision=1)
                         for name in ("One", "Two")]
        old = datetime(2025, 1, 1, tzinfo=timezone.utc)
        new = datetime(2026, 1, 1, tzinfo=timezone.utc)
        catalog._research_search_rows = Mock(side_effect=[[(old, first)], [(new, second)], None])
        client = TestClient(create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE), report_catalog=catalog))
        route = "/api/v1/research/search"
        self.assertEqual(client.get(route, params={"q": "query"}).status_code, 401)
        self.assertEqual(client.get(route, headers=_headers(), params={"q": " "}).status_code, 422)
        result = client.get(route, headers=_headers(), params={"q": "query", "limit": 1})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {"has_more": True, "items": [
            GlobalResearchSearchHit(**second.model_dump(), workspace_id=scope_b.id,
                                    workspace_name=scope_b.name).model_dump(mode="json"),
        ]})
        calls = catalog._research_search_rows.call_args_list
        self.assertEqual([(call.args[0], call.args[1].subject, call.args[2:]) for call in calls],
                         [(workspace.id, "alice", ("query", 2)) for workspace in (scope_a, scope_b, revoked)])


class TestOpenApiSnapshot(unittest.TestCase):
    def test_snapshot_matches_the_live_app(self):
        snapshot_path = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"
        self.assertTrue(snapshot_path.is_file(),
                        "docs/api/openapi.json is missing; generate it from create_app().openapi()")
        committed = json.loads(snapshot_path.read_text(encoding="utf-8"))
        live = create_app(Hs256Verifier(SECRET, ISSUER, AUDIENCE)).openapi()
        self.assertEqual(committed, live,
                         "docs/api/openapi.json drifted from the app; regenerate it")


if __name__ == "__main__":
    unittest.main()
