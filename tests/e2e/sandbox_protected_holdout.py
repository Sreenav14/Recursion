"""Run a reviewed baseline and candidate against a sealed, synthetic dev holdout."""

from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import UUID, uuid4

from botocore.exceptions import ClientError
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from research.api.bootstrap import build_s3_client
from research.api.object_storage import MinioObjectStorage, ObjectRef
from research.api.settings import load_settings, merge_environment
from research.evaluation.private_validation import evaluator_cursor
from research.experiments.sandbox import Output
from research.kernel import Scope
from research.kernel.research_contracts import SandboxReceipt
from research.persistence.sandbox_fixtures import SandboxFixtures
from sandbox_reviewed_candidate import PROGRAMS
from workers.execution.sandbox_fixtures import resources_available


CASES = ("", "7", "3 3", "2 2 3 3", "7 4 7", "-2 0 -2 0", "4 1 3 1 3 4", "1 -1 1 -1 2")


def digest(value):
    return sha256(value).hexdigest()


def assert_denied(operation, exception):
    try:
        operation()
    except exception as error:
        if isinstance(error, ClientError):
            assert error.response["ResponseMetadata"]["HTTPStatusCode"] == 403
    else:
        raise AssertionError("A protected operation unexpectedly succeeded")


def score(connection, scope, plan, attempt, program, expected_ref, private_store):
    sealed = json.loads(private_store.read(expected_ref))
    with evaluator_cursor(connection, scope) as cursor:
        identity = scope.workspace_id, scope.project_id, plan, attempt
        cursor.execute("""
            SELECT fence, receipt FROM ar.sandbox_fixture_attempts
            WHERE (workspace_id, project_id, plan_id, id) = (%s, %s, %s, %s) AND status = 'succeeded'
        """, identity)
        fence, raw = cursor.fetchone()
        receipt = SandboxReceipt.model_validate(raw)
        for output in (receipt.stdout, receipt.stderr, receipt.artifact):
            assert asdict(Output.capture(output.text.encode())) == output.model_dump()
        assert receipt.exit_code == 0 and not receipt.stderr.text
        assert json.loads(receipt.artifact.text) == {
            "program": program, "program_sha256": sealed["programs"][program], "input_sha256": sealed["input_sha256"],
        }
        observed = receipt.stdout.text.splitlines()
        assert len(observed) == len(sealed["expected"]), "Candidate output did not cover every case"
        correct = sum(result == expected for result, expected in zip(observed, sealed["expected"], strict=True))
        passed = correct == len(observed)
        receipt_sha = digest(json.dumps(raw, sort_keys=True, separators=(",", ":")).encode())
        cursor.execute("""
            INSERT INTO ar.sandbox_fixture_verifications
                (workspace_id, project_id, plan_id, attempt_id, fence, receipt_sha256, evaluator_version, passed)
            VALUES (%s,%s,%s,%s,%s,%s,'sandbox-fixture-v1',%s) ON CONFLICT (attempt_id) DO NOTHING
        """, (*identity, fence, receipt_sha, passed))
        cursor.execute("SELECT receipt_sha256, passed FROM ar.sandbox_fixture_verifications WHERE attempt_id = %s", (attempt,))
        assert cursor.fetchone() == (receipt_sha, passed)
        return {"attempt": str(attempt), "correct": correct, "total": len(observed),
                "accuracy": correct / len(observed), "receipt_sha256": receipt_sha}


