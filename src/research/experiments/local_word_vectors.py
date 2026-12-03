"""Offline document embeddings from an operator-supplied static word-vector model."""

from hashlib import sha256
import json
from math import hypot, isfinite
from pathlib import Path
import re
from struct import Struct, error as StructError

from ..kernel import fingerprint

MAX_MODEL_BYTES = 64 * 1024 * 1024
SEMANTIC_PROTOCOL_PREFIX = "opensearch-exact-cosine-v1:"
COMPACT_MAGIC = b"RWV1\n"
COMPACT_HEADER = Struct("<HI")
TOKEN_LENGTH = Struct("<H")


class NoVectorSignal(ValueError):
    """The frozen vocabulary does not cover this input."""


class LocalWordVectors:
    local_only = True
    test_double = False

    def __init__(self, model_bytes: bytes, expected_sha256: str):
        actual = sha256(model_bytes).hexdigest()
        if len(model_bytes) > MAX_MODEL_BYTES or actual != expected_sha256:
            raise ValueError("The local word-vector model does not match its configured digest.")
        self._compact = model_bytes if model_bytes.startswith(COMPACT_MAGIC) else None
        if self._compact is not None:
            self._load_compact()
        else:
            self._load_json(model_bytes)
        self.profile_id = SEMANTIC_PROTOCOL_PREFIX + fingerprint([actual, self.dimension, "mean-word-vector-v1"])
        self.model_version = "static-token-mean-v1"
        self.route_fingerprint = self.profile_id.removeprefix(SEMANTIC_PROTOCOL_PREFIX)

    def _load_json(self, model_bytes):
        model = json.loads(model_bytes)
        if not isinstance(model, dict) or set(model) != {"dimension", "tokens"}:
            raise ValueError("The local word-vector model has an unsupported format.")
        self.dimension = model["dimension"]
        if type(self.dimension) is not int or not 2 <= self.dimension <= 4096:
            raise ValueError("The local word-vector dimension is invalid.")
        self._tokens = model["tokens"]
        if not isinstance(self._tokens, dict) or not self._tokens:
            raise ValueError("The model must include a vocabulary.")
        for token, vector in self._tokens.items():
            if (re.fullmatch(r"\w+", token) is None or token != token.casefold()
                    or not isinstance(vector, list) or len(vector) != self.dimension or not any(vector)
                    or any(type(value) not in (int, float) or not isfinite(value) or abs(value) > 1e6
                           for value in vector)):
                raise ValueError("The local word-vector model has an invalid token vector.")

    def _load_compact(self):
        payload = self._compact
        try:
            self.dimension, count = COMPACT_HEADER.unpack_from(payload, len(COMPACT_MAGIC))
            if not 2 <= self.dimension <= 4096 or not 0 < count <= 100000:
                raise ValueError("The compact model dimension or vocabulary count is invalid.")
            self._vector = Struct(f"<{self.dimension}h")
            cursor = len(COMPACT_MAGIC) + COMPACT_HEADER.size
            self._tokens = {}
            for _ in range(count):
                length, = TOKEN_LENGTH.unpack_from(payload, cursor)
                cursor += TOKEN_LENGTH.size
                token = payload[cursor:cursor + length].decode("utf-8")
                cursor += length
                end = cursor + self._vector.size
                if (not length or end > len(payload) or token in self._tokens
                        or re.fullmatch(r"\w+", token) is None or token != token.casefold()
                        or not any(memoryview(payload)[cursor:end])):
                    raise ValueError("The compact local model has an invalid token vector.")
                self._tokens[token] = cursor
                cursor = end
            if cursor != len(payload):
                raise ValueError("The compact local model has unexpected trailing bytes.")
        except (StructError, UnicodeDecodeError) as error:
            raise ValueError("The compact local model is truncated or corrupt.") from error

    def embed_many(self, texts):
        output = []
        for text in texts:
            total = [0.0] * self.dimension
            for term in re.findall(r"\w+", text.casefold()):
                if (vector := self._tokens.get(term)) is not None:
                    if self._compact is not None:
                        vector = self._vector.unpack_from(self._compact, vector)
                    for index, value in enumerate(vector):
                        total[index] += value
            norm = hypot(*total)
            if not norm:
                raise NoVectorSignal("The local model could not embed an input with its frozen vocabulary.")
            output.append([value / norm for value in total])
        return output


def load_local_word_vectors(environment):
    path = environment.get("RECURSION_LOCAL_RETRIEVAL_MODEL", "").strip()
    digest = environment.get("RECURSION_LOCAL_RETRIEVAL_SHA256", "").strip()
    if not path and not digest:
        return None
    if not path or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("Configure both the local retrieval model path and its SHA-256 digest.")
    with Path(path).open("rb") as stream:
        return LocalWordVectors(stream.read(MAX_MODEL_BYTES + 1), digest)
