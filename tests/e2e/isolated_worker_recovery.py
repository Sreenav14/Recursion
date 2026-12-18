"""Interrupt one already-queued offline investigation in the dedicated 0113 scratch DB."""
import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict

from research.kernel import Scope
from research.persistence import research_runs
from research.persistence.jobs import PostgresJobs


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("workspace", "project", "job"):
        parser.add_argument(name, type=UUID)
    parser.add_argument("--interrupt-owner")
    args = parser.parse_args()
    dsn = os.environ["RECURSION_ISOLATED_RECOVERY_DSN"]
    dbname = os.environ["RECURSION_ISOLATED_RECOVERY_DATABASE"]
    params = conninfo_to_dict(dsn)
    require(re.fullmatch(r"recursion_recovery_0113_20261217_[a-z0-9]+", dbname)
            and set(params) <= {"host", "port", "dbname", "user", "password", "sslmode"}
            and (params.get("host"), params.get("port"), params.get("dbname"))
            == ("127.0.0.1", "25432", dbname)
            and not any(k in os.environ for k in ("PGSERVICE", "PGOPTIONS", "PGHOSTADDR")),
            "Unexpected scratch target")
    scope = Scope.parse(args.workspace, args.project)

    def connect():
        con = psycopg.connect(dsn, connect_timeout=5)
        try:
            check = con.execute("""
                SELECT current_database(),
                       rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
                FROM pg_roles WHERE rolname = session_user
            """).fetchone()
            require(check == (dbname, False), "Unexpected database or privileged login")
            con.execute("SET ROLE ar_control")
            con.commit()
        except BaseException:
            con.close()
            raise
        return con

    jobs = PostgresJobs(connect, scope)
    with jobs._transaction() as cursor:
        cursor.execute("""
            SELECT j.id, j.status, j.attempt_count, j.payload, j.job_type,
                   r.objective_review IS NOT NULL
            FROM ar.jobs j LEFT JOIN ar.research_runs r
              ON (r.workspace_id, r.project_id, r.investigation_job_id) =
                 (j.workspace_id, j.project_id, j.id)
            WHERE (j.workspace_id, j.project_id) = (%s, %s)
            """, (args.workspace, args.project))
        rows = cursor.fetchall()
        require(len(rows) == 2, "Expected the two normal approval lanes")
        criteria, investigation = sorted(rows, key=lambda row: row[4])
        criteria_id = criteria[0]
        require(criteria[1:3] == ("queued", 0) and criteria[4] == "repository_fixture_experiment",
                "Unexpected criteria lane")
        jid, status, attempts, payload, kind, review = investigation
        require((jid, status, attempts, kind, review) ==
                (args.job, "queued", 0, "repository_fixture_investigation", True)
                and payload.get("model_execution") in (None, "offline")
                and not payload.get("fetch_public_references"),
                "Not an untouched offline investigation")

    if args.interrupt_owner:
        # The actual worker reaches this hook only after committing the claim.
        def pause_after_claim(*_args, **_kwargs):
            print("claimed", flush=True)
            time.sleep(180)
            raise RuntimeError("Interruption deadline elapsed")

        research_runs.research_memory = pause_after_claim
        research_runs.run_fixture_job(connect, scope, args.interrupt_owner, "investigation")
        return

    owner = f"qa-recovery-original:{uuid4()}"
    child = subprocess.Popen([
        sys.executable, str(Path(__file__).resolve()), str(args.workspace),
        str(args.project), str(args.job), "--interrupt-owner", owner,
    ], stdout=subprocess.PIPE, text=True)
    ready = queue.Queue()
    threading.Thread(target=lambda: ready.put(child.stdout.readline().strip()), daemon=True).start()
    try:
        require(ready.get(timeout=20) == "claimed", "Child did not reach post-claim hook")
        lost = jobs.get(args.job)
        require((lost.status, lost.attempt_count, lost.lease_owner) == ("running", 1, owner),
                "First worker did not hold a committed lease")
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)

    replacement = f"qa-recovery-replacement:{uuid4()}"
    deadline = time.monotonic() + 90
    while not research_runs.run_fixture_job(connect, scope, replacement, "investigation"):
        require(time.monotonic() < deadline, "Replacement did not claim expired lease")
        time.sleep(1)
    final = jobs.get(args.job)
    require((final.status, final.attempt_count, final.lease_owner) == ("succeeded", 2, None)
            and final.fencing_token > lost.fencing_token, "Replacement did not finish exactly once")
    require(not jobs.finish(args.job, owner, lost.fencing_token, "succeeded"),
            "Interrupted owner was able to finish under a stale fence")
    require(not research_runs.run_fixture_job(connect, scope, replacement, "investigation"),
            "Terminal investigation was dispatched again")
    with jobs._transaction() as cursor:
        cursor.execute("SELECT id, status, attempt_count FROM ar.jobs WHERE (workspace_id, project_id) = (%s, %s)",
                       (args.workspace, args.project))
        require(set(cursor.fetchall()) == {(args.job, "succeeded", 2), (criteria_id, "queued", 0)},
                "Unexpected successor, duplicate, or criteria execution")
    print(json.dumps({"job_id": str(args.job), "status": final.status, "attempts": final.attempt_count,
                      "fence_before": lost.fencing_token, "fence_after": final.fencing_token,
                      "duplicate_jobs": 0, "stale_finish_accepted": False}))


if __name__ == "__main__":
    main()

