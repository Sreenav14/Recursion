"""Deterministic local embeddings behind a replaceable interface.

The default embedder is hash-based: no external calls, no dependencies,
stable across processes and runs. It is a TEST DOUBLE, labelled as such
(``test_double = True``): fine for tests and fixtures, but
vector/hybrid retrieval over a real corpus refuses it
(see retrieval.search_knowledge). A real provider only has to implement
the same ``embed`` method, carry its own ``model_version``, and leave
``test_double`` False.
"""

import hashlib
import math
import re
from typing import Protocol
from urllib.parse import urlsplit

from ..kernel.fingerprint import fingerprint

EMBEDDING_MODEL = "hash-embedding-v1"
DIMENSION = 64
SEMANTIC_EMBEDDING_DIMENSION = 1536


def _terms(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


class Embedder(Protocol):
    model_version: str
    dimension: int
    test_double: bool

    def embed(self, text: str) -> tuple[float, ...]:
        ...


def require_semantic_dimension(embedder: Embedder) -> None:
    if not embedder.test_double and embedder.dimension != SEMANTIC_EMBEDDING_DIMENSION:
        raise ValueError(f"Semantic retrieval requires {SEMANTIC_EMBEDDING_DIMENSION}-dimensional embeddings.")


class EmbeddingError(RuntimeError):
    """The configured provider could not supply usable vectors."""


class UnexpectedEmbeddingCharge(EmbeddingError):
    """A zero-cost embedding route returned positive charge evidence."""


class EmbeddingRateLimit(EmbeddingError):
    def __init__(self, error):
        super().__init__("The hosted provider declined the embedding request.")
        self.retry_after_seconds = error.retry_after_seconds
        self.cooldown_until = error.cooldown_until


class LiteLLMEmbedder:
    dimension = SEMANTIC_EMBEDDING_DIMENSION
    test_double = False

    def __init__(self, model: str, *, api_base: str | None = None, api_key: str | None = None,
                 response_model: str | None = None, request=None):
        if not model or "/" not in model or any(character.isspace() for character in model):
            raise ValueError("Set an explicit LiteLLM provider/model for semantic embeddings.")
        if api_base:
            url = urlsplit(api_base)
            if (url.scheme != "https" or not url.hostname or url.username is not None
                    or url.query or url.fragment):
                raise ValueError("Use an HTTPS embedding endpoint without credentials or query parameters.")
        self.model_version = model
        self.response_model = response_model
        self.route_fingerprint = (fingerprint([model, api_base, response_model, self.dimension, "raw-vector-v1"])
                                  if response_model else fingerprint([model, api_base]))
        self._options = {"api_base": api_base} if api_base else {}
        if api_key:
            self._options["api_key"] = api_key
        self._request = request

    def embed(self, text: str) -> tuple[float, ...]:
        return self.embed_many([text])[0]

    def embed_many(self, texts: list[str]) -> list[tuple[float, ...]]:
        return self.embed_with_usage(texts)[0]

    def embed_with_usage(self, texts: list[str]) -> tuple[list[tuple[float, ...]], int | None]:
        try:
            request = self._request
            if request is None:
                from litellm import embedding

                request = embedding
            try:
                response = request(
                    model=self.model_version, input=texts, dimensions=self.dimension,
                    drop_params=True, timeout=20, num_retries=0, caching=False, **self._options,
                )
            except Exception as error:
                from ..intelligence.gateway_errors import ProviderRateLimit
                from ..intelligence.litellm_adapter import _map_completion_error

                mapped = _map_completion_error(error)
                if isinstance(mapped, ProviderRateLimit):
                    raise EmbeddingRateLimit(mapped) from None
                raise
            if self.response_model is not None:
                sdk_cost = (getattr(response, "_hidden_params", None) or {}).get("response_cost")
                if isinstance(sdk_cost, (int, float)) and sdk_cost > 0:
                    raise UnexpectedEmbeddingCharge("The embedding response reported a positive cost.")
                if getattr(response, "model", None) != self.response_model:
                    raise ValueError("The embedding response used another model.")
            vectors = {}
            for item in response.data:
                index = item["index"]
                vector = item["embedding"]
                if (type(index) is not int or not 0 <= index < len(texts) or index in vectors
                        or len(vector) != self.dimension
                        or any(type(value) not in (int, float) or not math.isfinite(value)
                               or abs(value) > 3.4e38 for value in vector)
                        or not any(vector)):
                    raise ValueError("Invalid embedding response.")
                vectors[index] = tuple(float(value) for value in vector)
            usage = getattr(response, "usage", None)
            tokens = usage.get("prompt_tokens") if isinstance(usage, dict) else getattr(usage, "prompt_tokens", None)
            return [vectors[index] for index in range(len(texts))], (
                tokens if type(tokens) is int and 0 <= tokens <= 10**12 else None
            )
        except (EmbeddingRateLimit, UnexpectedEmbeddingCharge):
            raise
        except Exception:
            raise EmbeddingError("The configured provider did not supply valid 1536-dimensional embeddings.") from None


class HashEmbedder:
    """Signed feature-hashing embedding, L2-normalized.

    TEST DOUBLE — deterministic and dependency-free, for tests and
    fixtures. Not a semantic embedding model; retrieval enforces that
    distinction for real corpora."""

    model_version = EMBEDDING_MODEL
    dimension = DIMENSION
    test_double = True

    def embed(self, text: str) -> tuple[float, ...]:
        vector = [0.0] * self.dimension
        for term in _terms(text):
            digest = hashlib.sha256(f"{self.model_version}:{term}".encode()).digest()
            slot = int.from_bytes(digest[:4]) % self.dimension
            vector[slot] += 1.0 if digest[4] % 2 == 0 else -1.0
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            return tuple(vector)
        return tuple(value / norm for value in vector)


def cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    if len(left) != len(right):
        raise ValueError("embedding dimensions must match")
    return sum(a * b for a, b in zip(left, right))


def embedding_fingerprint(embedder: Embedder, text: str) -> str:
    canonical = ",".join(repr(value) for value in embedder.embed(text))
    return hashlib.sha256(f"{embedder.model_version}:{canonical}".encode()).hexdigest()
