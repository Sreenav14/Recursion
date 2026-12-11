"""Fence one model revision and one independently approved object-v2 successor."""
from alembic import op

revision = "0092_object_model_feedback"
down_revision = "0091_reviewed_object_admission"
branch_labels = None
depends_on = None

_SIGNATURES = (
    "ar.object_revision_context(uuid,uuid,uuid)",
    "ar.next_object_model_revision(uuid,uuid,uuid)",
    "ar.queue_object_model_revision(uuid,uuid,uuid,uuid,uuid,text,text)",
    "ar.dismiss_object_model_revision(uuid,uuid,uuid,uuid)",
    "ar.lock_object_model_revision(uuid,uuid,uuid,uuid,text,bigint)",
    "ar.finish_object_model_revision(uuid,uuid,uuid,uuid,text,bigint,jsonb,text,text)",
    "ar.next_object_successor_review(uuid,uuid,uuid)",
    "ar.bind_object_successor(uuid,uuid,uuid,text,integer,text,bytea)",
    "ar.admit_object_successor(uuid,uuid)",
)


def upgrade():
    op.execute("""
    CREATE TABLE ar.object_model_revision_requests (
        workspace_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
        comparison_id uuid NOT NULL, evaluation_job_id uuid NOT NULL, job_id uuid NOT NULL,
        request_sha256 ar.sha256 NOT NULL,
        PRIMARY KEY(workspace_id,project_id,plan_id),
        UNIQUE(workspace_id,project_id,job_id),
        FOREIGN KEY(workspace_id,project_id,plan_id,comparison_id) REFERENCES ar.object_research_bindings,
        FOREIGN KEY(workspace_id,project_id,evaluation_job_id) REFERENCES ar.object_research_scores,
        FOREIGN KEY(workspace_id,project_id,job_id) REFERENCES ar.jobs
    );
    CREATE TABLE ar.object_model_revision_outcomes (
        workspace_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
        comparison_id uuid NOT NULL,
        manifest jsonb, proposal_sha256 ar.sha256, reason text,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(workspace_id,project_id,plan_id),
        FOREIGN KEY(workspace_id,project_id,plan_id,comparison_id) REFERENCES ar.object_research_bindings,
        CHECK ((manifest IS NOT NULL AND proposal_sha256 IS NOT NULL AND reason IS NULL)
            OR (manifest IS NULL AND proposal_sha256 IS NULL AND reason IS NOT NULL)),
        CHECK (manifest IS NULL OR (jsonb_typeof(manifest)='object' AND octet_length(manifest::text)<=48000)),
        CHECK (reason IS NULL OR reason ~ '^[a-z][a-z0-9_]{0,79}$')
    );
    """)
    for table in ("object_model_revision_requests", "object_model_revision_outcomes"):
        op.execute(f"""
        ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_owner ON ar.{table} TO CURRENT_USER
            USING(workspace_id=ar.workspace_context()) WITH CHECK(workspace_id=ar.workspace_context());
        CREATE TRIGGER immutable_object_revision BEFORE UPDATE OR DELETE ON ar.{table}
            FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
        REVOKE ALL ON ar.{table} FROM PUBLIC;
        """)
    op.execute("""CREATE POLICY object_revision_definer_read ON ar.objective_model_calls
        FOR SELECT TO CURRENT_USER USING (workspace_id=ar.workspace_context())""")
    op.execute(_CONTROL)
    op.execute(_SUCCESSOR)
    op.execute(_READ_FEEDBACK)
    op.execute("""REVOKE ALL ON FUNCTION ar.recover_object_model_revision(uuid,uuid),
        ar.object_child_matches_model(jsonb,jsonb,jsonb) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.recover_object_model_revision(uuid,uuid) TO ar_control;""")
    op.execute("REVOKE ALL ON FUNCTION " + ", ".join(_SIGNATURES) + " FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION " + ", ".join(_SIGNATURES[1:6]+_SIGNATURES[8:]) + " TO ar_control")
    op.execute("GRANT EXECUTE ON FUNCTION " + ", ".join(_SIGNATURES[6:8]) + " TO ar_evaluator")


