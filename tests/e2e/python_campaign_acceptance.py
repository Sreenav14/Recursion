"""Opt-in synthetic scenario: fixture generation through approved research, not a live model."""
import json
import os
import time
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4
from urllib.parse import quote

import psycopg
from psycopg.types.json import Jsonb
from research.api.app import create_app
from research.api.auth import Hs256Verifier, sign_hs256_token
from research.api.durable_reports import PostgresReportCatalog
from research.api.runtime_mode import ApiMode
from research.evaluation.restricted_execution_worker import RestrictedEvaluationPoller
from research.experiments.microsandbox_local import _VERSION
from research.experiments.python_workspace import validate_python_image
from research.experiments.restricted_decision import decision_packet
from research.intelligence.model_runtime import build_local_objective_runtime
from research.kernel import Scope, fingerprint
from research.kernel.research_contracts import ResearchPlan
from research.orchestration.checkpoints import postgres_checkpointer
from research.persistence.jobs import PostgresJobs
from research.persistence.research_runs import run_fixture_job
from research.persistence.restricted_execution import RestrictedExecutions
from research.persistence.restricted_feedback import work_restricted_feedback
from research.persistence.restricted_final_feedback import work_restricted_final_feedback
from research.persistence.restricted_transport import RestrictedTransport, cohort_digest
from research.persistence.worker_health import WorkerHealth

BASE = Path(".local/restricted-acceptance-072")
KEYS = json.loads((BASE / "keys.json").read_text(encoding="utf-8-sig"))
ISSUER = AUDIENCE = "recursion-restricted-acceptance"
OBJECTIVE = "Synthetic Python campaign acceptance: compare inventory decisions in multi-file Python"
if os.environ.get("RECURSION_ACCEPTANCE_DISPOSABLE") != "1":
    raise SystemExit("Explicit disposable acceptance opt-in is required.")
REF = os.environ.get("RECURSION_RESTRICTED_PYTHON_IMAGE", "")
REF_DIGEST = validate_python_image(REF)

def connect(role, *, assume_control=False):
    con = psycopg.connect(host="127.0.0.1", hostaddr="127.0.0.1", port=25432,
        dbname="recursion_acceptance_072", user="recursion_acceptance_" + role,
        password=KEYS[role], autocommit=True, connect_timeout=3,
        options="-c statement_timeout=5000 -c lock_timeout=2000")
    if assume_control:
        con.execute("SET ROLE ar_control")
    return con

def synthetic_workspace(threshold):
    return {"entrypoint":"candidate.py", "files":[
        {"path":"candidate.py","kind":"source","content":"import sys\nfrom rule import decide\nfor row in sys.stdin:\n print(int(decide(int(row))))\n"},
        {"path":"rule.py","kind":"source","content":f"def decide(stock):\n    return stock < {threshold}\n"},
    ], "metric":"Exact decision accuracy", "baseline":"Public threshold comparison",
        "acceptance_criterion":"Improve exact decision accuracy", "representative_inputs":"Synthetic integers only"}

def complete(**kwargs):
    model = kwargs["model"]
    if model.endswith("/planner"):
        result = {"title":"Synthetic comparison", "interpretation":"Generate candidates for public integer inputs.",
            "questions":["How do two threshold proposals compare?"], "success_criteria":["Measure exact-match accuracy."],
            "specialists":[{"role":"baseline","question":"Generate the reference threshold.", "profile":"research"},
                           {"role":"candidate","question":"Generate a stricter threshold.", "profile":"reasoning"}]}
    else:
        threshold = 4 if model.endswith("/research") else 0
        result = {"approaches":[{"title":f"Threshold {threshold}", "hypothesis":"Change the positive-rate tradeoff.",
                    "proposed_test":"Run the fixed development scoring protocol.",
                    "claims":[], "workspace":synthetic_workspace(threshold)}],"open_questions":[]}
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)),finish_reason="stop")],
                           usage=SimpleNamespace(prompt_tokens=50,completion_tokens=70),
                           _hidden_params={"response_cost":0.0})

def runtime():
    env = {}
    for role in ("planner","research","reasoning"):
        prefix=f"RECURSION_{role.upper()}"
        env.update({prefix+"_MODEL":f"openai/{role}",prefix+"_API_KEY":"synthetic-not-a-real-key",
                    prefix+"_STRUCTURED_OUTPUT":"schema"})
    return build_local_objective_runtime(env, completion_fn=complete)

def fixture():
    info=json.loads((BASE / "fixture.json").read_text(encoding="utf-8-sig"))
    assert info["objective"] == OBJECTIVE
    return info, Scope.parse(info["workspace_id"],info["project_id"])