def main():
    root = Path.cwd()
    active = json.loads((root / ".local/sandbox-minio-active.json").read_text())
    workspace, project, plan = (UUID(active[field]) for field in ("workspace", "project", "plan"))
    scope = Scope(workspace_id=workspace, project_id=project)
    for service, port in (("postgres", "5432:15432"), ("object-store", "9000:19000")):
        container_port, host_port = port.split(":")
        container = subprocess.check_output(["docker", "ps", "--filter", "label=com.docker.compose.project=recursion-dev",
                                             "--filter", f"label=com.docker.compose.service={service}", "--format", "{{.Names}}"],
                                            text=True).strip()
        assert container == f"recursion-dev-{service}-1"
        assert subprocess.check_output(["docker", "port", container, f"{container_port}/tcp"], text=True).strip() == f"127.0.0.1:{host_port}"
    env = merge_environment()
    settings = load_settings(env)
    assert settings.compose_project == "recursion-dev"
    storage = settings.storage
    roles = ("root", "ranking", "api", "evaluator")
    credentials = {role: (getattr(storage, f"{role}_access_key"), getattr(storage, f"{role}_secret_key")) for role in roles}
    assert all(key and secret for key, secret in credentials.values())
    assert len({key for key, _ in credentials.values()}) == len(roles)
    stores = {role: build_s3_client("http://127.0.0.1:19000", *pair) for role, pair in credentials.items()}
    dsn = make_conninfo(host="127.0.0.1", port=15432, dbname="recursion", user="recursion_admin",
                       password=env["RECURSION_POSTGRES_PASSWORD"])
    eval_dsn = settings.database.evaluator_dsn
    config = conninfo_to_dict(eval_dsn)
    assert (config.get("host"), config.get("port"), config.get("dbname")) == ("127.0.0.1", "15432", "recursion")
    assert config["user"] != "recursion_admin"
    store = SandboxFixtures(lambda: psycopg.connect(dsn, hostaddr="127.0.0.1", connect_timeout=3))
    with store._cursor() as cursor:
        assert_denied(lambda: cursor.execute("SELECT 1 FROM vault.split_objects LIMIT 0"), psycopg.errors.InsufficientPrivilege)
    with store._cursor() as cursor:
        assert_denied(lambda: cursor.execute("SELECT 1 FROM ar.sandbox_fixture_verifications LIMIT 0"),
                      psycopg.errors.InsufficientPrivilege)
    with store._cursor() as cursor:
        assert not cursor.execute("SELECT has_any_column_privilege(current_user,'ar.sandbox_fixture_verifications','INSERT')").fetchone()[0]
    packet = ("\n".join(CASES) + "\n").encode()
    sealed = json.dumps({"input_sha256": digest(packet),
                         "programs": {name: digest(source.encode()) for name, source in PROGRAMS.items()},
                         "expected": [" ".join(dict.fromkeys(case.split())) for case in CASES]}, sort_keys=True).encode()
    key = f"private/{workspace}/{project}/{uuid4()}/holdout/qrels-sandbox-qa.json"
    version = MinioObjectStorage(stores["root"]).put("ar-benchmarks", key, sealed)
    ref = ObjectRef("ar-benchmarks", key, version, digest(sealed), len(sealed))
    for role in ("ranking", "api"):
        assert_denied(lambda: stores[role].get_object(Bucket=ref.bucket, Key=key, VersionId=version), ClientError)
    trial = root / ".local/microsandbox-0.8.4-trial"
    windows_runtime = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "TEMP", "TMP", "USERPROFILE",
                       "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "ALLUSERSPROFILE", "PROGRAMFILES",
                       "PROGRAMFILES(X86)", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH", "PUBLIC"}
    child_env = {name: value for name, value in os.environ.items() if name.upper() in windows_runtime}
    child_env.update(MSB_HOME=str(trial / "home"), PYTHONPATH=str(root / "src"), RECURSION_HOLDOUT_CANARY=uuid4().hex)
    results = {}
    for program in PROGRAMS:
        if not resources_available(trial / "home"):
            raise RuntimeError("Insufficient host resources for a reviewed holdout guest")
        attempt = uuid4()
        store.enqueue(workspace, project, plan, attempt)
        lease = store.claim(1, resources_available=True, attempt_id=attempt)
        if lease is None or lease.recovering:
            raise RuntimeError("The QA job needs the dedicated sandbox slot")
        reviewed_runner = Path(__file__).with_name("sandbox_reviewed_candidate.py")
        completed = subprocess.run([trial / "venv/Scripts/python.exe", reviewed_runner,
                                    str(attempt), program], input=packet, env=child_env, timeout=55, capture_output=True)
        if completed.returncode != 0:
            store.finish(lease, error="runtime_failure")
            raise RuntimeError(completed.stderr.decode(errors="replace"))
        assert store.finish(lease, receipt=json.loads(completed.stdout))
        with psycopg.connect(eval_dsn, hostaddr="127.0.0.1", connect_timeout=3) as evaluator:
            results[program] = score(evaluator, scope, plan, attempt, program, ref, MinioObjectStorage(stores["evaluator"]))
        with store._cursor() as cursor:
            assert_denied(lambda: cursor.execute("UPDATE ar.sandbox_fixture_attempts SET updated_at = clock_timestamp() WHERE id=%s", (attempt,)),
                          psycopg.errors.ObjectNotInPrerequisiteState)
    results["percentage_point_gain"] = 100 * (results["candidate"]["accuracy"] - results["baseline"]["accuracy"])
    assert results["baseline"]["correct"] == 4 and results["candidate"]["correct"] == 8
    assert results["percentage_point_gain"] == 50
    results["input_sha256"] = digest(packet)
    results["holdout_sha256"] = ref.sha256
    results["holdout_version"] = ref.version_id
    (root / ".local/sandbox-protected-holdout-results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results))


if __name__ == "__main__":
    main()
