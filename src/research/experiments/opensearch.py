"""OpenSearch BM25 operator for the public development benchmark."""

import json
import ssl
from base64 import b64encode
from dataclasses import dataclass
from http.client import HTTPException, HTTPSConnection
from math import isfinite
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

from .local_word_vectors import NoVectorSignal

OPERATOR_VERSION = "opensearch-bm25-smoke-v1"
INDEX_PREFIX = "/ar-cand-smoke-"
CAMPAIGN_INDEX_PREFIX = "/ar-cand-campaign-"
DEVELOPMENT_INDEX_PREFIX = "/ar-cand-development-"
MAX_EXACT_VECTOR_CHUNKS = 10000
MAX_EXACT_VECTOR_QUERIES = 1000


def _require_owned_index(index: str, prefix: str = INDEX_PREFIX) -> None:
    """This operator may only ever touch its own candidate index family."""
    if not index.startswith(prefix):
        raise OpenSearchError(f"refusing to access an index outside {prefix}*")


class OpenSearchError(RuntimeError):
    """A failed or invalid OpenSearch operation."""

    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


class OpenSearchTransportError(OpenSearchError):
    """The verified endpoint could not complete a transport operation."""


class SearchQueryUnavailable(OpenSearchError):
    """A single query failed operationally and produced no ranking."""


@dataclass(frozen=True)
class BM25Config:
    b: float
    k1: float = 1.2
    analyzer: str = "standard"
    shards: int = 1

    def __post_init__(self) -> None:
        if self.b not in (0.0, 0.75) or (self.k1, self.analyzer, self.shards) != (1.2, "standard", 1):
            raise ValueError("only the registered smoke benchmark configurations are supported")


BM25_CONFIGS = (BM25Config(b=0.0), BM25Config(b=0.75))