_CONTROL = """
CREATE FUNCTION ar.object_revision_context(w uuid,p uuid,plan uuid)
RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT jsonb_build_object('plan_id',r.plan_id,'comparison_id',phase.comparison_id,
        'evaluation_job_id',scoring.id,'prior_version',b.candidate_version,'baseline_version',b.baseline_version,
        'baseline_workspace_sha256',baseline.value->>'workspace_sha256',
        'parent',parent.value,'editable_paths',(
            SELECT jsonb_agg(src.value->>'path' ORDER BY src.value->>'path')
            FROM jsonb_array_elements(parent.value->'files') src
            WHERE src.value->>'kind'='source' AND src.value->>'path' LIKE '%.py'),
        'approval_sha256',a.approval_sha256,'environment_sha256',env.environment->>'environment_sha256',
        'minimum_improvement',a.minimum_improvement,
        'baseline_receipt_sha256',score.baseline_receipt_sha256,'candidate_receipt_sha256',score.candidate_receipt_sha256,
        'result',jsonb_build_object('metric',score.metric,'k',score.k,'samples',score.samples,
            'direction',CASE WHEN score.k IS NULL THEN 'minimize' ELSE 'maximize' END,
            'baseline_score',score.baseline_score,'candidate_score',score.candidate_score,
            'candidate_minus_baseline',score.candidate_score-score.baseline_score,
            'improvement',CASE WHEN score.k IS NULL THEN score.baseline_score-score.candidate_score
                ELSE score.candidate_score-score.baseline_score END,
            'baseline_receipt_sha256',score.baseline_receipt_sha256,'candidate_receipt_sha256',score.candidate_receipt_sha256))
    FROM ar.object_evaluation_approvals a
    JOIN ar.research_runs r USING(workspace_id,project_id,plan_id)
    JOIN ar.restricted_auto_admissions user_approval USING(workspace_id,project_id,plan_id)
    JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
    JOIN ar.jobs investigation ON (investigation.workspace_id,investigation.project_id,investigation.id)
        =(r.workspace_id,r.project_id,r.investigation_job_id)
    JOIN ar.restricted_execution_phases phase
      ON (phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
         =(a.workspace_id,a.project_id,a.plan_id,a.comparison_id)
    JOIN ar.restricted_execution_bindings b
      ON (b.workspace_id,b.project_id,b.plan_id,b.id)=(a.workspace_id,a.project_id,a.plan_id,a.comparison_id)
    JOIN ar.object_research_bindings env
      ON (env.workspace_id,env.project_id,env.plan_id,env.comparison_id)=(a.workspace_id,a.project_id,a.plan_id,a.comparison_id)
    JOIN ar.benchmark_splits split
      ON (split.workspace_id,split.project_id,split.id)=(env.workspace_id,env.project_id,env.development_split_id)
    JOIN ar.jobs guest ON (guest.workspace_id,guest.project_id,guest.id)=(phase.workspace_id,phase.project_id,phase.execution_job_id)
    JOIN ar.restricted_execution_receipts receipt
      ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id,receipt.execution_fence)
         =(phase.workspace_id,phase.project_id,phase.execution_job_id,guest.fencing_token-1)
    JOIN ar.jobs scoring ON (scoring.workspace_id,scoring.project_id,scoring.id)
                         =(receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)
    JOIN ar.object_research_scores score
      ON (score.workspace_id,score.project_id,score.evaluation_job_id,score.evaluation_fence,
          score.baseline_receipt_sha256,score.candidate_receipt_sha256)
         =(receipt.workspace_id,receipt.project_id,scoring.id,scoring.fencing_token-1,
           receipt.baseline_receipt_sha256,receipt.candidate_receipt_sha256)
    JOIN LATERAL jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') parent
         ON parent.value->>'version_sha256'=b.candidate_version
    JOIN LATERAL jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') baseline
         ON baseline.value->>'version_sha256'=b.baseline_version
    WHERE w=ar.workspace_context() AND ar.sandbox_scope_active(w,p) AND (r.workspace_id,r.project_id)=(w,p)
      AND ($3 IS NULL OR r.plan_id=$3) AND phase.iteration=1 AND phase.approved_by=r.approved_by
      AND (r.plan_sha256,i.plan_sha256,b.plan_sha256)=(a.plan_sha256,a.plan_sha256,a.plan_sha256)
      AND b.execution_profile='research-python-v2' AND split.split='development' AND env.metric=score.metric
      AND i.plan->'python_evaluation_draft'='true'::jsonb
      AND (user_approval.plan_sha256,user_approval.deadline,user_approval.approved_by)
          =(r.plan_sha256,r.work_deadline,r.approved_by)
      AND user_approval.deadline>clock_timestamp()
      AND env.k IS NOT DISTINCT FROM score.k AND env.samples=score.samples
      AND scoring.status='succeeded' AND guest.status='succeeded' AND investigation.status='succeeded'
      AND receipt.pair#>>'{candidate,workspace_version_sha256}'=b.candidate_version
      AND receipt.pair#>>'{baseline,workspace_version_sha256}'=b.baseline_version
      AND investigation.payload->>'model_execution' IN ('local_development','verified_free','approved_budget')
      AND r.objective_review AND r.stage_limit>=4 AND r.control_state='running' AND r.work_deadline>clock_timestamp()
      AND NOT EXISTS (SELECT FROM ar.research_intakes n
          WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(w,p,r.plan_id))
      AND ar.object_profiles_live(w,p,r.plan_id,a.comparison_id)
      AND (CASE WHEN score.k IS NULL THEN score.baseline_score-score.candidate_score
                ELSE score.candidate_score-score.baseline_score END <= 0
        OR CASE WHEN score.k IS NULL THEN score.baseline_score-score.candidate_score
                ELSE score.candidate_score-score.baseline_score END < a.minimum_improvement)
      AND ($3 IS NOT NULL OR NOT EXISTS (SELECT FROM ar.object_model_revision_outcomes done
          WHERE (done.workspace_id,done.project_id,done.plan_id)=(w,p,r.plan_id)))
      AND ($3 IS NOT NULL OR NOT EXISTS (SELECT FROM ar.object_model_revision_requests request
          WHERE (request.workspace_id,request.project_id,request.plan_id)=(w,p,r.plan_id)))
    ORDER BY scoring.updated_at,r.plan_id LIMIT 1
$$;

CREATE FUNCTION ar.next_object_model_revision(w uuid,p uuid,plan uuid)
RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT ctx FROM (
      SELECT ar.object_revision_context(w,p,$3) AS ctx
    ) q
    WHERE pg_has_role(session_user,'ar_control','MEMBER')
      AND NOT EXISTS (SELECT FROM ar.object_model_revision_outcomes outcome
          WHERE (outcome.workspace_id,outcome.project_id,outcome.plan_id)=(w,p,(ctx->>'plan_id')::uuid))
$$;

CREATE FUNCTION ar.queue_object_model_revision(w uuid,p uuid,plan uuid,comparison uuid,score_job uuid,
    operation text,req_sha text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ctx jsonb; queued uuid;
BEGIN
    IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_control','MEMBER')
        OR operation IS NULL OR operation !~ '^object-research-v2-revision:[0-9a-f]{64}$'
        OR req_sha IS NULL OR req_sha !~ '^[0-9a-f]{64}$'
    THEN RETURN NULL; END IF;
    PERFORM 1 FROM ar.research_runs r WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,$3) FOR UPDATE;
    ctx:=ar.next_object_model_revision(w,p,$3);
    IF ctx IS NULL OR ctx->>'comparison_id' IS DISTINCT FROM comparison::text
       OR ctx->>'evaluation_job_id' IS DISTINCT FROM score_job::text THEN RETURN NULL; END IF;
    IF EXISTS (SELECT FROM ar.object_model_revision_requests x WHERE (x.workspace_id,x.project_id,x.plan_id)=(w,p,$3))
    THEN RETURN NULL; END IF;
    queued:=ar.enqueue_job(w,p,NULL,NULL,'object_research_v2_model_revision',operation,
        jsonb_build_object('plan_id',$3),0,clock_timestamp(),3);
    INSERT INTO ar.object_model_revision_requests VALUES(w,p,$3,comparison,score_job,queued,req_sha);
    RETURN queued;
END $$;

CREATE FUNCTION ar.dismiss_object_model_revision(w uuid,p uuid,plan uuid,comparison uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
    IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_control','MEMBER') THEN RETURN false; END IF;
    PERFORM 1 FROM ar.research_runs r WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,$3) FOR UPDATE;
    IF ar.next_object_model_revision(w,p,$3)->>'comparison_id' IS DISTINCT FROM comparison::text OR comparison IS NULL
       OR EXISTS (SELECT FROM ar.object_model_revision_requests x WHERE (x.workspace_id,x.project_id,x.plan_id)=(w,p,$3))
    THEN RETURN false; END IF;
    INSERT INTO ar.object_model_revision_outcomes(workspace_id,project_id,plan_id,comparison_id,reason)
      VALUES(w,p,$3,comparison,'parent_not_eligible_for_bounded_revision') ON CONFLICT DO NOTHING;
    RETURN FOUND;
END $$;

CREATE FUNCTION ar.lock_object_model_revision(w uuid,p uuid,plan uuid,job uuid,owner_name text,fence bigint)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ctx jsonb; auth jsonb;
BEGIN
    IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_control','MEMBER') THEN RETURN NULL; END IF;
    PERFORM 1 FROM ar.research_runs r WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,$3) FOR UPDATE;
    ctx:=ar.next_object_model_revision(w,p,$3);
    IF ctx IS NULL THEN RETURN NULL; END IF;
    SELECT jsonb_build_object('investigation_payload',goal.payload,'comparison_id',request.comparison_id,
        'evaluation_job_id',request.evaluation_job_id,'iteration',1,'request_sha256',request.request_sha256)
    INTO auth FROM ar.object_model_revision_requests request
    JOIN ar.jobs lease ON (lease.workspace_id,lease.project_id,lease.id)=(w,p,request.job_id)
    JOIN ar.research_runs r ON (r.workspace_id,r.project_id,r.plan_id)=(w,p,$3)
    JOIN ar.jobs goal ON (goal.workspace_id,goal.project_id,goal.id)=(w,p,r.investigation_job_id)
    WHERE (request.workspace_id,request.project_id,request.plan_id,request.job_id)=(w,p,$3,$4)
      AND request.comparison_id::text=ctx->>'comparison_id' AND request.evaluation_job_id::text=ctx->>'evaluation_job_id'
      AND lease.job_type='object_research_v2_model_revision' AND lease.payload->>'plan_id'=$3::text
      AND lease.status='running' AND lease.lease_owner=owner_name AND lease.fencing_token=fence
      AND lease.lease_until>clock_timestamp();
    RETURN auth;
END $$;


CREATE FUNCTION ar.recover_object_model_revision(w uuid,p uuid)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    WITH expired AS (
        SELECT j.id FROM ar.jobs j JOIN ar.object_model_revision_requests r
          ON (r.workspace_id,r.project_id,r.job_id)=(j.workspace_id,j.project_id,j.id)
        WHERE w=ar.workspace_context() AND (j.workspace_id,j.project_id)=(w,p)
          AND pg_has_role(session_user,'ar_control','MEMBER')
          AND j.job_type='object_research_v2_model_revision' AND j.status='running' AND j.lease_until<=clock_timestamp()
        ORDER BY j.lease_until,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
    ), recovered AS (
        UPDATE ar.jobs j SET status=CASE WHEN j.attempt_count<j.max_attempts THEN 'queued' ELSE 'failed' END,
            lease_owner=NULL,lease_until=NULL,fencing_token=j.fencing_token+1,last_error_code='object_revision_lease_expired',
            updated_at=clock_timestamp()
        WHERE (j.workspace_id,j.project_id)=(w,p) AND j.id=(SELECT id FROM expired) RETURNING j.id
    )
    SELECT EXISTS(SELECT FROM recovered)
$$;

CREATE FUNCTION ar.object_child_matches_model(parent jsonb,child jsonb,response jsonb)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
    WITH old_files AS (SELECT value FROM jsonb_array_elements(parent->'files')),
    new_files AS (SELECT value FROM jsonb_array_elements(child->'files')),
    edits AS (SELECT value FROM jsonb_array_elements(response->'edits')),
    changed AS (
        SELECT old.value AS before,new.value AS after FROM old_files old
        FULL JOIN new_files new ON old.value->>'path'=new.value->>'path'
        WHERE old.value IS DISTINCT FROM new.value
    )
    SELECT (SELECT count(*) FROM old_files)=(SELECT count(*) FROM new_files)
      AND (SELECT count(*) FROM changed) BETWEEN 1 AND 2
      AND (SELECT count(*) FROM changed)=(SELECT count(*) FROM edits)
      AND NOT EXISTS (SELECT FROM changed c WHERE c.before IS NULL OR c.after IS NULL
          OR c.before->>'kind'<>'source' OR c.before->>'path' NOT LIKE '%.py'
          OR c.before-ARRAY['sha256','content'] IS DISTINCT FROM c.after-ARRAY['sha256','content']
          OR NOT EXISTS (SELECT FROM edits e WHERE
              e.value->>'path'=c.before->>'path'
              AND e.value->>'parent_file_sha256'=c.before->>'sha256'
              AND e.value->>'content'=c.after->>'content'
              AND c.after->>'sha256'=encode(sha256(convert_to(c.after->>'content','UTF8')),'hex')))
$$;

CREATE FUNCTION ar.finish_object_model_revision(w uuid,p uuid,plan uuid,job uuid,owner_name text,fence bigint,
    child jsonb,proposal_sha text,stop_reason text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ctx jsonb; auth jsonb;
BEGIN
    auth:=ar.lock_object_model_revision(w,p,$3,$4,owner_name,fence);
    IF auth IS NULL THEN RETURN false; END IF;
    ctx:=ar.next_object_model_revision(w,p,$3);
    IF child IS NOT NULL AND (
        child->>'parent_sha256' IS DISTINCT FROM ctx->>'prior_version'
        OR child->>'version_sha256' IS NULL OR child->>'version_sha256' !~ '^[0-9a-f]{64}$'
        OR child->>'version_sha256' IN (ctx->>'prior_version',ctx->>'baseline_version')
        OR child->>'workspace_sha256' IS NULL OR child->>'workspace_sha256' !~ '^[0-9a-f]{64}$'
        OR child->>'workspace_sha256' IN (ctx->'parent'->>'workspace_sha256',ctx->>'baseline_workspace_sha256')
        OR child->>'execution_status' IS DISTINCT FROM 'awaiting_isolated_runner'
        OR child->>'entrypoint' IS DISTINCT FROM ctx->'parent'->>'entrypoint'
        OR child->'design' IS DISTINCT FROM ctx->'parent'->'design'
        OR NOT EXISTS (SELECT FROM ar.objective_model_calls calls JOIN ar.jobs j
            ON (j.workspace_id,j.project_id,j.id)=(w,p,$4)
            WHERE (calls.workspace_id,calls.project_id,calls.plan_id,calls.operation)
                =(w,p,$3,j.operation_key)
              AND calls.request_sha256=auth->>'request_sha256'
              AND calls.settled_at IS NOT NULL AND calls.result->>'action'='revise'
              AND ar.object_child_matches_model(ctx->'parent',child,calls.result))
    ) THEN RETURN false; END IF;
    IF NOT ar.finish_job(w,p,$4,owner_name,fence,'succeeded',NULL) THEN RETURN false; END IF;
    INSERT INTO ar.object_model_revision_outcomes(workspace_id,project_id,plan_id,comparison_id,manifest,proposal_sha256,reason)
    VALUES(w,p,$3,(auth->>'comparison_id')::uuid,child,proposal_sha,stop_reason);
    RETURN true;
END $$;
"""


