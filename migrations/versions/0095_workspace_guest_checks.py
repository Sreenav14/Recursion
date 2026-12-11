"""Scoped workspace-only checks on the existing fenced execution queue."""
from alembic import op


revision = "0095_workspace_guest_checks"
down_revision = "0094_python_runtime_claims"
branch_labels = None
depends_on = None

_SIGNATURES = (
    "ar.workspace_guest_check_allowed(uuid,uuid,uuid,text,text)",
    "ar.enqueue_workspace_guest_check(uuid,uuid,uuid,text,text,text,bytea,jsonb)",
    "ar.claim_workspace_guest_check(uuid,uuid,text,integer,text)",
    "ar.active_workspace_guest_check(uuid,uuid,uuid,text,bigint)",
    "ar.finish_workspace_guest_check(uuid,uuid,uuid,text,bigint,jsonb,text)",
    "ar.read_workspace_guest_checks(uuid,uuid,uuid)",
    "ar.claim_workspace_guest_cleanup(uuid,uuid,text)",
    "ar.active_workspace_guest_cleanup(uuid,uuid,uuid,text,bigint)",
    "ar.finish_workspace_guest_cleanup(uuid,uuid,uuid,text,bigint,boolean)",
)

_SQL = """
CREATE TABLE ar.workspace_guest_checks (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    plan_id uuid NOT NULL,
    job_id uuid NOT NULL,
    runtime_sha256 ar.sha256 NOT NULL,
    version_sha256 ar.sha256 NOT NULL,
    environment_sha256 ar.sha256 NOT NULL,
    environment jsonb NOT NULL,
    manifest jsonb NOT NULL,
    operation text NOT NULL CHECK (operation IN ('python_syntax','python_development_tests')),
    paths jsonb NOT NULL CHECK (jsonb_typeof(paths)='array'),
    deadline timestamptz NOT NULL,
    checked_by name NOT NULL DEFAULT session_user,
    receipt jsonb,
    cleanup_owner text,
    cleanup_until timestamptz,
    PRIMARY KEY(workspace_id,project_id,job_id),
    UNIQUE(workspace_id,project_id,plan_id,version_sha256,operation),
    FOREIGN KEY(workspace_id,project_id,plan_id) REFERENCES ar.research_runs(workspace_id,project_id,plan_id),
    FOREIGN KEY(workspace_id,project_id,job_id) REFERENCES ar.jobs(workspace_id,project_id,id),
    CHECK (octet_length(environment::text)<=36000 AND octet_length(manifest::text)<=48000),
    CHECK (receipt IS NULL OR (jsonb_typeof(receipt)='object' AND octet_length(receipt::text)<=4096)),
    CHECK ((cleanup_owner IS NULL)=(cleanup_until IS NULL))
);
ALTER TABLE ar.workspace_guest_checks ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.workspace_guest_checks FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_guest_definer ON ar.workspace_guest_checks TO CURRENT_USER
    USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
REVOKE ALL ON ar.workspace_guest_checks FROM PUBLIC;

CREATE FUNCTION ar.workspace_guest_check_allowed(w uuid,p uuid,plan uuid,runtime text,image text)
RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT coalesce($1=ar.workspace_context() AND ar.sandbox_scope_active($1,$2)
        AND EXISTS (SELECT FROM ar.research_runs r
             JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
             JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=($1,$2,r.plan_id)
             JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=($1,$2,r.investigation_job_id)
          WHERE (r.workspace_id,r.project_id,r.plan_id)=($1,$2,$3)
            AND r.objective_review AND r.control_state='running' AND r.stage_limit>=4
            AND i.plan_sha256=r.plan_sha256 AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
            AND a.deadline>clock_timestamp()
            AND i.plan->'generate_workspace'='true'::jsonb AND j.status='succeeded'
            AND j.payload->'automatic_restricted_execution'='true'::jsonb
            AND NOT EXISTS (SELECT FROM ar.research_intakes s WHERE
                     (s.workspace_id,s.project_id,s.supersedes_plan_id)=($1,$2,$3)))
        AND (SELECT count(*)=1 AND bool_and(c.runtime_sha256=$4 AND c.manifest->>'language'='python'
                       AND c.manifest->>'platform'='linux/amd64' AND c.manifest->>'adapter'='research-python-v2'
                       AND c.manifest->'capabilities' ? 'run')
             FROM ar.resolve_runtime_catalog($1,$2,$5) c),false)
$$;

CREATE FUNCTION ar.enqueue_workspace_guest_check(w uuid,p uuid,plan uuid,runtime text,version text,
    operation_name text, environment_bytes bytea, selected_paths jsonb)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE env jsonb; env_digest text; source jsonb; deadline_at timestamptz; job uuid; n integer;
BEGIN
    IF $1 IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
        OR $4 IS NULL OR $4 !~ '^[a-f0-9]{64}$' OR $5 IS NULL OR $5 !~ '^[a-f0-9]{64}$'
        OR $6 IS NULL OR $6 NOT IN ('python_syntax','python_development_tests')
        OR coalesce(octet_length($7),0) NOT BETWEEN 2 AND 32000
        OR jsonb_typeof($8) IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
    env:=convert_from($7,'UTF8')::jsonb;
    env_digest:=encode(sha256($7),'hex');
    IF jsonb_typeof(env) IS DISTINCT FROM 'object' OR env->>'profile' IS DISTINCT FROM 'research-environment-v2'
       OR env->>'workspace_id' IS DISTINCT FROM $1::text OR env->>'project_id' IS DISTINCT FROM $2::text
       OR env->>'network' IS DISTINCT FROM 'none' OR env->'datasets' IS DISTINCT FROM '[]'::jsonb
       OR env->>'image_ref' IS NULL OR env ? 'environment_sha256'
       OR coalesce(env#>>'{resources,wall_seconds}','') !~ '^[1-9][0-9]?$'
       OR (env#>>'{resources,wall_seconds}')::integer>60
       OR NOT ar.workspace_guest_check_allowed($1,$2,$3,$4,env->>'image_ref')
       THEN RETURN NULL; END IF;
    SELECT r.work_deadline INTO deadline_at FROM ar.research_runs r
       WHERE (r.workspace_id,r.project_id,r.plan_id)=($1,$2,$3) FOR UPDATE;
    IF deadline_at IS NULL OR deadline_at<=clock_timestamp()+interval '10 seconds' THEN RETURN NULL; END IF;
    SELECT x.job_id INTO job FROM ar.workspace_guest_checks x
       WHERE (x.workspace_id,x.project_id,x.plan_id,x.version_sha256,x.operation)=($1,$2,$3,$5,$6)
         AND x.environment_sha256=env_digest AND x.paths=$8 AND x.runtime_sha256=$4;
    IF FOUND THEN RETURN job; END IF;
    IF EXISTS (SELECT FROM ar.workspace_guest_checks x WHERE (x.workspace_id,x.project_id,x.plan_id,
       x.version_sha256,x.operation)=($1,$2,$3,$5,$6)) OR
       (SELECT count(*) FROM ar.workspace_guest_checks x WHERE (x.workspace_id,x.project_id,x.plan_id)=($1,$2,$3))>=2
       THEN RETURN NULL; END IF;
    SELECT count(*),jsonb_agg(m.item)->0 INTO n,source FROM ar.research_runs r
       CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN
         jsonb_typeof(r.investigation_evidence->'experimental_workspaces')='array'
         THEN r.investigation_evidence->'experimental_workspaces' ELSE '[]'::jsonb END) m(item)
       WHERE (r.workspace_id,r.project_id,r.plan_id)=($1,$2,$3) AND m.item->>'version_sha256'=$5;
    IF n<>1 OR octet_length(source::text)>48000 OR jsonb_typeof(source->'files') IS DISTINCT FROM 'array'
       OR jsonb_array_length($8) NOT BETWEEN 1 AND 12
       OR (SELECT count(DISTINCT x.value) FROM jsonb_array_elements($8) x(value))<>jsonb_array_length($8)
       OR EXISTS (
           SELECT FROM jsonb_array_elements_text($8) x(path)
           WHERE x.path !~ '^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*[.]py$'
              OR NOT EXISTS (SELECT FROM jsonb_array_elements(source->'files') file(item)
                  WHERE file.item->>'path'=x.path AND (file.item->>'kind'='test'
                       OR ($6='python_syntax' AND file.item->>'kind'='source'))))
       THEN RETURN NULL; END IF;
    job:=ar.enqueue_job($1,$2,NULL,NULL,'workspace_guest_check','workspace-check:'||$3||':'||$5||':'||$6,
                        jsonb_build_object('plan_id',$3,'version_sha256',$5,'operation',$6),0,clock_timestamp(),1);
    INSERT INTO ar.workspace_guest_checks(workspace_id,project_id,plan_id,job_id,runtime_sha256,version_sha256,
        environment_sha256,environment,manifest,operation,paths,deadline)
    VALUES($1,$2,$3,job,$4,$5,env_digest,env||jsonb_build_object('environment_sha256',env_digest),
        source,$6,$8,deadline_at);
    RETURN job;
END $$;

CREATE FUNCTION ar.claim_workspace_guest_check(w uuid,p uuid,claimant text,seconds integer,image text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE picked record;
BEGIN
    IF $1 IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_execution','MEMBER')
        OR coalesce(length(btrim($3)),0) NOT BETWEEN 1 AND 128
        OR $4 IS NULL OR $4 NOT BETWEEN 5 AND 600 OR $5 IS NULL THEN RETURN NULL; END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended($1::text||':'||$2::text, 14415)) THEN RETURN NULL; END IF;
    UPDATE ar.jobs j SET status='failed',last_error_code='workspace_check_deadline',updated_at=clock_timestamp()
    FROM ar.workspace_guest_checks x WHERE (j.workspace_id,j.project_id,j.id)=($1,$2,x.job_id)
       AND (x.workspace_id,x.project_id)=($1,$2) AND j.status='queued' AND x.deadline<=clock_timestamp();
    IF EXISTS (SELECT FROM ar.workspace_guest_checks x
       JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(x.workspace_id,x.project_id,x.job_id)
       WHERE (x.workspace_id,x.project_id)=($1,$2) AND j.status IN ('running','reconciling')) THEN RETURN NULL; END IF;
    SELECT j.id,j.fencing_token+1 AS fence,x.deadline,x.manifest,x.version_sha256,x.environment,
        x.environment_sha256,x.operation,x.paths INTO picked
    FROM ar.workspace_guest_checks x
    JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(x.workspace_id,x.project_id,x.job_id)
    WHERE (x.workspace_id,x.project_id)=($1,$2) AND j.job_type='workspace_guest_check'
        AND j.status='queued' AND j.attempt_count=0 AND j.max_attempts=1 AND x.deadline>clock_timestamp()
        AND x.environment->>'image_ref'=$5
        AND ar.workspace_guest_check_allowed($1,$2,x.plan_id,x.runtime_sha256,x.environment->>'image_ref')
    ORDER BY j.created_at,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
    IF NOT FOUND THEN RETURN NULL; END IF;
    UPDATE ar.jobs j SET status='running',attempt_count=1,lease_owner=$3,fencing_token=picked.fence,
        lease_until=least(picked.deadline,clock_timestamp()+make_interval(secs=>$4)),updated_at=clock_timestamp()
    WHERE (j.workspace_id,j.project_id,j.id)=($1,$2,picked.id);
    RETURN to_jsonb(picked);
END $$;

CREATE FUNCTION ar.active_workspace_guest_check(w uuid,p uuid,job uuid,claimant text,fence bigint)
RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT coalesce($1=ar.workspace_context() AND pg_has_role(session_user,'ar_execution','MEMBER') AND EXISTS (
        SELECT FROM ar.workspace_guest_checks x
        JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(x.workspace_id,x.project_id,x.job_id)
        WHERE (x.workspace_id,x.project_id,x.job_id)=($1,$2,$3) AND j.job_type='workspace_guest_check'
          AND j.status='running' AND j.lease_owner=$4 AND j.fencing_token=$5
          AND x.deadline>clock_timestamp() AND j.lease_until>clock_timestamp()
          AND ar.workspace_guest_check_allowed($1,$2,x.plan_id,x.runtime_sha256,x.environment->>'image_ref')),false)
$$;

CREATE FUNCTION ar.finish_workspace_guest_check(w uuid,p uuid,job uuid,claimant text,fence bigint,body jsonb,error_code text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE x ar.workspace_guest_checks;
BEGIN
    IF $1 IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_execution','MEMBER')
        OR ($6 IS NULL)=($7 IS NULL) THEN RETURN false; END IF;
    SELECT c.* INTO x FROM ar.workspace_guest_checks c JOIN ar.jobs j
        ON (j.workspace_id,j.project_id,j.id)=(c.workspace_id,c.project_id,c.job_id)
        WHERE (c.workspace_id,c.project_id,c.job_id)=($1,$2,$3)
          AND j.job_type='workspace_guest_check' AND j.status='running' AND j.lease_owner=$4
          AND j.fencing_token=$5 AND j.lease_until>clock_timestamp()
        FOR UPDATE OF c,j;
    IF NOT FOUND THEN RETURN false; END IF;
    IF $6 IS NOT NULL THEN
        IF NOT ar.active_workspace_guest_check($1,$2,$3,$4,$5) OR jsonb_typeof($6) IS DISTINCT FROM 'object'
           OR octet_length($6::text)>4096 OR NOT $6 ?& ARRAY['version_sha256','environment_sha256','image_digest',
                  'operation','paths','status','exit_code','console_size_bytes','console_sha256','command_sha256']
           OR $6-ARRAY['version_sha256','environment_sha256','image_digest','operation','paths','status',
                   'exit_code','console_size_bytes','console_sha256','command_sha256'] <> '{}'::jsonb
           OR $6->>'version_sha256' IS DISTINCT FROM x.version_sha256::text
           OR $6->>'environment_sha256' IS DISTINCT FROM x.environment_sha256::text
           OR $6->>'image_digest' IS DISTINCT FROM x.environment->>'image_digest'
           OR $6->>'operation' IS DISTINCT FROM x.operation OR $6->'paths' IS DISTINCT FROM x.paths
           OR coalesce($6->>'status','') NOT IN ('passed','failed','no_tests_collected')
           OR coalesce($6->>'exit_code','') !~ '^-?[0-9]{1,3}$'
           OR coalesce($6->>'console_size_bytes','') !~ '^[0-9]{1,4}$'
           OR ($6->>'console_size_bytes')::integer>4096
           OR coalesce($6->>'console_sha256','') !~ '^[a-f0-9]{64}$'
           OR coalesce($6->>'command_sha256','') !~ '^[a-f0-9]{64}$'
           OR ($6->>'status'='passed') <> ($6->>'exit_code'='0')
           OR ($6->>'status'='no_tests_collected' AND (x.operation<>'python_development_tests' OR $6->>'exit_code'<>'5'))
           THEN RETURN false; END IF;
    ELSIF $7 NOT IN ('workspace_check_interrupted','workspace_check_timed_out','workspace_check_invalid',
                            'workspace_check_runtime_failed','runtime_readiness_unconfirmed') THEN RETURN false;
    END IF;
    IF NOT ar.finish_job($1,$2,$3,$4,$5,CASE WHEN $6 IS NULL THEN 'failed' ELSE 'succeeded' END,$7)
       THEN RETURN false; END IF;
    UPDATE ar.workspace_guest_checks c SET receipt=$6 WHERE (c.workspace_id,c.project_id,c.job_id)=($1,$2,$3);
    RETURN true;
END $$;

CREATE FUNCTION ar.read_workspace_guest_checks(w uuid,p uuid,plan uuid)
RETURNS SETOF jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT jsonb_build_object('job_id',x.job_id,'version_sha256',x.version_sha256,'operation',x.operation,
        'status',j.status,'error',j.last_error_code,'receipt',x.receipt)
    FROM ar.workspace_guest_checks x JOIN ar.jobs j
        ON (j.workspace_id,j.project_id,j.id)=(x.workspace_id,x.project_id,x.job_id)
    WHERE $1=ar.workspace_context() AND ar.sandbox_scope_active($1,$2)
      AND pg_has_role(session_user,'ar_control','MEMBER')
      AND (x.workspace_id,x.project_id,x.plan_id)=($1,$2,$3)
    ORDER BY j.created_at,j.id LIMIT 2
$$;

CREATE FUNCTION ar.claim_workspace_guest_cleanup(w uuid,p uuid,claimant text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE picked record;
BEGIN
    IF $1 IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_execution','MEMBER')
       OR coalesce(length(btrim($3)),0) NOT BETWEEN 1 AND 128 THEN RETURN NULL; END IF;
    SELECT j.id,j.fencing_token+1 AS fence INTO picked
    FROM ar.workspace_guest_checks x JOIN ar.jobs j
        ON (j.workspace_id,j.project_id,j.id)=(x.workspace_id,x.project_id,x.job_id)
    WHERE (x.workspace_id,x.project_id)=($1,$2) AND j.job_type='workspace_guest_check' AND j.attempt_count=1
       AND ((j.status='running' AND j.lease_until<=clock_timestamp()) OR
            (j.status='reconciling' AND (x.cleanup_until IS NULL OR x.cleanup_until<=clock_timestamp())))
    ORDER BY j.updated_at,j.id LIMIT 1 FOR UPDATE OF j,x SKIP LOCKED;
    IF NOT FOUND THEN RETURN NULL; END IF;
    UPDATE ar.jobs j SET status='reconciling',lease_owner=NULL,lease_until=NULL,fencing_token=picked.fence,
        last_error_code='workspace_check_interrupted',updated_at=clock_timestamp()
      WHERE (j.workspace_id,j.project_id,j.id)=($1,$2,picked.id);
    UPDATE ar.workspace_guest_checks x SET cleanup_owner=$3,cleanup_until=clock_timestamp()+interval '60 seconds'
      WHERE (x.workspace_id,x.project_id,x.job_id)=($1,$2,picked.id);
    RETURN to_jsonb(picked);
END $$;

CREATE FUNCTION ar.active_workspace_guest_cleanup(w uuid,p uuid,job uuid,claimant text,fence bigint)
RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT coalesce($1=ar.workspace_context() AND pg_has_role(session_user,'ar_execution','MEMBER') AND EXISTS (
       SELECT FROM ar.workspace_guest_checks x JOIN ar.jobs j
           ON (j.workspace_id,j.project_id,j.id)=(x.workspace_id,x.project_id,x.job_id)
       WHERE (x.workspace_id,x.project_id,x.job_id)=($1,$2,$3) AND j.job_type='workspace_guest_check'
          AND j.status='reconciling' AND j.fencing_token=$5
          AND x.cleanup_owner=$4 AND x.cleanup_until>clock_timestamp()),false)
$$;

CREATE FUNCTION ar.finish_workspace_guest_cleanup(w uuid,p uuid,job uuid,claimant text,fence bigint,destroyed boolean)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
    IF $1 IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_execution','MEMBER')
        OR $6 IS NULL THEN RETURN false; END IF;
    PERFORM 1 FROM ar.jobs j WHERE (j.workspace_id,j.project_id,j.id)=($1,$2,$3) FOR UPDATE;
    IF NOT FOUND OR NOT ar.active_workspace_guest_cleanup($1,$2,$3,$4,$5) THEN RETURN false; END IF;
    IF $6 THEN
        UPDATE ar.workspace_guest_checks x SET cleanup_owner=NULL,cleanup_until=NULL
           WHERE (x.workspace_id,x.project_id,x.job_id)=($1,$2,$3);
        UPDATE ar.jobs j SET status='failed',fencing_token=j.fencing_token+1,
            last_error_code='workspace_check_interrupted',updated_at=clock_timestamp()
            WHERE (j.workspace_id,j.project_id,j.id)=($1,$2,$3);
    END IF;
    RETURN true;
END $$;
"""


def upgrade():
    op.execute(_SQL)
    op.execute("REVOKE ALL ON FUNCTION " + ", ".join(_SIGNATURES) + " FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION " + _SIGNATURES[1] + " TO ar_evaluator")
    op.execute("GRANT EXECUTE ON FUNCTION " + _SIGNATURES[5] + " TO ar_control")
    op.execute("GRANT EXECUTE ON FUNCTION " + ", ".join((*_SIGNATURES[2:5], *_SIGNATURES[6:])) + " TO ar_execution")


def downgrade():
    op.execute("LOCK TABLE ar.workspace_guest_checks IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE ar.workspace_guest_checks DISABLE ROW LEVEL SECURITY")
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM ar.workspace_guest_checks) THEN
               RAISE EXCEPTION 'retain workspace check evidence and verify cleanup before downgrade'; END IF; END $$""")
    op.execute("DROP FUNCTION " + ", ".join(reversed(_SIGNATURES)))
    op.execute("DROP TABLE ar.workspace_guest_checks")
