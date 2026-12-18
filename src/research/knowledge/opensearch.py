"""OpenSearch projection for frozen project knowledge."""

import json
from contextlib import suppress
from itertools import islice
from uuid import UUID

from ..experiments.opensearch import OpenSearchError, OpenSearchOperator
from ..kernel.fingerprint import fingerprint
from ..kernel.scope import Scope
from .embeddings import EmbeddingError
from .ingestion import CHUNKER_VERSION, DEFAULT_CHUNK_OVERLAP, DEFAULT_CHUNK_SIZE, chunk_spans, normalize_text
from .retrieval import reciprocal_rank_scores

MAPPING_VERSION = "knowledge-knn-v1"
SOURCE_FIELDS = ("chunk_id", "source_id", "source_version_id", "source_name", "excerpt")


class OpenSearchKnowledgeIndex:
    def __init__(self, operator: OpenSearchOperator, embedder=None, *, fresh_knowledge_workspace=None, fresh_knowledge_workspaces=()):
        self._fresh_knowledge_workspaces = frozenset(fresh_knowledge_workspaces) | (
            {fresh_knowledge_workspace} if fresh_knowledge_workspace is not None else set()
        )
        self._operator = operator
        self._embedder = embedder
        self.settings = {
            "mapping_version": MAPPING_VERSION if embedder is not None else "knowledge-bm25-v1",
            "embedding_model": getattr(embedder, "model_version", None),
            "embedding_dimension": getattr(embedder, "dimension", None),
            "embedding_route_sha256": getattr(embedder, "route_fingerprint", None),
            "chunker": CHUNKER_VERSION,
            "chunk_size": DEFAULT_CHUNK_SIZE,
            "chunk_overlap": DEFAULT_CHUNK_OVERLAP,
        }

    @property
    def retrieval_modes(self):
        return ("bm25", "vector", "hybrid") if self._embedder is not None else ("bm25",)

    @property
    def local_embedding(self):
        return getattr(self._embedder, "local_only", False) is True

    def _namespace(self, scope: Scope) -> str:
        return "ar-project-v1" if scope.workspace_id in self._fresh_knowledge_workspaces else "ar"

    def index_path(self, scope: Scope, build_id: UUID) -> str:
        return f"/{self._namespace(scope)}-knowledge-{scope.workspace_id.hex}-{scope.project_id.hex}-{build_id.hex}"

    def _findings_path(self, scope: Scope) -> str:
        return f"/{self._namespace(scope)}-memory-{scope.workspace_id.hex}-{scope.project_id.hex}"

    def publish_finding(self, scope, finding, revision, document):
        index = self._findings_path(scope)
        try:
            self._operator._request("GET", index)
        except OpenSearchError as error:
            if error.status != 404:
                raise
            try:
                self._operator._request("PUT", index, {
                    "settings": {"number_of_shards": 1, "number_of_replicas": 0},
                    "mappings": {"dynamic": "strict", "properties": {
                        **{field: {"type": "keyword"} for field in ("campaign_id", "finding_id", "kind", "status")},
                        "title": {"type": "text"}, "body": {"type": "text"},
                    }},
                })
            except OpenSearchError as already_created:
                if already_created.status != 400:
                    raise
                self._operator._request("GET", index)
        try:
            self._operator._request("PUT", f"{index}/_doc/{finding}?version={revision}&version_type=external"
                                    "&refresh=wait_for", document)
        except OpenSearchError as error:
            if error.status != 409:
                raise
            current = self._operator._request("GET", f"{index}/_doc/{finding}")
            version = current.get("_version")
            if type(version) is int and (
                version > revision or (version == revision and current.get("_source") == document)
            ):
                return
            raise OpenSearchError("Finding projection revision conflicts with stored content.", status=409) from None

    def search_findings(self, scope, query, limit):
        index = self._findings_path(scope)
        try:
            response = self._operator._request("POST", f"{index}/_search?allow_partial_search_results=false", {
                "size": limit, "_source": ["campaign_id", "finding_id", "title", "body", "kind"],
                "query": {"bool": {"must": {"multi_match": {"query": query, "fields": ["title^2", "body"]}},
                                   "filter": {"term": {"status": "active"}}}},
            })
        except OpenSearchError as error:
            if error.status == 404:
                return []
            raise
        if response.get("timed_out") or response.get("_shards", {}).get("failed"):
            raise OpenSearchError("OpenSearch returned an incomplete findings response.")
        return [row["_source"] for row in response["hits"]["hits"]]

    def build_sha256(self, corpus_id: UUID, manifest_sha256: str) -> str:
        return fingerprint([str(corpus_id), manifest_sha256, self.settings])

    def check_ready(self) -> None:
        self._operator.version()

    def build(self, scope: Scope, build_id: UUID, documents, *, embed_many=None) -> int:
        """Index a new generation. The caller publishes it after a complete refresh."""
        index = self.index_path(scope, build_id)
        vector_field = {} if self._embedder is None else {"vector": {
            "type": "knn_vector", "dimension": self._embedder.dimension,
            "method": {"name": "hnsw", "engine": "lucene", "space_type": "cosinesimil"},
        }}
        try:
            created = self._operator._request("PUT", index, {
                "settings": {"index": {"knn": self._embedder is not None, "number_of_shards": 1, "number_of_replicas": 0}},
                "mappings": {
                    "dynamic": "strict",
                    "properties": {
                        **{field: {"type": "keyword"} for field in SOURCE_FIELDS if field != "excerpt"},
                        "excerpt": {"type": "text"},
                        **vector_field,
                    },
                },
            })
            if created.get("acknowledged") is not True:
                raise OpenSearchError("OpenSearch did not acknowledge the knowledge index.")
            chunks = self._chunks(documents)
            count = 0
            while batch := list(islice(chunks, 32)):
                vectors = [None] * len(batch)
                if self._embedder is not None:
                    embed = embed_many or self._embedder.embed_many
                    vectors = embed([chunk["excerpt"] for chunk in batch])
                lines = []
                for chunk, vector in zip(batch, vectors, strict=True):
                    lines.append(json.dumps({"index": {"_id": chunk["chunk_id"]}}))
                    lines.append(json.dumps(chunk if vector is None else {**chunk, "vector": vector}, allow_nan=False))
                response = self._operator._request(
                    "POST", f"{index}/_bulk", ("\n".join(lines) + "\n").encode(),
                )
                items = response.get("items")
                if (response.get("errors") is not False or not isinstance(items, list)
                        or len(items) != len(batch)):
                    raise OpenSearchError("OpenSearch did not index every knowledge chunk.")
                for item, chunk in zip(items, batch, strict=True):
                    result = item.get("index") if isinstance(item, dict) else None
                    if (not isinstance(result, dict) or result.get("_id") != chunk["chunk_id"]
                            or result.get("status") not in (200, 201) or "error" in result):
                        raise OpenSearchError("OpenSearch returned an invalid knowledge bulk item.")
                count += len(batch)
            refreshed = self._operator._request("POST", f"{index}/_refresh")
            if refreshed.get("_shards", {}).get("failed") != 0:
                raise OpenSearchError("OpenSearch could not refresh the knowledge index.")
            return count
        except Exception:
            self.discard(scope, build_id)
            raise

    def discard(self, scope: Scope, build_id: UUID) -> None:
        with suppress(OpenSearchError):
            self.remove_generation(scope, build_id)

    def remove_generation(self, scope: Scope, build_id: UUID) -> None:
        try:
            self._operator._request("DELETE", self.index_path(scope, build_id))
        except OpenSearchError as error:
            if error.status != 404:
                raise

    def search(self, scope: Scope, build_id: UUID, query: str, limit: int, *, embed=None, mode="vector") -> list[dict]:
        if mode not in self.retrieval_modes:
            raise EmbeddingError("The active knowledge generation supports BM25 only.")
        index = self.index_path(scope, build_id)
        window = min(100, max(20, limit * 2)) if mode == "hybrid" else limit
        lexical = self._search(index, {"match": {"excerpt": query}}, window) if mode != "vector" else []
        if mode == "bm25":
            return lexical
        vector = embed(query) if embed is not None else self._embedder.embed_many([query])[0]
        semantic = self._search(index, {"knn": {"vector": {"vector": vector, "k": window}}}, window)
        if mode == "vector":
            return semantic
        scores = reciprocal_rank_scores(([row["chunk_id"] for row in rows] for rows in (lexical, semantic)), 60)
        hits = {row["chunk_id"]: row for row in (*lexical, *semantic)}
        selected = sorted(scores, key=lambda ident: (-scores[ident], ident))[:limit]
        return [{**hits[ident], "score": scores[ident]} for ident in selected]

    def _search(self, index, query, limit):
        result = self._operator._request("POST", f"{index}/_search?allow_partial_search_results=false", {
            "_source": list(SOURCE_FIELDS), "size": limit,
            "query": query,
        })
        try:
            if result.get("timed_out") is not False or result["_shards"]["failed"]:
                raise ValueError("Incomplete search response.")
            return [
                {**{field: hit["_source"][field] for field in SOURCE_FIELDS}, "score": hit["_score"]}
                for hit in result["hits"]["hits"]
            ]
        except (KeyError, TypeError, ValueError):
            raise OpenSearchError("OpenSearch returned an incomplete knowledge search.") from None

    def search_source(self, scope, build_id, field, source_id):
        if field not in ("source_id", "source_version_id"):
            raise ValueError("Select a source or source version.")
        return self._search(self.index_path(scope, build_id), {"term": {field: str(source_id)}}, 1)

    @staticmethod
    def _chunks(documents):
        for source_id, version_id, name, text in documents:
            text = normalize_text(text)
            for start, end in chunk_spans(text):
                excerpt = text[start:end]
                yield {
                    "chunk_id": fingerprint([str(version_id), CHUNKER_VERSION, DEFAULT_CHUNK_SIZE,
                                             DEFAULT_CHUNK_OVERLAP, start, end, excerpt]),
                    "source_id": str(source_id), "source_version_id": str(version_id),
                    "source_name": name, "excerpt": excerpt,
                }
