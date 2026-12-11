"""Live ledger-only acceptance on existing disposable 072; no provider/tool/guest.

Requires opt-in and the previously provisioned disposable admin/API roles. Never
takes a generic DSN, never migrates a database, and never starts external services.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
from time import sleep
from uuid import uuid4

import psycopg

from research.evaluation.architecture_benchmark_budget import (
    Arm, PilotBudgetDenied, PilotLimits, PilotProtocol, PilotTask, ProviderCeiling,
)
from research.experiments.research_environment import MIB, ResearchResourceBudget
from research.kernel import Scope
from research.persistence.architecture_benchmark_budget import BenchmarkBudgetLedger


def rejected(fn, message):
    try:
        fn()
    except PilotBudgetDenied as error:
        if message not in str(error):
            raise
    else:
        raise AssertionError(f"Expected a denial: {message}")


def main():
    if os.environ.get("RECURSION_ACCEPTANCE_DISPOSABLE") != "1":
        raise SystemExit("Explicit disposable test opt-in is required")
    values = json.loads(Path(".local/restricted-acceptance-072/keys.json").read_text(encoding="utf-8-sig"))
    target = {"host": "127.0.0.1", "hostaddr": "127.0.0.1", "port": 25432,
              "dbname": "recursion_acceptance_072", "connect_timeout": 3,
              "options": "-c statement_timeout=5000 -c lock_timeout=4000"}

    def connect():
        return psycopg.connect(**target, user="recursion_acceptance_api", password=values["api"], autocommit=True)

    scope = Scope.parse(uuid4(), uuid4())
    with psycopg.connect(**target, user="recursion_acceptance_admin",
                         password=os.environ["RECURSION_ACCEPTANCE_ADMIN_PASS"]) as c:
        db, migrated = c.execute("SELECT current_database(),to_regclass('ar.architecture_pilots') IS NOT NULL").fetchone()
        assert db == "recursion_acceptance_072" and migrated
        c.execute("INSERT INTO ar.workspaces(id,name,status) VALUES (%s,'Disposable budget concurrency','active')",
                  (scope.workspace_id,))
        c.execute("INSERT INTO ar.projects(workspace_id,id,name,status) VALUES (%s,%s,'Synthetic ledger only','active')",
                  (scope.workspace_id, scope.project_id))

    guest = ResearchResourceBudget(
        vcpus=2,memory_bytes=512*MIB,overlay_bytes=384*MIB,wall_seconds=60,command_seconds=20,cpu_seconds=15,
        address_space_bytes=256*MIB,open_files=64,processes=32,max_file_bytes=4*MIB,max_dataset_bytes=4*MIB,
        max_prediction_bytes=64*1024,max_artifact_bytes=0,max_artifacts=0,artifact_retention_seconds=0,
        max_log_bytes=32*1024,max_evaluation_samples=100,max_candidates_per_sample=256,max_evaluation_bytes=MIB,
    )
    tasks = tuple(PilotTask(f"task-{i}",sha256(f"{scope.project_id}:{i}".encode()).hexdigest(),i==0,
                            guest if i==0 else None) for i in range(12))
    pin = ProviderCeiling("a"*64,"b"*64,1000,400,1250,77)
    def protocol(tag, **limits):
        return PilotProtocol(scope.workspace_id,scope.project_id,tasks,pin,
                             sha256(f"{scope.project_id}:{tag}".encode()).hexdigest(),None,
                             frozenset({"get_baseline"}),PilotLimits(**limits))

    signed = protocol("contention",total_calls=2,total_tokens=2400,total_tools=1)
    pilot = uuid4()
    board = BenchmarkBudgetLedger(connect,scope,pilot)
    assert board.register(signed) == board.register(signed)
    rejected(lambda: BenchmarkBudgetLedger(connect,scope,uuid4()).register(signed), "already be used")
    for arm in Arm:
        assert board.start_run("task-0",arm).utcoffset() is not None

    args = {"identity":"specialist","route_sha256":pin.route_sha256,"pricing_sha256":pin.pricing_sha256,
            "context":b'{"sandbox":"synthetic ledger only"}',"output_tokens":200,"timeout_seconds":120}
    def call(arm):
        try:
            return board.reserve_provider("task-0",arm,operation=f"call-{arm.value}",**args)
        except PilotBudgetDenied as error:
            assert "durable call" in str(error)
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        tickets = [(arm,ticket) for arm,ticket in zip(Arm,pool.map(call,Arm),strict=True) if ticket]
    assert len(tickets)==2
    assert board.status()["tokens"]==2400 and board.status()["cost_micros"]==1454
    for arm,ticket in tickets:
        replay=board.reserve_provider("task-0",arm,operation=ticket.operation,**args)
        assert ticket.fresh and not replay.fresh and replay.claim_token is None
    tool={"tool":"get_baseline","input_sha256":"e"*64,
          "workspace_id":scope.workspace_id,"project_id":scope.project_id}
    assert board.consume_tool("task-0",Arm.DYNAMIC,operation="tool-one",**tool).fresh
    rejected(lambda: board.consume_tool("task-0",Arm.FIXED_AGENTS,operation="tool-two",**tool), "read-tool")
    rejected(lambda: board.consume_tool("task-0",Arm.SINGLE,operation="tool-three",**tool), "authorization")
    attempt={"fixture_sha256":tasks[0].fixture_sha256,"workspace_version_sha256":"f"*64,"guest":guest}
    lease=board.reserve_experiment("task-0",Arm.DYNAMIC,operation="guest-one",**attempt)
    rejected(lambda: board.reserve_experiment("task-0",Arm.FIXED_AGENTS,operation="guest-two",**attempt),
             "native-slot")
    assert board.settle_experiment(lease.operation,lease.claim_token,cleanup_confirmed=True)=="settled"
    assert board.status()["held_storage_bytes"]==2*64*1024
    first,second=tickets[0][1],tickets[1][1]
    rejected(lambda: board.settle_provider(first.operation,uuid4(),actual_tokens=500,actual_micros=700), "operation claim")
    assert board.settle_provider_usage(first.operation,first.claim_token,prompt_tokens=400,completion_tokens=100)=="settled"
    assert board.settle_provider(second.operation,second.claim_token)=="uncertain"
    report=board.status()
    assert report["planned_runs"]==48 and report["provider_calls"]==2 and report["tokens"]==1700
    assert report["cost_micros"]==727+160+125+77 and report["paused_reason"]=="provider_usage_uncertain"
    rejected(lambda: board.reserve_provider("task-0",Arm.DYNAMIC,operation="new-call",**args), "not active")
    cross=BenchmarkBudgetLedger(connect,Scope.parse(scope.workspace_id,uuid4()),pilot)
    rejected(cross.status, "No eligible")

    expired=BenchmarkBudgetLedger(connect,scope,uuid4())
    expired.register(protocol("expiry"))
    expired.start_run("task-0",Arm.DYNAMIC)
    expired.reserve_provider("task-0",Arm.DYNAMIC,operation="short",**(args | {"timeout_seconds":1}))
    sleep(1.1)
    rejected(lambda: expired.consume_tool("task-0",Arm.DYNAMIC,operation="expired-investigation",**tool),
             "expired operation")
    assert expired.status()["paused_reason"]=="operation_lease_expired" and expired.status()["tokens"]==1200
    exceeded=BenchmarkBudgetLedger(connect,scope,uuid4())
    exceeded.register(protocol("reported-provider-component-overage"))
    exceeded.start_run("task-0",Arm.DYNAMIC)
    over=exceeded.reserve_provider("task-0",Arm.DYNAMIC,operation="overage",**args)
    exceeded.settle_provider_usage(over.operation,over.claim_token,prompt_tokens=1100,completion_tokens=0)
    assert exceeded.status()["tokens"]==1100 and exceeded.status()["paused_reason"]=="provider_overage"
    print("Disposable shared pilot ledger passed: 48 slots, 4-way contention funded 2 intents, "
          "replay withheld claim tokens, exact settlement/unknown retention, scope and expiry verified. "
          "Zero provider calls, zero guests, zero tools executed.")


if __name__=="__main__":
    main()

