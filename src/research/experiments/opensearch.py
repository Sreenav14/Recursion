"""OpenSearch BM25 operator for the public development benchmark."""

import json
import ssl
from base64 import b64encode
from dataclasses import dataclass
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlsplit
from uuid import uuid4

OPERATOR_VERSION = "opensearch-bm25-smoke-v1"
INDEX_PREFIX = "/ar-cand-smoke-"
CAMPAIGN_INDEX_PREFIX = "/ar-cand-campaign-"


def _require_owned_index(index: str, prefix: str = INDEX_PREFIX) -> None:
    """This operator may only ever touch its own candidate index family."""
    if not index.startswith(prefix):
        raise OpenSearchError(f"refusing to access an index outside {prefix}*")


class OpenSearchError(RuntimeError):
    """A failed or invalid OpenSearch operation."""

    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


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
        except (OSError, HTTPException, ValueError) as error:
            raise OpenSearchError(f"{method} {path} failed: {error}") from error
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

    def rank_chunks(self, chunks, questions, *, b: float, limit: int) -> dict[str, list[str]]:
        """Return the best-scoring chunk's parent for each distinct document."""
        return self._rank(CAMPAIGN_INDEX_PREFIX, chunks, questions, b, limit, collapse=True)

    def _rank(self, prefix, records, questions, b, limit, *, collapse=False):
        from itertools import islice

        index = prefix + uuid4().hex
        created = self._request("PUT", index, {
            "settings": {
                "number_of_shards": 1,
                "number_of_replicas": 0,
                "similarity": {"smoke_bm25": {"type": "BM25", "k1": 1.2, "b": b}},
            },
            "mappings": {"dynamic": "strict", "properties": {
                "document_id": {"type": "keyword"},
                "text": {"type": "text", "analyzer": "standard", "similarity": "smoke_bm25"},
            }},
        })
        if created.get("acknowledged") is not True:
            raise OpenSearchError(f"creation of {index} was not acknowledged")

        operation_error = None
        try:
            records = iter(records)
            while batch := list(islice(records, 500)):
                lines = []
                for record_id, doc_id, content in batch:
                    lines.append(json.dumps({"index": {"_id": record_id}}))
                    lines.append(json.dumps({"document_id": doc_id, "text": content}))
                bulk = self._request("POST", f"{index}/_bulk?refresh=true", ("\n".join(lines) + "\n").encode())
                items = bulk.get("items")
                if bulk.get("errors") is not False or not isinstance(items, list) or len(items) != len(batch):
                    raise OpenSearchError(f"bulk indexing did not complete for {index}")

            return {qid: self._search(index, query, limit, collapse=collapse) for qid, query in questions.items()}
        except BaseException as error:
            operation_error = error
            raise
        finally:
            try:
                if self._request("DELETE", index).get("acknowledged") is not True:
                    raise OpenSearchError(f"deletion of {index} was not acknowledged")
            except OpenSearchError as cleanup_error:
                if operation_error is None:
                    raise
                operation_error.add_note(f"Temporary index cleanup failed: {cleanup_error}")

    def _search(self, index: str, query: str, limit: int, *, collapse: bool = False) -> list[str]:
        _require_owned_index(index, CAMPAIGN_INDEX_PREFIX if collapse else INDEX_PREFIX)
        result = self._request("POST", f"{index}/_search?allow_partial_search_results=false", {
            "query": {"match": {"text": query}},
            "sort": ["_score", {"document_id": "asc"}],
            "_source": False,
            "size": limit,
            **({"collapse": {"field": "document_id"}, "docvalue_fields": ["document_id"]} if collapse else {}),
        })
        try:
            if result["timed_out"] is not False or result["_shards"]["failed"] != 0:
                raise OpenSearchError(f"search did not complete for {index}")
            hits = result["hits"]["hits"]
            return [hit["fields"]["document_id"][0] if collapse else hit["_id"] for hit in hits]
        except (IndexError, KeyError, TypeError) as error:
            raise OpenSearchError(f"invalid search response for {index}") from error

