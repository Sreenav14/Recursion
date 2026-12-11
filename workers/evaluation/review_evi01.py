"""Independent EVI-01 blind packet assembly from exact role-scoped object versions."""

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from research.api.object_storage import ObjectRef
from research.evaluation.architecture_evi01_review import TASK, REVIEW, bundle_evi01, canonical
from research.evaluation.architecture_forecast_evaluator import _read
from research.evaluation.research_metrics import _strict_json
from research.kernel import Scope
from workers.evaluation.score_architecture_pilot import _stores


def bounded(path, limit):
    with Path(path).open("rb") as stream:
        data = stream.read(limit + 1)
    if not 1 <= len(data) <= limit:
        raise ValueError("Unexpected scoped review packet size")
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--task", choices=tuple(REVIEW), default=TASK)
    cli.add_argument("--workspace", required=True, type=UUID)
    cli.add_argument("--project", required=True, type=UUID)
    cli.add_argument("--refs", required=True, type=Path)
    cli.add_argument("--blind", required=True, type=Path)
    args = cli.parse_args()
    task = args.task
    public_pin, private_pin, _ = REVIEW[task]
    try:
        endpoint = os.environ["RECURSION_EVALUATOR_S3_ENDPOINT"]
        uri = urlsplit(endpoint)
        if (uri.scheme != "http" or uri.hostname != "127.0.0.1" or not uri.port
                or uri.username or uri.password or uri.query or uri.fragment or uri.path not in ("", "/")):
            raise PermissionError("Expected disposable loopback storage")
        scope = Scope.parse(args.workspace, args.project)
        refs = _strict_json(bounded(args.refs, 8192).decode("ascii"))
        if type(refs) is not dict or set(refs) != {"public", "evaluator"}:
            raise PermissionError("Expected only the rubric and public object references")
        stores = _stores(endpoint, project=True)
        prefix = f"architecture-pilot/{scope.workspace_id}/{scope.project_id}/{task}"
        public = _read(stores["public_store"], ObjectRef(**refs["public"]), bucket="ar-sources",
                       key=f"{prefix}/public/{public_pin}", maximum=24 * 1024)
        rubric = _read(stores["case_store"], ObjectRef(**refs["evaluator"]), bucket="ar-benchmarks",
                       key=f"{prefix}/evaluator/{private_pin}", maximum=256 * 1024)
        sys.stdout.buffer.write(canonical(bundle_evi01(public, rubric, bounded(args.blind, 32768), task=task)))
    except Exception as exc:
        cli.exit(1, f"EVI-01 review preflight refused ({type(exc).__name__}).\n")


if __name__ == "__main__":
    main()
