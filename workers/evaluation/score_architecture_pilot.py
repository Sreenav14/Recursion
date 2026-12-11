"""Read exact pilot objects and emit only the permitted projection or aggregate."""

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from research.api.object_storage import MinioObjectStorage, ObjectRef
from research.evaluation.architecture_forecast_evaluator import SUPPORTED_TASKS, TASK, score_architecture_forecast_objects
from research.evaluation.architecture_retrieval_evaluator import (
    TASK as RETRIEVAL_TASK, project_ret03_guest_objects, score_architecture_ret03_objects,
)
from research.evaluation.architecture_ret01_readiness import (
    TASK as PAIR_TASK, project_ret01_runner_features, score_ret01_pair_objects,
)
from research.evaluation.research_metrics import _strict_json
from research.kernel import Scope


def _manifest(path, *, project=False, pair=False):
    with path.open("rb") as f:
        payload = f.read(8193)
    if len(payload) > 8192:
        raise ValueError("The evaluator manifest is too large")
    obj = _strict_json(payload.decode("utf-8"))
    expected = {"public", "evaluator"} if project else {"public", "evaluator", "predictions"}
    if pair and not project:
        expected.add("native_receipt")
    if type(obj) is not dict or set(obj) != expected:
        raise ValueError("Expected the exact scoped object references for the evaluator operation")
    return {label if label == "native_receipt" else label + "_ref": ref if label == "native_receipt" else ObjectRef(**ref)
            for label, ref in obj.items()}


def _stores(endpoint, *, project=False):
    from research.api.bootstrap import build_s3_client

    stores = {}
    keys = set()
    for role, stem in (
        ("public", "RECURSION_EVALUATOR_SOURCE"),
        ("prediction", "RECURSION_OBJECT_PREDICTION"),
        ("case", "RECURSION_EVALUATOR_S3"),
    ):
        if project and role == "prediction":
            continue
        key, secret = os.environ[stem + "_ACCESS_KEY"], os.environ[stem + "_SECRET_KEY"]
        if not key or not secret or key in keys:
            raise PermissionError("Each channel requires a distinct scoped read-only identity")
        keys.add(key)
        stores[role + "_store"] = MinioObjectStorage(
            build_s3_client(endpoint, key, secret, read_timeout=4, max_attempts=1))
    return stores


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("workspace-id", "project-id"):
        cli.add_argument(f"--{name}", required=True, type=UUID)
    cli.add_argument("--attempt-id", type=UUID)
    cli.add_argument("--task", choices=(*SUPPORTED_TASKS, RETRIEVAL_TASK, PAIR_TASK), default=TASK)
    cli.add_argument("--project-inputs", action="store_true",
                     help="Evaluator-only RET-03 target-free projection for a frozen native candidate")
    cli.add_argument("--refs", required=True, type=Path, help="Worker-only file with exact scoped ObjectRef values")
    cli.add_argument("--disposable-loopback", action="store_true",
                     help="Permit HTTP only on localhost or 127.0.0.1 for explicitly isolated local pilot storage")
    args = cli.parse_args()
    if args.project_inputs and args.task not in (RETRIEVAL_TASK, PAIR_TASK):
        cli.error("--project-inputs is only available for frozen retrieval tasks")
    if not args.project_inputs and args.attempt_id is None:
        cli.error("--attempt-id is required for scoring")
    try:
        endpoint = os.environ["RECURSION_EVALUATOR_S3_ENDPOINT"]
        origin = urlsplit(endpoint)
        if (not origin.hostname or origin.username or origin.password or origin.path not in ("", "/")
                or origin.query or origin.fragment or (origin.scheme != "https"
                    and not (origin.scheme == "http" and args.disposable_loopback
                             and origin.hostname in {"localhost", "127.0.0.1"}))):
            raise ValueError("Unexpected evaluator storage origin")
        scope = Scope.parse(args.workspace_id, args.project_id)
        if args.project_inputs and args.task == PAIR_TASK:
            refs = _manifest(args.refs, project=True, pair=True)
            refs["case_ref"] = refs.pop("evaluator_ref")
            projected, _ = project_ret01_runner_features(scope=scope, **refs, **_stores(endpoint, project=True))
            sys.stdout.buffer.write(projected)
            return
        if args.project_inputs:
            projected = project_ret03_guest_objects(scope=scope, **_manifest(args.refs, project=True),
                                                    **_stores(endpoint, project=True))
            sys.stdout.buffer.write(projected)
            return
        if args.task == PAIR_TASK:
            result = score_ret01_pair_objects(scope=scope, attempt_id=args.attempt_id,
                                               **_manifest(args.refs, pair=True), **_stores(endpoint))
        elif args.task == RETRIEVAL_TASK:
            result = score_architecture_ret03_objects(scope=scope, attempt_id=args.attempt_id,
                                                       **_manifest(args.refs), **_stores(endpoint))
        else:
            result = score_architecture_forecast_objects(scope=scope, attempt_id=args.attempt_id, task=args.task,
                                                          **_manifest(args.refs), **_stores(endpoint))
    except Exception as error:
        cli.exit(1, f"Independent pilot evaluation rejected ({type(error).__name__}).\n")
    print(json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()