_SUCCESSOR = """
CREATE FUNCTION ar.next_object_successor_review(w uuid,p uuid,plan uuid)
RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT jsonb_build_object('plan_id',outcome.plan_id,'original_comparison_id',outcome.comparison_id,
        'manifest',outcome.manifest,'proposal_sha256',outcome.proposal_sha256,'baseline_profile',baseline.profile,
        'baseline_revision',baseline.revision,'baseline_contract_sha256',baseline.contract_sha256,
        'template_profile',ar.approved_execution_profile(w,p,baseline.profile,baseline.revision))
    FROM ar.object_model_revision_outcomes outcome
    JOIN ar.object_research_bindings b
      ON (b.workspace_id,b.project_id,b.plan_id,b.comparison_id)
         =(outcome.workspace_id,outcome.project_id,outcome.plan_id,outcome.comparison_id)
    JOIN ar.execution_profiles baseline
      ON (baseline.workspace_id,baseline.project_id,baseline.profile,baseline.revision,baseline.contract_sha256)
         =(w,p,b.baseline_profile,b.baseline_revision,b.baseline_contract_sha256)
    WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER')
      AND (outcome.workspace_id,outcome.project_id)=(w,p) AND ($3 IS NULL OR outcome.plan_id=$3)
      AND outcome.manifest IS NOT NULL AND ar.object_revision_context(w,p,outcome.plan_id) IS NOT NULL
      AND NOT EXISTS (SELECT FROM ar.restricted_successor_bindings s
        WHERE (s.workspace_id,s.project_id,s.plan_id)=(w,p,outcome.plan_id))
    ORDER BY outcome.created_at,outcome.plan_id LIMIT 1
$$;

CREATE FUNCTION ar.bind_object_successor(w uuid,p uuid,plan uuid,profile_slug text,profile_revision integer,
    profile_sha text,manifest_bytes bytea)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE proof jsonb; base jsonb; child jsonb; first_id uuid; next_id uuid:=gen_random_uuid();
    excluded constant text[]:=ARRAY['profile','revision','contract_sha256','workspace_manifest_id',
        'workspace_manifest_sha256','registered_by','registered_at','approved_by','approved_at'];
BEGIN
    IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
        OR coalesce(octet_length(manifest_bytes),0) NOT BETWEEN 1 AND 48000 THEN RETURN false; END IF;
    PERFORM 1 FROM ar.research_runs r WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,$3) FOR UPDATE;
    proof:=ar.next_object_successor_review(w,p,$3);
    IF proof IS NULL THEN RETURN false; END IF;
    first_id:=(proof->>'original_comparison_id')::uuid;
    base:=proof->'template_profile';
    child:=ar.approved_execution_profile(w,p,profile_slug,profile_revision);
    IF base IS NULL OR child IS NULL OR base-excluded IS DISTINCT FROM child-excluded
        OR child->>'contract_sha256' IS DISTINCT FROM profile_sha
        OR child->>'registered_by' IS NOT DISTINCT FROM child->>'approved_by'
        OR child->>'workspace_manifest_sha256' IS DISTINCT FROM encode(sha256(manifest_bytes),'hex')
        OR proof->'manifest' IS DISTINCT FROM convert_from(manifest_bytes,'UTF8')::jsonb
        OR (child->'environment_sha256',child->'workspace_manifest_id')
             IS NOT DISTINCT FROM (base->'environment_sha256',base->'workspace_manifest_id')
    THEN RETURN false; END IF;
    INSERT INTO ar.restricted_execution_bindings(workspace_id,project_id,plan_id,id,plan_sha256,
        baseline_version,candidate_version,feature_names,input_sha256,evaluation_sha256,runtime_version,
        image_digest,max_seconds,execution_profile)
    SELECT w,p,$3,next_id,b.plan_sha256,b.baseline_version,proof->'manifest'->>'version_sha256',
        b.feature_names,b.input_sha256,b.evaluation_sha256,b.runtime_version,b.image_digest,b.max_seconds,b.execution_profile
    FROM ar.restricted_execution_bindings b
    WHERE (b.workspace_id,b.project_id,b.plan_id,b.id)=(w,p,$3,first_id);
    IF NOT FOUND THEN RETURN false; END IF;
    INSERT INTO ar.object_research_bindings(workspace_id,project_id,plan_id,comparison_id,
        baseline_profile,baseline_revision,baseline_contract_sha256,candidate_profile,candidate_revision,candidate_contract_sha256,
        environment,feature_object,case_object,development_split_id,samples,metric,k)
    SELECT w,p,$3,next_id,b.baseline_profile,b.baseline_revision,b.baseline_contract_sha256,
        profile_slug,profile_revision,profile_sha,b.environment,b.feature_object,b.case_object,b.development_split_id,
        b.samples,b.metric,b.k
    FROM ar.object_research_bindings b
    WHERE (b.workspace_id,b.project_id,b.plan_id,b.comparison_id)=(w,p,$3,first_id);
    INSERT INTO ar.restricted_successor_bindings(workspace_id,project_id,plan_id,first_comparison_id,next_comparison_id)
      VALUES(w,p,$3,first_id,next_id);
    RETURN true;
END $$;

CREATE FUNCTION ar.admit_object_successor(w uuid,p uuid)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE choice record; execute_job uuid; started timestamptz;
BEGIN
    IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_control','MEMBER') THEN RETURN NULL; END IF;
    SELECT r.plan_id,s.next_comparison_id,a.approved_by,a.deadline,least(a.max_execution_seconds,b.max_seconds) AS seconds
    INTO choice FROM ar.restricted_successor_bindings s
    JOIN ar.object_model_revision_outcomes o USING(workspace_id,project_id,plan_id)
    JOIN ar.research_runs r USING(workspace_id,project_id,plan_id)
    JOIN ar.restricted_auto_admissions a USING(workspace_id,project_id,plan_id)
    JOIN ar.restricted_execution_bindings b
      ON (b.workspace_id,b.project_id,b.plan_id,b.id)=(s.workspace_id,s.project_id,s.plan_id,s.next_comparison_id)
    WHERE (r.workspace_id,r.project_id)=(w,p) AND o.comparison_id=s.first_comparison_id
      AND b.execution_profile='research-python-v2' AND o.manifest->>'version_sha256'=b.candidate_version
      AND a.deadline>clock_timestamp()+interval '10 seconds' AND (a.deadline,a.approved_by,a.plan_sha256)
            =(r.work_deadline,r.approved_by,r.plan_sha256)
      AND ar.object_revision_context(w,p,r.plan_id) IS NOT NULL
      AND ar.object_runtime_ready(w,p,r.plan_id,s.next_comparison_id)
      AND NOT EXISTS (SELECT FROM ar.restricted_execution_phases newer
          WHERE (newer.workspace_id,newer.project_id,newer.plan_id,newer.iteration)=(w,p,r.plan_id,2))
    ORDER BY a.deadline,r.plan_id LIMIT 1 FOR UPDATE OF r SKIP LOCKED;
    IF NOT FOUND THEN RETURN NULL; END IF;
    started:=clock_timestamp();
    execute_job:=ar.enqueue_job(w,p,NULL,NULL,'restricted_candidate_execute',
        'research:'||choice.plan_id::text||':restricted:'||choice.next_comparison_id::text,
        jsonb_build_object('comparison_id',choice.next_comparison_id),0,started,1);
    INSERT INTO ar.restricted_execution_phases(workspace_id,project_id,plan_id,iteration,comparison_id,approved_by,
        execution_job_id,created_at,deadline)
    VALUES(w,p,choice.plan_id,2,choice.next_comparison_id,choice.approved_by,execute_job,started,
        least(choice.deadline,started+make_interval(secs=>choice.seconds)));
    RETURN execute_job;
END $$;

ALTER FUNCTION ar.claim_object_research(uuid,uuid,text,integer,boolean) RENAME TO claim_object_research_original;
REVOKE ALL ON FUNCTION ar.claim_object_research_original(uuid,uuid,text,integer,boolean) FROM PUBLIC,ar_execution,ar_evaluator;
CREATE FUNCTION ar.claim_object_research(w uuid,p uuid,claimant text,seconds integer,evaluating boolean)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE claimed jsonb; child jsonb;
BEGIN
    claimed:=ar.claim_object_research_original(w,p,claimant,seconds,evaluating);
    IF claimed IS NULL OR claimed->'candidate' IS DISTINCT FROM 'null'::jsonb THEN RETURN claimed; END IF;
    SELECT o.manifest INTO child FROM ar.restricted_successor_bindings s
    JOIN ar.object_model_revision_outcomes o USING(workspace_id,project_id,plan_id)
    JOIN ar.restricted_execution_bindings b
       ON (b.workspace_id,b.project_id,b.plan_id,b.id)=(s.workspace_id,s.project_id,s.plan_id,s.next_comparison_id)
    WHERE (s.workspace_id,s.project_id,s.plan_id,s.next_comparison_id) =
          (w,p,(claimed->>'plan_id')::uuid,(claimed->>'comparison_id')::uuid)
      AND b.execution_profile='research-python-v2' AND o.manifest->>'version_sha256'=b.candidate_version
      AND o.manifest->>'parent_sha256' IS NOT NULL;
    IF child IS NULL THEN RAISE EXCEPTION 'exact object successor manifest missing'; END IF;
    RETURN jsonb_set(claimed,'{candidate}',child);
END $$;
REVOKE ALL ON FUNCTION ar.claim_object_research(uuid,uuid,text,integer,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.claim_object_research(uuid,uuid,text,integer,boolean) TO ar_execution,ar_evaluator;
"""


