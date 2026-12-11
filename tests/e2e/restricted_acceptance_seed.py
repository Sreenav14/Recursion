"""Seed only the dedicated disposable restricted acceptance PostgreSQL database."""

import json
import os
from hashlib import sha256
from uuid import uuid4

from psycopg import connect
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from research.api.settings import DEFAULT_JWT_ISSUER
from research.experiments.microsandbox_local import _IMAGE_DIGEST, _VERSION
from research.experiments.restricted_decision import decision_packet
from research.kernel import Scope, fingerprint
from research.kernel.research_contracts import ResearchPlan
from research.persistence.jobs import PostgresJobs
from research.persistence.restricted_execution import RestrictedExecutions
from research.persistence.restricted_transport import RestrictedTransport, cohort_digest
from sandbox_restricted_comparison import EXPECTED, FEATURES, INPUTS, workspace


DATABASE = "recursion_acceptance_072"
PORT = "25432"
OBJECTIVE = "Synthetic restricted browser acceptance: inventory decision"
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def check_disposable_dsn(dsn):
    parameters = conninfo_to_dict(dsn)
    if (parameters.get("dbname") != DATABASE or parameters.get("host") not in LOOPBACK
            or parameters.get("port") != PORT or parameters.get("service") or parameters.get("hostaddr")
            or parameters.get("options")):
        raise ValueError("Refusing to seed anything but the dedicated loopback acceptance database on port 25432")


