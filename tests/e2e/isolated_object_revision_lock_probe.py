"""Exercise only the real pre-dispatch lock in temporary isolated QA PostgreSQL.

No worker, model call, old acceptance DB access, or native execution is performed.
Requires explicit permission for one scratch DB/login and the 0090 NOLOGIN role.
"""
import os
import queue
import re
import threading
import subprocess
import sys
from pathlib import Path
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
CONTAINER = "recursion-acceptance-072"
DOCKER = ("docker", "--context", "desktop-linux")
FORMAT = '{{.Name}}|{{.State.Status}}|{{range (index .HostConfig.PortBindings "5432/tcp")}}{{.HostIp}}:{{.HostPort}}{{end}}'
STATE = f"/{CONTAINER}|exited|127.0.0.1:25432"


def docker(*args, input=None, timeout=35):
    result = subprocess.run((*DOCKER, *args), input=input, text=True,
                            capture_output=True, check=False, timeout=timeout)
    if result.returncode:
        # SQL/error detail can contain synthetic login material. Print no stderr.
        raise RuntimeError("Disposable Docker/SQL step failed")
    return result.stdout.strip()


def sql(database, text, *, timeout=25):
    if database != "postgres" and not database.startswith("recursion_object_revision_repro_"):
        raise PermissionError("Refusing non-scratch SQL")
    return docker("exec", "-i", "--user", "postgres", CONTAINER, "sh", "-c",
                  'exec psql -X -qAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1"',
                  "sh", database, input=text, timeout=timeout)


def require(value, message):
    if not value:
        raise RuntimeError(message)


