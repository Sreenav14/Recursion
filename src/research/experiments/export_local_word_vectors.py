"""Export the learned WordPiece token layer from a pinned MiniLM checkpoint."""

import argparse
from hashlib import file_digest, sha256
import json
from math import isfinite
from pathlib import Path
import re
from struct import Struct, unpack

from .local_word_vectors import COMPACT_HEADER, COMPACT_MAGIC, MAX_MODEL_BYTES, TOKEN_LENGTH

_WEIGHTS = "embeddings.word_embeddings.weight"


def export_word_vectors(checkpoint: Path, vocab: Path, destination: Path, *,
                        checkpoint_sha256: str, vocab_sha256: str) -> str:
    with checkpoint.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != checkpoint_sha256:
            raise ValueError("The checkpoint SHA-256 does not match.")
        source.seek(0)
        header_size = unpack("<Q", source.read(8))[0]
        if not 0 < header_size <= 1024 * 1024:
            raise ValueError("The checkpoint header is invalid.")
        tensor = json.loads(source.read(header_size))[_WEIGHTS]
        rows, dimension = tensor["shape"]
        start, end = tensor["data_offsets"]
        if (tensor["dtype"] != "F32" or not 0 < rows <= 100000 or not 2 <= dimension <= 4096
                or start < 0 or end - start != rows * dimension * 4
                or 8 + header_size + end > checkpoint.stat().st_size):
            raise ValueError("The learned token tensor has an unsupported shape or type.")
        with vocab.open("rb") as words_file:
            vocab_bytes = words_file.read(8 * 1024 * 1024 + 1)
        if len(vocab_bytes) > 8 * 1024 * 1024:
            raise ValueError("The vocabulary exceeds the supported size.")
        if sha256(vocab_bytes).hexdigest() != vocab_sha256:
            raise ValueError("The vocabulary SHA-256 does not match.")
        words = vocab_bytes.decode("utf-8").splitlines()
        if len(words) != rows or len(set(words)) != rows:
            raise ValueError("The vocabulary does not match the checkpoint rows.")
        input_vector = Struct(f"<{dimension}f")
        output_vector = Struct(f"<{dimension}h")
        entries = bytearray()
        count = 0
        source.seek(8 + header_size + start)
        for word in words:
            vector = input_vector.unpack(source.read(input_vector.size))
            if re.fullmatch(r"\w+", word) is None or word != word.casefold():
                continue
            if any(not isfinite(value) or abs(value) >= 32 for value in vector):
                raise ValueError("The learned tensor contains a value outside the compact format range.")
            quantized = [round(value * 1000) for value in vector]
            if not any(quantized):
                continue
            encoded = word.encode("utf-8")
            if (len(encoded) > 65535 or len(entries) + len(encoded) + output_vector.size + TOKEN_LENGTH.size
                    + len(COMPACT_MAGIC) + COMPACT_HEADER.size > MAX_MODEL_BYTES):
                raise ValueError("The export exceeds the supported compact model size.")
            entries.extend(TOKEN_LENGTH.pack(len(encoded)))
            entries.extend(encoded)
            entries.extend(output_vector.pack(*quantized))
            count += 1
    if not count:
        raise ValueError("There were no usable whole-word token vectors.")
    payload = COMPACT_MAGIC + COMPACT_HEADER.pack(dimension, count) + entries
    with destination.open("xb") as output:
        output.write(payload)
    return sha256(payload).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("vocab", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--checkpoint-sha256", required=True)
    parser.add_argument("--vocab-sha256", required=True)
    args = parser.parse_args()
    print(export_word_vectors(args.checkpoint, args.vocab, args.destination,
                              checkpoint_sha256=args.checkpoint_sha256, vocab_sha256=args.vocab_sha256))


if __name__ == "__main__":
    main()
