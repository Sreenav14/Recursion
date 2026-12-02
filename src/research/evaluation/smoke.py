"""Run the fixed public benchmark and build its reproducibility report."""

import json
import time
from dataclasses import asdict
from importlib.resources import files
from pathlib import Path

from ..experiments.opensearch import BM25_CONFIGS
from ..experiments.opensearch import OPERATOR_VERSION as OPENSEARCH_OPERATOR_VERSION
from ..experiments.retrieval import OPERATOR_VERSION, LexicalOperator, RetrievalConfig
from ..kernel.fingerprint import fingerprint
from .metrics import CUTOFF, PROTOCOL_VERSION, score_rankings


def load_synthetic_fixture() -> dict:
    checkout = Path(__file__).resolve().parents[3] / "benchmarks/synthetic/recursion_benchmarks/smoke_fixture.json"
    if checkout.is_file():
        return json.loads(checkout.read_text(encoding="utf-8"))
    return json.loads(files("recursion_benchmarks").joinpath("smoke_fixture.json").read_text(encoding="utf-8"))


def run_smoke(measure: bool = False) -> dict:
    fixture = load_synthetic_fixture()
    runs = []
    timings = {}
    for name, config in zip(("baseline", "candidate"), (RetrievalConfig(False), RetrievalConfig(True)), strict=True):
        operator = LexicalOperator(fixture["documents"], config)
        started = time.perf_counter()
        rankings = {qid: operator.retrieve(query, limit=CUTOFF) for qid, query in fixture["questions"].items()}
        timings[name] = {
            "operator_version": OPERATOR_VERSION,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
            "searches": len(fixture["questions"]),
            "documents_indexed": len(fixture["documents"]),
        }
        runs.append((asdict(config), rankings))
    report = _build_report(fixture, {"operator_version": OPERATOR_VERSION}, runs)
    if measure:
        report = {**report, "measurements": {"policy": "local_monotonic_clock", "runs": timings}}
    return report


def evaluate_opensearch_smoke(payload: object, measure: bool = False) -> dict:
    fixture = load_synthetic_fixture()
    if not isinstance(payload, dict) or set(payload) != {"opensearch_version", "inputs_sha256", "runs"}:
        raise ValueError("invalid OpenSearch rankings envelope")
    version = payload["opensearch_version"]
    if not isinstance(version, str) or not version or len(version) > 64:
        raise ValueError("invalid OpenSearch version")
    public_inputs = {key: fixture[key] for key in ("documents", "questions")}
    if payload["inputs_sha256"] != fingerprint(public_inputs):
        raise ValueError("execution inputs do not match the frozen evaluator fixture")

    submitted = payload["runs"]
    if not isinstance(submitted, list) or len(submitted) != len(BM25_CONFIGS):
        raise ValueError("expected the baseline and candidate rankings")
    runs = []
    for run, config in zip(submitted, BM25_CONFIGS, strict=True):
        expected = asdict(config)
        if not isinstance(run, dict) or set(run) != {"config", "rankings"} or run["config"] != expected:
            raise ValueError("unexpected retrieval configuration or run fields")
        rankings = run["rankings"]
        if not isinstance(rankings, dict) or any(
            not isinstance(ids, list) or len(ids) > CUTOFF for ids in rankings.values()
        ):
            raise ValueError("rankings must contain at most ten document IDs per question")
        runs.append((expected, rankings))
    started = time.perf_counter()
    report = _build_report(fixture, {
        "operator_version": OPENSEARCH_OPERATOR_VERSION, "opensearch_version": version,
    }, runs)
    if measure:
        counts = {
            name: {
                "operator_version": OPENSEARCH_OPERATOR_VERSION,
                "searches": len(rankings),
                "documents_ranked": sum(len(ids) for ids in rankings.values()),
            }
            for name, (_, rankings) in zip(("baseline", "candidate"), runs, strict=True)
        }
        report = {**report, "measurements": {
            "policy": "local_monotonic_clock",
            "scoring_elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
            "runs": counts,
        }}
    return report


def _build_report(
    fixture: dict,
    environment: dict[str, str],
    ranked_runs: list[tuple[dict, dict[str, list[str]]]],
) -> dict:
    documents = fixture["documents"]
    labels = {question_id: set(ids) for question_id, ids in fixture["relevance"].items()}
    protocol = {
        "version": PROTOCOL_VERSION,
        "split": "synthetic_development",
        "primary_metric": "recall_at_10",
        "secondary_metric": "mrr_at_10",
        "cutoff": CUTOFF,
        "aggregation": "macro_average",
        "minimum_primary_gain": 0.0,
        "comparison": "strictly_above_minimum_gain",
        "tie_breaking": "document_id_ascending",
    }
    manifest = {
        "fixture_sha256": fingerprint(fixture),
        **environment,
        "protocol": protocol,
    }

    runs = {}
    for name, (config_record, rankings) in zip(("baseline", "candidate"), ranked_runs, strict=True):
        runs[name] = {
            "config": config_record,
            "fingerprint": fingerprint({**manifest, "config": config_record}),
            "metrics": asdict(score_rankings(labels, rankings, document_ids=documents.keys())),
            "rankings": rankings,
        }

    primary = protocol["primary_metric"]
    delta = runs["candidate"]["metrics"][primary] - runs["baseline"]["metrics"][primary]
    return {
        "schema_version": 1,
        **manifest,
        **runs,
        "delta_recall_at_10": delta,
        "development_outcome": (
            "observed_gain" if delta > protocol["minimum_primary_gain"] else "no_observed_gain"
        ),
        "verification_status": "development_only",
    }