def main():
    token = os.environ.get("RECURSION_OBJECT_REVISION_REPRO_NONCE", "")
    require(re.fullmatch(r"[a-f0-9]{12}", token), "Expected previously approved exact scratch nonce")
    db, login = f"recursion_object_revision_repro_{token}", f"recursion_objrev_{token}"
    migrations = subprocess.run([sys.executable, "-B", "-m", "alembic", "upgrade", "head", "--sql"],
                                cwd=ROOT, capture_output=True, text=True, check=True, timeout=60).stdout
    # Alembic's offline pyformat output doubles percent signs for DBAPI.
    # psql consumes SQL directly, so restore the original SQL percent signs.
    migrations = migrations.replace("%%", "%")
    # The selected-primary launcher installs these exact legacy owner
    # bindings before 0112. Only the scratch database receives them here.
    from research.development.primary_profile import _LOCAL_RUNTIME_LEGACY_OWNER_BINDINGS

    boundary = "-- Running upgrade 0111_exact_runtime_project -> 0112_exact_runtime_rls"
    require(migrations.count(boundary) == 1, "Expected the exact local RLS migration boundary")
    migrations = migrations.replace(boundary, _LOCAL_RUNTIME_LEGACY_OWNER_BINDINGS + "\n" + boundary)
    require(migrations.strip().startswith("BEGIN;") and migrations.strip().endswith("COMMIT;"),
            "Expected transactional offline Alembic SQL")
    require(docker("inspect", "--format", FORMAT, CONTAINER) == STATE, "Unexpected disposable identity")
    started = permit_cleanup = False
    try:
        docker("start", CONTAINER)
        started = True
        for attempt in range(12):
            try:
                docker("exec", "--user", "postgres", CONTAINER, "pg_isready", "-q", "-d", "postgres")
                break
            except RuntimeError:
                if attempt == 11:
                    raise
                from time import sleep
                sleep(1)
        require(sql("postgres", f"""
            BEGIN READ ONLY;
            SELECT NOT EXISTS (SELECT FROM pg_database WHERE datname='{db}')
               AND NOT EXISTS (SELECT FROM pg_roles WHERE rolname IN ('{login}','ar_runtime_approver'));
            ROLLBACK;
        """) == "t", "Scratch name/role already exists")
        permit_cleanup = True
        print("Scratch preflight passed; provisioning exact disposable schema.", flush=True)
        sql("postgres", f"CREATE DATABASE {db};")
        sql(db, f"REVOKE CONNECT ON DATABASE {db} FROM PUBLIC; CREATE SCHEMA migration_meta;")
        sql(db, migrations, timeout=100)
        require(sql(db, "SELECT version_num FROM migration_meta.alembic_version;") == "0113_registered_cancel",
                "Unexpected migrated scratch head")
        require(sql(db, "SELECT NOT EXISTS (SELECT FROM ar.jobs) AND NOT EXISTS (SELECT FROM ar.research_runs);") == "t",
                "Scratch state was not fresh")
        print("Scratch revision and empty-state check passed.", flush=True)
        sql(db, f"""
            CREATE ROLE {login} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
            GRANT ar_control TO {login};
        """)
        w, p, actor, plan, job1, job2, feedback = (str(uuid4()) for _ in range(7))
        pin = "a" * 64
        sql(db, f"""
            BEGIN;
            SELECT set_config('app.workspace_id','{w}',true);
            INSERT INTO ar.users (id,issuer,subject,display_name)
              VALUES ('{actor}','scratch','scratch','Scratch synthetic user');
            INSERT INTO ar.workspaces (id,name,status) VALUES ('{w}','Scratch synthetic','active');
            INSERT INTO ar.projects (workspace_id,id,name,status) VALUES ('{w}','{p}','Scratch synthetic','active');
            INSERT INTO ar.research_intakes (workspace_id,project_id,id,created_by,request_sha256,plan_sha256,plan)
              VALUES ('{w}','{p}','{plan}','{actor}','{pin}','{pin}','{{}}');
            INSERT INTO ar.jobs (workspace_id,project_id,id,job_type,operation_key,status,run_after,max_attempts)
              VALUES ('{w}','{p}','{job1}','repository_fixture_investigation','scratch-investigation','succeeded',now(),1),
                     ('{w}','{p}','{job2}','repository_fixture_experiment','scratch-criteria','succeeded',now(),1);
            INSERT INTO ar.research_runs
                (workspace_id,project_id,plan_id,approved_by,plan_sha256,investigation_job_id,experiment_job_id,
                 stage_limit,work_deadline,objective_review)
              VALUES ('{w}','{p}','{plan}','{actor}','{pin}','{job1}','{job2}',4,now()+interval '1 minute',true);
            COMMIT;
        """)
        print("Synthetic rows seeded; starting the exact SQL lock probes.", flush=True)
        # Use owner-controlled in-container sessions on this exact scratch
        # database only. NOLOGIN ensures this role cannot reach historical DBs.
        session = f"""
            SET SESSION AUTHORIZATION {login};
            SELECT current_database(), session_user;
            SET ROLE ar_control;
            SELECT set_config('app.workspace_id','{w}',false);
        """
        lock_sql = f"SELECT ar.lock_object_model_revision('{w}','{p}','{plan}','{feedback}','scratch-worker',1);"
        args = (*DOCKER, "exec", "-i", "--user", "postgres", CONTAINER, "sh", "-c",
                'exec psql -X -qAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1"', "sh", db)
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True) as blocker:
            assert blocker.stdin and blocker.stdout
            blocker.stdin.write(session + f"""
                BEGIN;
                SELECT CASE WHEN count(*)=1 THEN 'locked' ELSE 'missing' END
                  FROM (SELECT 1 FROM ar.research_runs WHERE plan_id='{plan}' FOR UPDATE) q;
            """)
            blocker.stdin.flush()
            output = queue.Queue()
            threading.Thread(target=lambda: output.put([blocker.stdout.readline().strip() for _ in range(3)]),
                             daemon=True).start()
            try:
                require(output.get(timeout=8) == [f"{db}|{login}", w, "locked"],
                        "Exact scratch owner did not acquire synthetic row lock")
                for statement, expected in (("10000ms", "55P03"), ("150ms", "57014")):
                    result = sql(db, session + rf"""
                        SET lock_timeout = '3000ms';
                        SET statement_timeout = '{statement}';
                        \set ON_ERROR_STOP off
                        {lock_sql}
                        \echo :SQLSTATE
                    """).splitlines()
                    require(result == [f"{db}|{login}", w, expected], "Unexpected scratch SQL state")
                    print(f"Scoped synthetic lock with statement_timeout={statement}: {expected}")
            finally:
                blocker.stdin.write("ROLLBACK;\n\\q\n")
                blocker.stdin.flush()
                blocker.stdin.close()
                try:
                    blocker.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    blocker.kill()
                    blocker.wait(timeout=8)
                    raise
        result = sql(db, session + lock_sql + "\n\\echo :SQLSTATE\n").splitlines()
        require(result == [f"{db}|{login}", w, "", "00000"],
                "Incomplete synthetic comparison must not authorize any allocation")
        require(sql(db, "SELECT count(*) FROM ar.objective_model_calls;") == "0",
                "Synthetic lock test must not allocate any provider operation")
        print("Post-lock retry probe refused missing binding, provider ledger empty.")
    finally:
        try:
            if permit_cleanup:
                sql("postgres", f"DROP DATABASE IF EXISTS {db};")
                sql("postgres", f"DROP ROLE IF EXISTS {login}; DROP ROLE IF EXISTS ar_runtime_approver;")
                require(sql("postgres", f"""
                    SELECT NOT EXISTS (SELECT FROM pg_database WHERE datname='{db}')
                       AND NOT EXISTS (SELECT FROM pg_roles WHERE rolname IN ('{login}','ar_runtime_approver'));
                """) == "t", "Scratch cleanup not verified")
                print("Exact scratch database and roles absent.")
        finally:
            if started:
                docker("stop", "--time", "12", CONTAINER)
                require(docker("inspect", "--format", FORMAT, CONTAINER) == STATE, "Stopped state not restored")
                print("Verified original stopped container state.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        reason = str(error) if type(error) is RuntimeError else type(error).__name__
        print(f"Disposable revision lock probe stopped: {reason}", file=sys.stderr)
        raise SystemExit(1) from None