class OpenSearchOperator:
    def __init__(
        self, url: str, username: str, password: str, *, ca_file: str | None = None,
        development_review: bool = False, track_temporary_index=None, temporary_index_scope=None,
    ):
        endpoint = urlsplit(url)
        if (
            endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
            or endpoint.path not in ("", "/") or endpoint.query or endpoint.fragment
        ):
            raise ValueError("OpenSearch URL must be an HTTPS origin without credentials")
        if not username or ":" in username or not password:
            raise ValueError("set a valid OpenSearch username and password")
        self._host = endpoint.hostname
        self._port = endpoint.port
        self._tls = ssl.create_default_context(cafile=ca_file)
        self._authorization = "Basic " + b64encode(f"{username}:{password}".encode()).decode("ascii")
        self._chunk_index_prefix = DEVELOPMENT_INDEX_PREFIX if development_review else CAMPAIGN_INDEX_PREFIX
        if temporary_index_scope is not None:
            self._chunk_index_prefix += f"{temporary_index_scope.workspace_id.hex}-{temporary_index_scope.project_id.hex}-"
        self._track_temporary_index = track_temporary_index

    def _request(self, method: str, path: str, payload: dict | bytes | None = None) -> dict:
        headers = {"Authorization": self._authorization, "Accept": "application/json"}
        if isinstance(payload, bytes):
            body = payload
            headers["Content-Type"] = "application/x-ndjson"
        else:
            body = json.dumps(payload).encode() if payload is not None else None
            if body is not None:
                headers["Content-Type"] = "application/json"

        connection = HTTPSConnection(self._host, self._port, context=self._tls, timeout=15)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            if not 200 <= response.status < 300:
                raise OpenSearchError(f"{method} {path} returned HTTP {response.status}", status=response.status)
            result = json.loads(response.read())
        except (ssl.SSLError, ValueError) as error:
            raise OpenSearchError(f"{method} {path} failed: {error}") from error
        except (OSError, HTTPException) as error:
            raise OpenSearchTransportError(f"{method} {path} failed: {error}") from error
        finally:
            connection.close()
        if not isinstance(result, dict):
            raise OpenSearchError(f"{method} {path} did not return a JSON object")
        return result

    def version(self) -> str:
        version = self._request("GET", "/").get("version")
        if not isinstance(version, dict) or version.get("distribution") != "opensearch":
            raise OpenSearchError("endpoint did not identify itself as OpenSearch")
        number = version.get("number")
        if not isinstance(number, str) or not number:
            raise OpenSearchError("endpoint did not report an OpenSearch version")
        return number

    def rank(
        self, documents: dict[str, str], questions: dict[str, str], config: BM25Config, limit: int,
    ) -> dict[str, list[str]]:
        return self._rank(
            INDEX_PREFIX, ((doc_id, doc_id, content) for doc_id, content in sorted(documents.items())),
            questions, config.b, limit)

    def rank_chunks(self, chunks, questions, *, b: float, limit: int, query_times=None,
                    query_errors=None) -> dict[str, list[str]]:
        """Return the best-scoring chunk's parent for each distinct document."""
        return self._rank(self._chunk_index_prefix, chunks, questions, b, limit, collapse=True,
                          query_times=query_times, query_errors=query_errors)

    def rank_semantic_chunks(self, chunks, questions, *, b, limit, embedding, rrf_k=None, query_times=None,
                             query_errors=None):
        """Score all chunks with the pinned vector profile before document-level fusion."""
        from itertools import islice

        records = list(islice(chunks, MAX_EXACT_VECTOR_CHUNKS + 1))
        if not records or len(records) > MAX_EXACT_VECTOR_CHUNKS or len(questions) > MAX_EXACT_VECTOR_QUERIES:
            raise ValueError("The semantic candidate exceeds the exact-search input limits.")
        return self._rank(self._chunk_index_prefix, records, questions, b, limit, collapse=True,
                          embedding=embedding, rrf_k=rrf_k, query_times=query_times, query_errors=query_errors)

    def _rank(self, prefix, records, questions, b, limit, *, collapse=False, embedding=None, rrf_k=None,
              query_times=None, query_errors=None):
        from itertools import islice

        index = prefix + uuid4().hex
        tracker = getattr(self, "_track_temporary_index", None)
        if tracker is not None:
            tracker(index.removeprefix("/"), "opening")
        created = self._request("PUT", index, {
            "settings": {
                "number_of_shards": 1,
                "number_of_replicas": 0,
                "similarity": {"smoke_bm25": {"type": "BM25", "k1": 1.2, "b": b}},
            },
            "mappings": {"dynamic": "strict", "properties": {
                "document_id": {"type": "keyword"},
                "text": {"type": "text", "analyzer": "standard", "similarity": "smoke_bm25"},
                **({"vector": {"type": "knn_vector", "dimension": embedding.dimension}} if embedding else {}),
            }},
        })
        if created.get("acknowledged") is not True:
            raise OpenSearchError(f"creation of {index} was not acknowledged")

        operation_error = None
        try:
            records = iter(records)
            while batch := list(islice(records, 32 if embedding else 500)):
                lines = []
                vectors = (_vectors(embedding, [item[2] for item in batch]) if embedding else [None] * len(batch))
                for (record_id, doc_id, content), vector in zip(batch, vectors, strict=True):
                    lines.append(json.dumps({"index": {"_id": record_id}}))
                    entry = {"document_id": doc_id, "text": content}
                    if vector is not None:
                        entry["vector"] = vector
                    lines.append(json.dumps(entry, allow_nan=False))
                bulk = self._request("POST", f"{index}/_bulk?refresh=true", ("\n".join(lines) + "\n").encode())
                items = bulk.get("items")
                if bulk.get("errors") is not False or not isinstance(items, list) or len(items) != len(batch):
                    raise OpenSearchError(f"bulk indexing did not complete for {index}")

            rankings = {}
            for qid, query in questions.items():
                started = perf_counter() if query_times is not None else 0
                try:
                    rankings[qid] = self._rank_query(index, query, limit, collapse, embedding, rrf_k)
                except (SearchQueryUnavailable, NoVectorSignal) as error:
                    if query_errors is None:
                        raise
                    query_errors[qid] = "no_vector_signal" if isinstance(error, NoVectorSignal) else "query_unavailable"
                    rankings[qid] = []
                if query_times is not None:
                    query_times[qid] = (perf_counter() - started) * 1000
            return rankings
        except BaseException as error:
            operation_error = error
            raise
        finally:
            try:
                if self._request("DELETE", index).get("acknowledged") is not True:
                    raise OpenSearchError(f"deletion of {index} was not acknowledged")
                if tracker is not None:
                    tracker(index.removeprefix("/"), "removed")
            except OpenSearchError as cleanup_error:
                if operation_error is None:
                    raise
                operation_error.add_note(f"Temporary index cleanup failed: {cleanup_error}")

    def _rank_query(self, index, query, limit, collapse, embedding, rrf_k):
        if embedding is None:
            return self._search(index, query, limit, collapse=collapse)
        window = min(100, max(20, limit * 2)) if rrf_k is not None else limit
        vector = _vectors(embedding, [query])[0]
        semantic = self._search(index, query, window, collapse=True, vector=vector)
        if rrf_k is None:
            return semantic
        lexical = self._search(index, query, window, collapse=True)
        fused = {}
        for order in (lexical, semantic):
            for position, document_id in enumerate(order, 1):
                fused[document_id] = fused.get(document_id, 0) + 1 / (rrf_k + position)
        return sorted(fused, key=lambda document_id: (-fused[document_id], document_id))[:limit]

    def _search(self, index: str, query: str, limit: int, *, collapse: bool = False, vector=None) -> list[str]:
        _require_owned_index(index, self._chunk_index_prefix if collapse else INDEX_PREFIX)
        search_query = {"match": {"text": query}} if vector is None else {"script_score": {
            "query": {"match_all": {}},
            "script": {"lang": "knn", "source": "knn_score",
                       "params": {"field": "vector", "query_value": vector, "space_type": "cosinesimil"}},
        }}
        try:
            result = self._request("POST", f"{index}/_search?allow_partial_search_results=false", {
                "query": search_query,
                "sort": ["_score", {"document_id": "asc"}],
                "_source": False,
                "size": limit,
                **({"collapse": {"field": "document_id"}, "docvalue_fields": ["document_id"]} if collapse else {}),
            })
        except OpenSearchError as error:
            if isinstance(error, OpenSearchTransportError) or error.status in (408, 429, 502, 503, 504):
                raise SearchQueryUnavailable("OpenSearch query unavailable.") from error
            raise
        try:
            if result["timed_out"] is not False or result["_shards"]["failed"] != 0:
                raise SearchQueryUnavailable(f"search did not complete for {index}")
            hits = result["hits"]["hits"]
            identifiers = [hit["fields"]["document_id"][0] if collapse else hit["_id"] for hit in hits]
            if any(not isinstance(ident, str) for ident in identifiers) or len(set(identifiers)) != len(identifiers):
                raise ValueError("Invalid document IDs in ranked results.")
            return identifiers
        except (IndexError, KeyError, TypeError, ValueError) as error:
            raise OpenSearchError(f"invalid search response for {index}") from error


def _vectors(embedding, texts):
    vectors = embedding.embed_many(texts)
    if len(vectors) != len(texts) or any(
        len(vector) != embedding.dimension or not any(vector)
        or any(not isfinite(value) or abs(value) > 3.4e38 for value in vector)
        for vector in vectors
    ):
        raise ValueError("The selected embedding profile returned invalid vectors.")
    return vectors

