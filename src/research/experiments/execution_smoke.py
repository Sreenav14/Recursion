"""Run the two registered BM25 configurations without evaluator data."""

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from ..kernel.fingerprint import fingerprint
from .opensearch import BM25_CONFIGS, OpenSearchError, OpenSearchOperator


def collect_rankings(operator: OpenSearchOperator, public_inputs: dict) -> dict:
    if set(public_inputs) != {"documents", "questions"}:
        raise ValueError("execution input must contain only documents and questions")
    version = operator.version()
    return {
        "opensearch_version": version,
        "inputs_sha256": fingerprint(public_inputs),
        "runs": [
            {"config": asdict(config), "rankings": operator.rank(
                public_inputs["documents"], public_inputs["questions"], config, limit=10,
            )}
            for config in BM25_CONFIGS
        ],
    }


def main(input_path: Path) -> None:
    try:
        operator = OpenSearchOperator(
            os.environ.get("RECURSION_OPENSEARCH_URL", ""),
            os.environ.get("RECURSION_OPENSEARCH_USERNAME", ""),
            os.environ.get("RECURSION_OPENSEARCH_BENCHMARK_PASSWORD", ""),
            ca_file=os.environ.get("RECURSION_OPENSEARCH_CA_FILE"),
        )
        public_inputs = json.loads(input_path.read_text(encoding="utf-8"))
        print(json.dumps(collect_rankings(operator, public_inputs), sort_keys=True))
    except (OSError, ValueError, OpenSearchError) as error:
        for message in (str(error), *getattr(error, "__notes__", [])):
            print(message, file=sys.stderr)
        raise SystemExit(1) from None