def prepare():
    # The disposable admin bootstraps scope and role membership, not model or experiment evidence.
    password=os.environ["RECURSION_ACCEPTANCE_ADMIN_PASS"]
    ws, proj, plan = uuid4(), uuid4(), uuid4()
    with psycopg.connect(host="127.0.0.1",port=25432,dbname="recursion_acceptance_072",
            user="recursion_acceptance_admin", password=password) as con:
        assert con.execute("SELECT current_database()").fetchone()[0]=="recursion_acceptance_072"
        actor=con.execute("SELECT id FROM ar.users WHERE issuer=%s AND subject='dev-user'",(ISSUER,)).fetchone()[0]
        data={"id":plan,"title":"Synthetic Python campaign acceptance","objective":OBJECTIVE,
            "domain":"algorithm_experimentation","generate_workspace":True,"state":"plan_ready",
            "next_action":"Approve and start","work_limits":{"max_stages":4,"max_elapsed_seconds":480},
            "evaluation_criteria":["Exact-match accuracy on synthetic integer features."]}
        digest=fingerprint(data,default=str)
        plan_data=ResearchPlan.model_validate(data | {"plan_sha256":digest}).model_dump(mode="json")
        con.execute("INSERT INTO ar.workspaces (id,name,status) VALUES (%s,'Synthetic Python QA','active')",(ws,))
        con.execute("INSERT INTO ar.projects (workspace_id,id,name,status) VALUES (%s,%s,'Synthetic Python decision','active')",(ws,proj))
        con.execute("INSERT INTO ar.memberships (workspace_id,user_id,role) VALUES (%s,%s,'owner')",(ws,actor))
        con.execute("""INSERT INTO ar.research_intakes (workspace_id,project_id,id,created_by,request_sha256,plan_sha256,plan)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)""",(ws,proj,plan,actor,fingerprint(OBJECTIVE),digest,Jsonb(plan_data)))
    (BASE/"fixture.json").write_text(json.dumps({"workspace_id":str(ws),"project_id":str(proj),"plan_id":str(plan),
                                           "objective":OBJECTIVE,"plan_sha256":digest}))
    print("prepared",ws,proj,plan,flush=True)

def campaign():
    info,scope=fixture()
    plan=UUID(info["plan_id"])
    owner="synthetic-python-approval-worker"
    local_runtime=runtime()
    control=lambda:connect("api",assume_control=True)
    queue=PostgresJobs(control,scope)
    health=WorkerHealth(queue._transaction,scope,"objective_model")
    objective=WorkerHealth(queue._transaction,scope,"objective_review")
    evaluator=RestrictedTransport(lambda:connect("eval"),scope)
    evaluator_poller=RestrictedEvaluationPoller(evaluator,scope=scope,worker_id="synthetic-private-evaluator",
                                              python_image_digest=REF_DIGEST)
    ck=("postgresql://recursion_acceptance_checkpoint:"+KEYS["checkpoint"]+
        "@127.0.0.1:25432/recursion_acceptance_072?options="+quote("-c search_path=acceptance_checkpoints"))
    comparison=uuid4()
    registered=False
    while True:
        health.record("ready"); objective.record("ready")
        for lane in ("investigation","experiment"):
            run_fixture_job(control,scope,owner,lane,objective_runtime=local_runtime,checkpoint_dsn=ck)
        if not registered:
            with queue._transaction() as cursor:
                cursor.execute("""SELECT r.plan_sha256,r.investigation_evidence->'experimental_workspaces'
                    FROM ar.research_runs r JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
                    WHERE (r.workspace_id,r.project_id,r.plan_id)=(%s,%s,%s)""",(scope.workspace_id,scope.project_id,plan))
                row=cursor.fetchone()
            if row and row[1] and len(row[1])>=2:
                # Initial fixture protocol is registered by the separate evaluator role. No labels go to the research builder.
                manifests=row[1][:2]
                baseline,candidate=[m["version_sha256"] for m in manifests]
                rows=[{"stock":n} for n in range(6)]
                labels=[True,True,False,False,False,False]
                inputs=sha256(decision_packet(("stock",),rows)).hexdigest()
                eval_digest=cohort_digest(("stock",),inputs,labels)
                with evaluator._transaction(evaluating=True) as cursor:
                    cursor.execute("""INSERT INTO ar.restricted_execution_bindings
                       (workspace_id,project_id,plan_id,id,plan_sha256,baseline_version,candidate_version,feature_names,
                        input_sha256,evaluation_sha256,runtime_version,image_digest,max_seconds,execution_profile)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,120,'python-decision-v1')""",
                        (scope.workspace_id,scope.project_id,plan,comparison,row[0],baseline,candidate,["stock"],
                         inputs,eval_digest,_VERSION,REF_DIGEST))
                assert evaluator.attach_cohort(plan,comparison,rows,labels)
                registered=True
                print("freshly generated workspaces independently bound", baseline,candidate,flush=True)
        if registered:
            evaluator_poller()
        restricted=RestrictedExecutions(control)
        with queue._transaction() as cursor:
            admitted=restricted.admit_next_automatic(cursor,scope) or restricted.admit_next_successor(cursor,scope)
            if admitted:
                print("admitted",admitted["comparison_id"],flush=True)
        with queue._transaction() as cursor:
            if work_restricted_feedback(cursor,scope,lambda:postgres_checkpointer(ck)):
                print("first feedback persisted",flush=True)
        with queue._transaction() as cursor:
            if work_restricted_final_feedback(cursor,scope,lambda:postgres_checkpointer(ck)):
                print("final graph decision persisted",flush=True)
        time.sleep(0.7)

if __name__=="__main__":
    import sys
    if sys.argv[1]=="prepare":
        prepare()
    elif sys.argv[1]=="worker":
        campaign()
    elif sys.argv[1]=="api":
        import uvicorn
        uvicorn.run(create_app(Hs256Verifier(KEYS["jwt"],ISSUER,AUDIENCE),runtime_mode=ApiMode.DURABLE,
            report_catalog=PostgresReportCatalog(lambda:connect("api")),objective_model_runtime=runtime(),
            repository_fixture_enabled=True),host="127.0.0.1",port=28000)
    elif sys.argv[1]=="token":
        print(sign_hs256_token(KEYS["jwt"],{"iss":ISSUER,"aud":AUDIENCE,"sub":"dev-user","exp":int(time.time())+600}))