def downgrade():
    op.execute("""
        ALTER TABLE ar.object_model_revision_requests NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.object_model_revision_outcomes NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.object_model_revision_requests) OR EXISTS (SELECT FROM ar.object_model_revision_outcomes)
                THEN RAISE EXCEPTION 'preserve object model and experiment history'; END IF;
        END $$;
        DROP FUNCTION ar.claim_object_research(uuid,uuid,text,integer,boolean);
        ALTER FUNCTION ar.claim_object_research_original(uuid,uuid,text,integer,boolean) RENAME TO claim_object_research;
        GRANT EXECUTE ON FUNCTION ar.claim_object_research(uuid,uuid,text,integer,boolean) TO ar_execution,ar_evaluator;
    """)
    for signature in reversed(_SIGNATURES):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("DROP FUNCTION ar.recover_object_model_revision(uuid,uuid), ar.object_child_matches_model(jsonb,jsonb,jsonb)")
    op.execute("DROP FUNCTION ar.read_object_feedback_history(uuid,uuid,uuid,uuid)")
    op.execute("DROP POLICY object_revision_definer_read ON ar.objective_model_calls")
    op.execute("DROP TABLE ar.object_model_revision_outcomes,ar.object_model_revision_requests")

_READ_FEEDBACK = """
CREATE FUNCTION ar.read_object_feedback_history(w uuid,p uuid,plan uuid,comparison uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    WITH state AS (
        SELECT phase.iteration,phase.deadline,ex.status AS execution_status,ev.status AS scoring_status,
            r.work_deadline,r.stage_limit,r.control_state,approval.minimum_improvement,
            CASE WHEN score.k IS NULL THEN score.baseline_score-score.candidate_score
                 ELSE score.candidate_score-score.baseline_score END AS improvement,
            outcome.manifest->>'version_sha256' AS child, outcome.reason AS stop_reason,
            revision.status AS revision_status
        FROM ar.restricted_execution_phases phase
        JOIN ar.research_runs r USING(workspace_id,project_id,plan_id)
        JOIN ar.object_evaluation_approvals approval USING(workspace_id,project_id,plan_id)
        JOIN ar.object_research_bindings objects
          ON (objects.workspace_id,objects.project_id,objects.plan_id,objects.comparison_id)
             =(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
        LEFT JOIN ar.restricted_successor_bindings successor
          ON (successor.workspace_id,successor.project_id,successor.plan_id,successor.next_comparison_id)
             =(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
        JOIN ar.jobs ex ON (ex.workspace_id,ex.project_id,ex.id)=(phase.workspace_id,phase.project_id,phase.execution_job_id)
        LEFT JOIN ar.restricted_execution_receipts receipt
          ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id,receipt.execution_fence)
             =(phase.workspace_id,phase.project_id,ex.id,ex.fencing_token-1)
        LEFT JOIN ar.jobs ev ON (ev.workspace_id,ev.project_id,ev.id)
                            =(receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)
        LEFT JOIN ar.object_research_scores score ON ev.status='succeeded' AND ex.status='succeeded'
          AND (score.workspace_id,score.project_id,score.evaluation_job_id,score.evaluation_fence,
               score.baseline_receipt_sha256,score.candidate_receipt_sha256)
              =(receipt.workspace_id,receipt.project_id,ev.id,ev.fencing_token-1,
                receipt.baseline_receipt_sha256,receipt.candidate_receipt_sha256)
        LEFT JOIN ar.object_model_revision_outcomes outcome
          ON (outcome.workspace_id,outcome.project_id,outcome.plan_id,outcome.comparison_id)
             =(approval.workspace_id,approval.project_id,approval.plan_id,approval.comparison_id)
        LEFT JOIN ar.object_model_revision_requests request
          ON (request.workspace_id,request.project_id,request.plan_id,request.comparison_id)
             =(approval.workspace_id,approval.project_id,approval.plan_id,approval.comparison_id)
        LEFT JOIN ar.jobs revision
          ON (revision.workspace_id,revision.project_id,revision.id)=(request.workspace_id,request.project_id,request.job_id)
        WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
          AND (phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)=(w,p,$3,$4)
          AND ((phase.iteration=1 AND approval.comparison_id=phase.comparison_id)
               OR (phase.iteration=2 AND approval.comparison_id=successor.first_comparison_id))
    )
    SELECT CASE
      WHEN improvement IS NULL AND iteration=2 AND
           (execution_status IN ('failed','cancelled') OR scoring_status IN ('failed','cancelled')
               OR deadline <= statement_timestamp())
        THEN jsonb_build_object('action','revision_failed','reason','second_round_not_independently_scored')
      WHEN improvement IS NULL THEN NULL
      WHEN improvement>0 AND improvement>=minimum_improvement
        THEN jsonb_build_object('action','keep_candidate','reason','development_improvement_threshold_met')
      WHEN iteration=2
        THEN jsonb_build_object('action','retain_baseline','reason','iteration_limit_without_threshold_improvement')
      WHEN child IS NOT NULL
        THEN jsonb_build_object('action','revision_proposed','reason','awaiting_or_completed_independent_child_admission',
                                'candidate_version_sha256',child)
      WHEN stop_reason IS NOT NULL
        THEN jsonb_build_object('action','retain_baseline','reason',
            CASE WHEN stop_reason IN ('model_budget_reached','provider_rate_limited','parent_not_eligible_for_bounded_revision')
                 THEN stop_reason ELSE 'no_admissible_model_revision' END)
      WHEN revision_status IN ('failed','cancelled')
        THEN jsonb_build_object('action','revision_failed','reason','revision_request_not_completed')
      WHEN stage_limit<4 OR work_deadline<=statement_timestamp() OR control_state='cancelled'
        THEN jsonb_build_object('action','retain_baseline','reason','revision_not_authorized_or_time_expired')
      ELSE jsonb_build_object('action','revision_pending','reason','waiting_for_revision_worker')
    END FROM state
$$;
REVOKE ALL ON FUNCTION ar.read_object_feedback_history(uuid,uuid,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.read_object_feedback_history(uuid,uuid,uuid,uuid) TO ar_control;
"""