def seed(dsn, *, issuer=DEFAULT_JWT_ISSUER, automatic=False):
    check_disposable_dsn(dsn)
    connector = lambda: connect(dsn, connect_timeout=5)
    scope = Scope(workspace_id=uuid4(), project_id=uuid4())
    workspace_id, project_id = scope.workspace_id, scope.project_id
    plan_id, comparison_id, actor_id = (uuid4() for _ in range(3))
    rows = [dict(zip(FEATURES, row, strict=True)) for row in INPUTS]
    labels = list(EXPECTED)
    input_sha256 = sha256(decision_packet(FEATURES, rows)).hexdigest()
    evaluation_sha256 = cohort_digest(FEATURES, input_sha256, labels)
    baseline = workspace("stock < 3")
    candidate = workspace("stock < 1" if automatic else "stock < 3 and pending < 3", parent=baseline["version_sha256"])
    plan_data = {
        "id": plan_id, "title": "Synthetic restricted browser acceptance", "objective": OBJECTIVE,
        "domain": "algorithm_experimentation", "generate_workspace": True, "state": "plan_ready",
        "next_action": "Start restricted experimentation when the independent evaluator and runner are ready.",
        "work_limits": {"max_stages": 4 if automatic else 3, "max_elapsed_seconds": 600 if automatic else 120},
        "evaluation_criteria": ["Increase correct inventory decisions on the fixed six synthetic cases."],
    }
    plan_sha256 = fingerprint(plan_data, default=str)
    plan = ResearchPlan.model_validate(plan_data | {"plan_sha256": plan_sha256}).model_dump(mode="json")
    evidence = {
        "review_kind": "live_objective_study", "proposal": None, "specialists": [],
        "citation_audit": [], "iteration_history": [], "hypotheses": [], "resource_gaps": [],
        "experimental_workspaces": [baseline, candidate], "execution_status": "blocked",
        "research_status": "reviewed", "observation": "Preserved synthetic research; execution awaits admission.",
    }
    criteria = {"review_kind": "criteria_review", "criteria": plan_data["evaluation_criteria"]}
    with connector() as connection, connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), to_regclass('ar.restricted_worker_readiness') IS NOT NULL")
        if cursor.fetchone() != (DATABASE, True):
            raise RuntimeError("The dedicated disposable acceptance schema has not been prepared")

        cursor.execute("SET LOCAL ROLE ar_identity")
        cursor.execute("""
            INSERT INTO ar.users (id,issuer,subject,display_name) VALUES (%s,%s,'dev-user','Dev User')
            ON CONFLICT (issuer,subject) DO NOTHING
        """, (actor_id, issuer))
        cursor.execute("SELECT id FROM ar.users WHERE issuer=%s AND subject='dev-user'", (issuer,))
        actor_id = cursor.fetchone()[0]
        cursor.execute("SET LOCAL ROLE ar_control")
        cursor.execute("SELECT set_config('app.workspace_id',%s,true)", (str(workspace_id),))
        cursor.execute("INSERT INTO ar.workspaces (id,name,status) VALUES (%s,'Synthetic restricted QA','active')",
                       (workspace_id,))
        cursor.execute("""
            INSERT INTO ar.projects (workspace_id,id,name,status)
            VALUES (%s,%s,'Synthetic inventory decision','active')
        """, (workspace_id, project_id))
        cursor.execute("INSERT INTO ar.memberships (workspace_id,user_id,role) VALUES (%s,%s,'owner')",
                       (workspace_id, actor_id))
        cursor.execute("""
            INSERT INTO ar.research_intakes (workspace_id,project_id,id,created_by,request_sha256,plan_sha256,plan)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
        """, (workspace_id, project_id, plan_id, actor_id, fingerprint(OBJECTIVE), plan_sha256, Jsonb(plan)))

        queue = PostgresJobs(connector, scope)
        kinds = ("repository_fixture_investigation", "repository_fixture_experiment")
        lane_ids = [queue._enqueue(cursor, f"research:{plan_id}:{kind}", kind, {}).id for kind in kinds]
        cursor.execute("""
            INSERT INTO ar.research_runs
                (workspace_id,project_id,plan_id,approved_by,plan_sha256,investigation_job_id,experiment_job_id,
                 stage_limit,work_deadline,objective_review)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+make_interval(secs => %s),true)
        """, (workspace_id, project_id, plan_id, actor_id, plan_sha256, *lane_ids,
              4 if automatic else 3, 600 if automatic else 120))
        if automatic:
            RestrictedExecutions(connector).arm_automatic(
                cursor, scope, plan_id, actor_id=actor_id, execution_seconds=120,
            )
        for kind, job_id in zip(kinds, lane_ids, strict=True):
            claim = queue._claim(cursor, "restricted-acceptance-seed", [kind], lease_seconds=30)
            if claim is None or claim.id != job_id:
                raise RuntimeError("Could not claim the synthetic original lane")
            cursor.execute("SELECT ar.finish_job(%s,%s,%s,%s,%s,'succeeded',NULL)",
                           (workspace_id, project_id, job_id, "restricted-acceptance-seed", claim.fencing_token))
            if not cursor.fetchone()[0]:
                raise RuntimeError("Could not settle the synthetic original lane")
        # Import only synthetic prior evidence; the real investigation is not replayed.
        cursor.execute("RESET ROLE")
        cursor.execute("""
            UPDATE ar.research_runs SET investigation_evidence=%s,experiment_evidence=%s
            WHERE (workspace_id,project_id,plan_id)=(%s,%s,%s)
        """, (Jsonb(evidence), Jsonb(criteria), workspace_id, project_id, plan_id))
        cursor.execute("SET LOCAL ROLE ar_evaluator")
        cursor.execute("""
            INSERT INTO ar.restricted_execution_bindings
                (workspace_id,project_id,plan_id,id,plan_sha256,baseline_version,candidate_version,
                 feature_names,input_sha256,evaluation_sha256,runtime_version,image_digest,max_seconds)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,120)
        """, (workspace_id, project_id, plan_id, comparison_id, plan_sha256, baseline["version_sha256"],
              candidate["version_sha256"], list(FEATURES), input_sha256, evaluation_sha256, _VERSION, _IMAGE_DIGEST))
    if not RestrictedTransport(connector, scope).attach_cohort(plan_id, comparison_id, rows, labels):
        raise RuntimeError("Could not attach the private synthetic cohort")
    return {
        "workspace_id": workspace_id, "project_id": project_id, "plan_id": plan_id,
        "comparison_id": comparison_id, "actor_id": actor_id,
        "workspace_version_sha256": candidate["version_sha256"], "objective": OBJECTIVE,
    }


if __name__ == "__main__":
    print(json.dumps(seed(os.environ["RECURSION_RESTRICTED_ACCEPTANCE_DSN"],
                          issuer=os.getenv("RECURSION_API_JWT_ISSUER", DEFAULT_JWT_ISSUER),
                          automatic=os.getenv("RECURSION_ACCEPTANCE_AUTOMATIC") == "1"), default=str))
