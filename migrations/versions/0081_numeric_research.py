"""Route registered numeric research through the existing scoped comparison queue."""

from alembic import op

revision = "0081_numeric_research"
down_revision = "0080_execution_profiles"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.restricted_execution_bindings
            DROP CONSTRAINT restricted_execution_bindings_execution_profile_check,
            ADD CONSTRAINT restricted_execution_bindings_execution_profile_check
            CHECK (execution_profile IN ('integer-decision-v1','python-decision-v1','research-python-v1'));
        CREATE TABLE ar.numeric_research_bindings (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            comparison_id uuid NOT NULL,
            baseline_profile text NOT NULL,
            baseline_revision integer NOT NULL,
            baseline_contract_sha256 ar.sha256 NOT NULL,
            candidate_profile text NOT NULL,
            candidate_revision integer NOT NULL,
            candidate_contract_sha256 ar.sha256 NOT NULL,
            environment jsonb NOT NULL CHECK (jsonb_typeof(environment)='object' AND octet_length(environment::text)<=48000),
            public_input bytea NOT NULL CHECK (octet_length(public_input) BETWEEN 1 AND 4096),
            metric text NOT NULL CHECK (metric IN ('mae','rmse','recall_at_k','ndcg_at_k')),
            k integer CHECK (k BETWEEN 1 AND 100),
            sample_ids jsonb NOT NULL CHECK (jsonb_typeof(sample_ids)='array'
                AND jsonb_array_length(sample_ids) BETWEEN 1 AND 200 AND octet_length(sample_ids::text)<=20000),
            protected_labels jsonb NOT NULL CHECK (jsonb_typeof(protected_labels)='array'
                AND jsonb_array_length(protected_labels)=jsonb_array_length(sample_ids)
                AND octet_length(protected_labels::text)<=524288),
            public_candidate_ids jsonb CHECK (jsonb_typeof(public_candidate_ids)='array'
                AND jsonb_array_length(public_candidate_ids)=jsonb_array_length(sample_ids)
                AND octet_length(public_candidate_ids::text)<=524288),
            PRIMARY KEY (workspace_id,project_id,plan_id,comparison_id),
            FOREIGN KEY (workspace_id,project_id,plan_id,comparison_id) REFERENCES ar.restricted_execution_bindings,
            FOREIGN KEY (workspace_id,project_id,baseline_profile,baseline_revision,baseline_contract_sha256)
                REFERENCES ar.execution_profiles (workspace_id,project_id,profile,revision,contract_sha256),
            FOREIGN KEY (workspace_id,project_id,candidate_profile,candidate_revision,candidate_contract_sha256)
                REFERENCES ar.execution_profiles (workspace_id,project_id,profile,revision,contract_sha256),
            CHECK ((metric IN ('mae','rmse'))=(k IS NULL)),
            CHECK ((k IS NULL)=(public_candidate_ids IS NULL)),
            CHECK (baseline_contract_sha256<>candidate_contract_sha256)
        );
        CREATE TABLE ar.numeric_research_scores (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            evaluation_job_id uuid NOT NULL,
            evaluation_fence bigint NOT NULL CHECK (evaluation_fence>0),
            metric text NOT NULL CHECK (metric IN ('mae','rmse','recall_at_k','ndcg_at_k')),
            k integer CHECK (k BETWEEN 1 AND 100),
            samples integer NOT NULL CHECK (samples BETWEEN 1 AND 200),
            baseline_score ar.finite_number NOT NULL CHECK (baseline_score BETWEEN 0 AND 2000000000000),
            candidate_score ar.finite_number NOT NULL CHECK (candidate_score BETWEEN 0 AND 2000000000000),
            baseline_receipt_sha256 ar.sha256 NOT NULL,
            candidate_receipt_sha256 ar.sha256 NOT NULL,
            PRIMARY KEY (workspace_id,project_id,evaluation_job_id),
            FOREIGN KEY (workspace_id,project_id,evaluation_job_id)
                REFERENCES ar.restricted_execution_receipts (workspace_id,project_id,evaluation_job_id),
            CHECK ((metric IN ('mae','rmse'))=(k IS NULL)),
            CHECK (k IS NULL OR (baseline_score<=1 AND candidate_score<=1))
        );
    """)
    for table in ("numeric_research_bindings", "numeric_research_scores"):
        op.execute(f"""
            ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY numeric_owner_scope ON ar.{table} TO CURRENT_USER
                USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
            REVOKE ALL ON ar.{table} FROM PUBLIC;
            CREATE TRIGGER immutable_numeric_row BEFORE UPDATE OR DELETE ON ar.{table}
                FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
        """)
    _bind()
    _claim()
    _finish()
    _read()


def _bind():
    op.execute("""
        CREATE FUNCTION ar.numeric_profiles_live(w uuid,p uuid,plan uuid,comparison uuid)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT w=ar.workspace_context() AND EXISTS (
                SELECT FROM ar.numeric_research_bindings n
                WHERE (n.workspace_id,n.project_id,n.plan_id,n.comparison_id)=(w,p,$3,$4)
                    AND ar.approved_execution_profile(w,p,n.baseline_profile,n.baseline_revision)->>'contract_sha256'
                        =n.baseline_contract_sha256
                    AND ar.approved_execution_profile(w,p,n.candidate_profile,n.candidate_revision)->>'contract_sha256'
                        =n.candidate_contract_sha256
            )
        $$;

        CREATE FUNCTION ar.bind_numeric_research(w uuid,p uuid,plan uuid,comparison uuid,spec jsonb,
            baseline_bytes bytea,candidate_bytes bytea,environment_bytes bytea,public_bytes bytea)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE
            b jsonb;
            c jsonb;
            approval ar.research_runs;
            baseline_manifest jsonb;
            candidate_manifest jsonb;
            env jsonb;
            baseline_version text;
            candidate_version text;
            exclusions constant text[] := ARRAY['profile','revision','contract_sha256','workspace_manifest_id',
                'workspace_manifest_sha256','registered_by','registered_at','approved_by','approved_at'];
        BEGIN
            IF w IS NULL OR p IS NULL OR $3 IS NULL OR $4 IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
                OR coalesce(octet_length(public_bytes),0) NOT BETWEEN 1 AND 4096
                OR coalesce(octet_length(environment_bytes),0) NOT BETWEEN 1 AND 48000
                OR coalesce(octet_length(baseline_bytes),0) NOT BETWEEN 1 AND 48000
                OR coalesce(octet_length(candidate_bytes),0) NOT BETWEEN 1 AND 48000
                OR NOT ar.sandbox_scope_active(w,p)
            THEN RETURN false; END IF;
            b:=ar.approved_execution_profile(w,p,spec->>'baseline_profile',(spec->>'baseline_revision')::integer);
            c:=ar.approved_execution_profile(w,p,spec->>'candidate_profile',(spec->>'candidate_revision')::integer);
            IF b IS NULL OR c IS NULL OR b-exclusions<>c-exclusions
                OR b->>'contract_sha256' IS DISTINCT FROM spec->>'baseline_contract_sha256'
                OR c->>'contract_sha256' IS DISTINCT FROM spec->>'candidate_contract_sha256'
                OR b->>'execution_adapter'<>'research-python-v1' OR b->>'evaluator_adapter'<>'numeric-metrics'
                OR encode(sha256(baseline_bytes),'hex')<>b->>'workspace_manifest_sha256'
                OR encode(sha256(candidate_bytes),'hex')<>c->>'workspace_manifest_sha256'
                OR encode(sha256(environment_bytes),'hex')<>b->>'environment_sha256'
            THEN RETURN false; END IF;
            baseline_manifest:=convert_from(baseline_bytes,'UTF8')::jsonb;
            candidate_manifest:=convert_from(candidate_bytes,'UTF8')::jsonb;
            env:=convert_from(environment_bytes,'UTF8')::jsonb;
            baseline_version:=baseline_manifest->>'version_sha256';
            candidate_version:=candidate_manifest->>'version_sha256';
            IF jsonb_typeof(env) IS DISTINCT FROM 'object' OR env ? 'environment_sha256'
                OR env->>'workspace_id' IS DISTINCT FROM w::text OR env->>'project_id' IS DISTINCT FROM p::text
                OR env->>'profile' IS DISTINCT FROM 'research-environment-v1'
                OR env->>'network' IS DISTINCT FROM 'none'
                OR env->>'image_digest' IS DISTINCT FROM b->>'image_digest'
                OR jsonb_typeof(env->'datasets') IS DISTINCT FROM 'array'
                OR jsonb_array_length(env->'datasets')<>1
                OR env->'datasets'->0->>'dataset_id' IS DISTINCT FROM b->>'dataset_id'
                OR env->'datasets'->0->>'version_id' IS DISTINCT FROM b->>'dataset_version_id'
                OR env->'datasets'->0->>'content_sha256' IS DISTINCT FROM encode(sha256(public_bytes),'hex')
                OR env->'datasets'->0->>'purpose' IS DISTINCT FROM 'development_features'
                OR env->'resources'->>'wall_seconds' IS DISTINCT FROM b->>'max_seconds'
                OR (env->'resources'->>'memory_bytes')::integer IS DISTINCT FROM (b->>'max_memory_mib')::integer*1048576::bigint
                OR (env->'resources'->>'overlay_bytes')::integer IS DISTINCT FROM (b->>'max_disk_mib')::integer*1048576::bigint
                OR env->'resources'->>'vcpus' IS DISTINCT FROM b->>'max_cpus'
                OR env->'resources'->>'max_capture_bytes' IS DISTINCT FROM b->>'max_output_bytes'
                OR baseline_version IS NULL OR candidate_version IS NULL OR baseline_version=candidate_version
            THEN RETURN false; END IF;

            SELECT r.* INTO approval FROM ar.research_runs r
            JOIN ar.research_intakes i
                ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
            JOIN ar.jobs investigation
                ON (investigation.workspace_id,investigation.project_id,investigation.id)
                    =(r.workspace_id,r.project_id,r.investigation_job_id)
            JOIN ar.jobs criteria
                ON (criteria.workspace_id,criteria.project_id,criteria.id)
                    =(r.workspace_id,r.project_id,r.experiment_job_id)
            WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,$3) AND r.objective_review AND r.control_state='running'
                AND i.plan_sha256=r.plan_sha256 AND investigation.status='succeeded' AND criteria.status='succeeded'
                AND r.investigation_evidence->>'execution_status'='blocked'
                AND NOT EXISTS (SELECT FROM ar.research_intakes superseding
                    WHERE (superseding.workspace_id,superseding.project_id,superseding.supersedes_plan_id)=(w,p,$3))
            FOR SHARE OF r;
            IF approval.plan_id IS NULL OR jsonb_typeof(approval.investigation_evidence->'experimental_workspaces')
                    IS DISTINCT FROM 'array'
            THEN RETURN false; END IF;
            IF 1<>(SELECT count(*) FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=baseline_version)
                OR 1<>(SELECT count(*) FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=candidate_version)
                OR NOT (approval.investigation_evidence->'experimental_workspaces' @> jsonb_build_array(
                    baseline_manifest,candidate_manifest))
                OR NOT EXISTS (SELECT FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m=baseline_manifest)
                OR NOT EXISTS (SELECT FROM jsonb_array_elements(approval.investigation_evidence->'experimental_workspaces') m
                    WHERE m=candidate_manifest)
            THEN RETURN false; END IF;

            INSERT INTO ar.restricted_execution_bindings (workspace_id,project_id,plan_id,id,plan_sha256,
                baseline_version,candidate_version,feature_names,input_sha256,evaluation_sha256,runtime_version,image_digest,
                max_seconds,execution_profile)
            VALUES (w,p,$3,$4,approval.plan_sha256,baseline_version,candidate_version,ARRAY['numeric_input'],
                encode(sha256(public_bytes),'hex'),spec->>'protected_cohort_sha256',b->>'runtime_version',b->>'image_digest',
                least(600,greatest(10,(b->>'max_seconds')::integer*2+15)),'research-python-v1')
            ON CONFLICT DO NOTHING;
            IF NOT FOUND THEN
                RETURN EXISTS (SELECT FROM ar.numeric_research_bindings n
                    JOIN ar.restricted_execution_bindings previous
                        ON (previous.workspace_id,previous.project_id,previous.plan_id,previous.id)
                            =(n.workspace_id,n.project_id,n.plan_id,n.comparison_id)
                    WHERE (n.workspace_id,n.project_id,n.plan_id,n.comparison_id)=(w,p,$3,$4)
                        AND n.baseline_contract_sha256=b->>'contract_sha256'
                        AND n.candidate_contract_sha256=c->>'contract_sha256'
                        AND previous.evaluation_sha256=spec->>'protected_cohort_sha256'
                        AND n.public_input=public_bytes);
            END IF;
            INSERT INTO ar.numeric_research_bindings (workspace_id,project_id,plan_id,comparison_id,
                baseline_profile,baseline_revision,baseline_contract_sha256,candidate_profile,candidate_revision,
                candidate_contract_sha256,environment,public_input,metric,k,sample_ids,protected_labels,public_candidate_ids)
            VALUES (w,p,$3,$4,b->>'profile',(b->>'revision')::integer,b->>'contract_sha256',
                c->>'profile',(c->>'revision')::integer,c->>'contract_sha256',
                env || jsonb_build_object('environment_sha256',b->>'environment_sha256'),public_bytes,
                spec->>'metric',(spec->>'k')::integer,spec->'sample_ids',spec->'protected_labels',
                nullif(spec->'public_candidate_ids','null'::jsonb));
            RETURN true;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.numeric_profiles_live(uuid,uuid,uuid,uuid),
            ar.bind_numeric_research(uuid,uuid,uuid,uuid,jsonb,bytea,bytea,bytea,bytea) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.bind_numeric_research(uuid,uuid,uuid,uuid,jsonb,bytea,bytea,bytea,bytea) TO ar_evaluator;
    """)


def _claim():
    op.execute("""
        CREATE FUNCTION ar.claim_numeric_research(w uuid,p uuid,claimant text,seconds integer,evaluating boolean)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE selected record;
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR claimant IS NULL OR length(btrim(claimant)) NOT BETWEEN 1 AND 128
                OR seconds IS NULL OR seconds NOT BETWEEN 1 AND 600 OR evaluating IS NULL
                OR NOT pg_has_role(session_user,(CASE WHEN evaluating THEN 'ar_evaluator' ELSE 'ar_execution' END)::name,'MEMBER')
            THEN RETURN NULL; END IF;

            SELECT j.id,j.fencing_token+1 AS fence,ph.plan_id,ph.comparison_id,ph.deadline,b.plan_sha256,
                b.execution_profile,b.runtime_version,b.image_digest,b.baseline_version,b.candidate_version,b.input_sha256,
                n.candidate_profile AS profile,n.candidate_revision AS profile_revision,
                n.candidate_contract_sha256 AS profile_contract_sha256,n.environment,
                n.environment->>'environment_sha256' AS environment_sha256,
                n.environment->'datasets'->0->>'dataset_id' AS dataset_id,
                n.environment->'datasets'->0->>'version_id' AS dataset_version_id,
                n.environment->'datasets'->0->>'schema_sha256' AS input_schema_sha256,
                approve_baseline.payload AS baseline_profile,approve_candidate.payload AS candidate_profile,
                encode(n.public_input,'hex') AS public_input_hex,
                (SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=b.baseline_version LIMIT 1) AS baseline,
                (SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=b.candidate_version LIMIT 1) AS candidate,
                CASE WHEN evaluating THEN n.metric END AS metric,
                CASE WHEN evaluating THEN n.k END AS k,
                CASE WHEN evaluating THEN n.sample_ids END AS sample_ids,
                CASE WHEN evaluating THEN n.protected_labels END AS protected_labels,
                CASE WHEN evaluating THEN n.public_candidate_ids END AS public_candidate_ids,
                CASE WHEN evaluating THEN b.evaluation_sha256 END AS protected_cohort_sha256,
                CASE WHEN evaluating THEN receipt.pair END AS pair,
                CASE WHEN evaluating THEN receipt.baseline_receipt_sha256 END AS baseline_receipt_sha256,
                CASE WHEN evaluating THEN receipt.candidate_receipt_sha256 END AS candidate_receipt_sha256,
                approve_baseline.payload->'max_seconds' AS max_seconds,
                approve_baseline.payload->'max_memory_mib' AS max_memory_mib,
                approve_baseline.payload->'max_disk_mib' AS max_disk_mib,
                approve_baseline.payload->'max_cpus' AS max_cpus,
                approve_baseline.payload->'max_output_bytes' AS max_output_bytes
            INTO selected
            FROM ar.restricted_execution_phases ph
            JOIN ar.research_runs r ON (r.workspace_id,r.project_id,r.plan_id)=(ph.workspace_id,ph.project_id,ph.plan_id)
            JOIN ar.restricted_execution_bindings b
                ON (b.workspace_id,b.project_id,b.plan_id,b.id)=(ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
            JOIN ar.numeric_research_bindings n
                ON (n.workspace_id,n.project_id,n.plan_id,n.comparison_id)
                    =(ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
            CROSS JOIN LATERAL (SELECT ar.approved_runner_profile(w,p,n.baseline_profile,n.baseline_revision) AS payload)
                approve_baseline
            CROSS JOIN LATERAL (SELECT ar.approved_runner_profile(w,p,n.candidate_profile,n.candidate_revision) AS payload)
                approve_candidate
            LEFT JOIN ar.restricted_execution_receipts receipt
                ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id)
                    =(ph.workspace_id,ph.project_id,ph.execution_job_id)
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)
                =(ph.workspace_id,ph.project_id,CASE WHEN evaluating THEN receipt.evaluation_job_id ELSE ph.execution_job_id END)
            WHERE (ph.workspace_id,ph.project_id)=(w,p) AND b.execution_profile='research-python-v1'
                AND j.status='queued' AND j.attempt_count<j.max_attempts AND j.run_after<=clock_timestamp()
                AND j.job_type=CASE WHEN evaluating THEN 'restricted_candidate_evaluate' ELSE 'restricted_candidate_execute' END
                AND ar.restricted_transport_active(w,p,ph.plan_id,ph.comparison_id)
                AND approve_baseline.payload->>'contract_sha256'=n.baseline_contract_sha256
                AND approve_candidate.payload->>'contract_sha256'=n.candidate_contract_sha256
            ORDER BY j.created_at,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
            IF NOT FOUND THEN RETURN NULL; END IF;
            UPDATE ar.jobs SET status='running',lease_owner=claimant,
                lease_until=least(selected.deadline,clock_timestamp()+make_interval(secs=>seconds)),
                fencing_token=selected.fence,attempt_count=attempt_count+1,updated_at=clock_timestamp()
            WHERE (workspace_id,project_id,id)=(w,p,selected.id);
            IF evaluating THEN RETURN to_jsonb(selected); END IF;
            RETURN to_jsonb(selected)-ARRAY['metric','k','sample_ids','protected_labels','public_candidate_ids',
                'protected_cohort_sha256','pair','baseline_receipt_sha256','candidate_receipt_sha256'];
        END;
        $$;

        CREATE FUNCTION ar.numeric_research_active(w uuid,p uuid,job uuid,claimant text,lease_fence bigint,evaluating boolean)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE phase ar.restricted_execution_phases;
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context() OR evaluating IS NULL
                OR NOT pg_has_role(session_user,(CASE WHEN evaluating THEN 'ar_evaluator' ELSE 'ar_execution' END)::name,'MEMBER')
            THEN RETURN false; END IF;
            phase:=ar.restricted_transport_lease(w,p,job,claimant,lease_fence,evaluating);
            RETURN phase.plan_id IS NOT NULL AND ar.restricted_transport_active(w,p,phase.plan_id,phase.comparison_id)
                AND ar.numeric_profiles_live(w,p,phase.plan_id,phase.comparison_id);
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.claim_numeric_research(uuid,uuid,text,integer,boolean),
            ar.numeric_research_active(uuid,uuid,uuid,text,bigint,boolean) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.claim_numeric_research(uuid,uuid,text,integer,boolean),
            ar.numeric_research_active(uuid,uuid,uuid,text,bigint,boolean) TO ar_execution,ar_evaluator;
    """)


def _finish():
    op.execute("""
        CREATE FUNCTION ar.finish_numeric_research(w uuid,p uuid,job uuid,claimant text,lease_fence bigint,
            evaluating boolean,result jsonb,err text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE
            phase ar.restricted_execution_phases;
            binding ar.numeric_research_bindings;
            next_job uuid;
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context() OR evaluating IS NULL
                OR (result IS NULL)=(err IS NULL) OR (err IS NOT NULL AND err !~ '^[a-z][a-z0-9_]{0,63}$')
                OR NOT pg_has_role(session_user,(CASE WHEN evaluating THEN 'ar_evaluator' ELSE 'ar_execution' END)::name,'MEMBER')
            THEN RETURN false; END IF;
            phase:=ar.restricted_transport_lease(w,p,job,claimant,lease_fence,evaluating);
            IF phase.plan_id IS NULL THEN RETURN false; END IF;
            SELECT n.* INTO binding FROM ar.numeric_research_bindings n
            WHERE (n.workspace_id,n.project_id,n.plan_id,n.comparison_id)=(w,p,phase.plan_id,phase.comparison_id);
            IF binding.comparison_id IS NULL THEN RETURN false; END IF;
            IF result IS NOT NULL AND (NOT ar.restricted_transport_active(w,p,phase.plan_id,phase.comparison_id)
                OR NOT ar.numeric_profiles_live(w,p,phase.plan_id,phase.comparison_id))
            THEN RETURN false; END IF;

            IF result IS NOT NULL AND NOT evaluating THEN
                IF jsonb_typeof(result) IS DISTINCT FROM 'object'
                    OR jsonb_typeof(result->'pair'->'baseline') IS DISTINCT FROM 'object'
                    OR jsonb_typeof(result->'pair'->'candidate') IS DISTINCT FROM 'object'
                    OR result-ARRAY['pair','baseline_receipt_sha256','candidate_receipt_sha256']<>'{}'::jsonb
                THEN RAISE EXCEPTION 'invalid numeric native receipts' USING ERRCODE='22023'; END IF;
                next_job:=ar.enqueue_job(w,p,NULL,NULL,'restricted_candidate_evaluate',
                    'research:'||phase.plan_id::text||':evaluation:'||phase.comparison_id::text,
                    jsonb_build_object('comparison_id',phase.comparison_id),0,clock_timestamp(),1);
                INSERT INTO ar.restricted_execution_receipts (workspace_id,project_id,execution_job_id,execution_fence,
                    evaluation_job_id,baseline_receipt_sha256,candidate_receipt_sha256,pair)
                VALUES (w,p,job,lease_fence,next_job,result->>'baseline_receipt_sha256',
                    result->>'candidate_receipt_sha256',result->'pair');
            ELSIF result IS NOT NULL THEN
                IF jsonb_typeof(result) IS DISTINCT FROM 'object'
                    OR result->>'metric' IS DISTINCT FROM binding.metric
                    OR (result->>'k')::integer IS DISTINCT FROM binding.k
                    OR (result->>'samples')::integer IS DISTINCT FROM jsonb_array_length(binding.sample_ids)
                    OR jsonb_typeof(result->'baseline_score') IS DISTINCT FROM 'number'
                    OR jsonb_typeof(result->'candidate_score') IS DISTINCT FROM 'number'
                    OR NOT EXISTS (SELECT FROM ar.restricted_execution_receipts receipt
                        WHERE (receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)=(w,p,job)
                            AND receipt.baseline_receipt_sha256=result->>'baseline_receipt_sha256'
                            AND receipt.candidate_receipt_sha256=result->>'candidate_receipt_sha256')
                THEN RAISE EXCEPTION 'numeric aggregate did not match the fenced evidence' USING ERRCODE='22023'; END IF;
                INSERT INTO ar.numeric_research_scores (workspace_id,project_id,evaluation_job_id,evaluation_fence,
                    metric,k,samples,baseline_score,candidate_score,baseline_receipt_sha256,candidate_receipt_sha256)
                VALUES (w,p,job,lease_fence,binding.metric,binding.k,jsonb_array_length(binding.sample_ids),
                    (result->>'baseline_score')::ar.finite_number,(result->>'candidate_score')::ar.finite_number,
                    result->>'baseline_receipt_sha256',result->>'candidate_receipt_sha256');
            END IF;
            IF NOT ar.finish_job(w,p,job,claimant,lease_fence,CASE WHEN err IS NULL THEN 'succeeded' ELSE 'failed' END,err)
            THEN RAISE EXCEPTION 'numeric research lease expired before settlement' USING ERRCODE='57014'; END IF;
            RETURN true;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.finish_numeric_research(uuid,uuid,uuid,text,bigint,boolean,jsonb,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.finish_numeric_research(uuid,uuid,uuid,text,bigint,boolean,jsonb,text)
            TO ar_execution,ar_evaluator;
    """)


def _read():
    op.execute("""
        CREATE FUNCTION ar.numeric_admission_pins(w uuid,p uuid,plan uuid,comparison uuid)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT jsonb_build_object('max_seconds',b.max_seconds,'workspace_version_sha256',b.candidate_version)
            FROM ar.restricted_execution_bindings b
            JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
            JOIN ar.research_intakes intake ON (intake.workspace_id,intake.project_id,intake.id)
                =(r.workspace_id,r.project_id,r.plan_id)
            WHERE w=ar.workspace_context() AND (b.workspace_id,b.project_id,b.plan_id,b.id)=(w,p,$3,$4)
                AND b.execution_profile='research-python-v1' AND r.plan_sha256=b.plan_sha256 AND intake.plan_sha256=r.plan_sha256
                AND r.objective_review AND r.control_state='running'
                AND r.investigation_evidence->>'execution_status'='blocked'
                AND NOT EXISTS (SELECT FROM ar.research_intakes next_plan
                    WHERE (next_plan.workspace_id,next_plan.project_id,next_plan.supersedes_plan_id)=(w,p,$3))
                AND ar.numeric_profiles_live(w,p,$3,$4)
        $$;
        CREATE FUNCTION ar.read_numeric_research(w uuid,p uuid,plan uuid)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT jsonb_build_object('comparison_id',ph.comparison_id,'job_id',execution.id,
                'workspace_version_sha256',b.candidate_version,'deadline',ph.deadline,
                'status',CASE WHEN ph.deadline<=clock_timestamp() AND
                        (execution.status IN ('queued','running','reconciling')
                            OR (execution.status='succeeded' AND scoring.status IN ('queued','running','reconciling')))
                    THEN 'blocked' WHEN execution.status<>'succeeded' THEN execution.status
                    WHEN scoring.status IN ('queued','running') THEN 'scoring'
                    WHEN scoring.status='succeeded' AND score.evaluation_job_id IS NULL THEN 'reconciling'
                    ELSE coalesce(scoring.status,'reconciling') END,
                'reason',CASE WHEN ph.deadline<=clock_timestamp() AND
                        (execution.status IN ('queued','running','reconciling')
                            OR (execution.status='succeeded' AND scoring.status IN ('queued','running','reconciling')))
                    THEN 'execution_deadline_expired' ELSE coalesce(scoring.last_error_code,execution.last_error_code) END,
                'result', CASE WHEN scoring.status='succeeded' AND score.evaluation_job_id IS NOT NULL
                    THEN jsonb_build_object('metric',score.metric,'k',score.k,'samples',score.samples,
                        'direction',CASE WHEN score.k IS NULL THEN 'minimize' ELSE 'maximize' END,
                        'baseline_score',score.baseline_score,'candidate_score',score.candidate_score,
                        'candidate_minus_baseline',score.candidate_score-score.baseline_score,
                        'improvement',CASE WHEN score.k IS NULL THEN score.baseline_score-score.candidate_score
                            ELSE score.candidate_score-score.baseline_score END,
                        'baseline_receipt_sha256',score.baseline_receipt_sha256,
                        'candidate_receipt_sha256',score.candidate_receipt_sha256) END)
            FROM ar.restricted_execution_phases ph
            JOIN ar.restricted_execution_bindings b ON (b.workspace_id,b.project_id,b.plan_id,b.id)
                =(ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
            JOIN ar.jobs execution ON (execution.workspace_id,execution.project_id,execution.id)
                =(ph.workspace_id,ph.project_id,ph.execution_job_id)
            LEFT JOIN ar.restricted_execution_receipts receipt
                ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id)
                    =(ph.workspace_id,ph.project_id,ph.execution_job_id)
            LEFT JOIN ar.jobs scoring ON (scoring.workspace_id,scoring.project_id,scoring.id)
                =(receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)
            LEFT JOIN ar.numeric_research_scores score
                ON (score.workspace_id,score.project_id,score.evaluation_job_id)
                    =(receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)
            WHERE w=ar.workspace_context() AND (ph.workspace_id,ph.project_id,ph.plan_id)=(w,p,$3)
                AND b.execution_profile='research-python-v1'
        $$;
        REVOKE ALL ON FUNCTION ar.numeric_admission_pins(uuid,uuid,uuid,uuid),
            ar.read_numeric_research(uuid,uuid,uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.numeric_admission_pins(uuid,uuid,uuid,uuid) TO ar_control;
        GRANT EXECUTE ON FUNCTION ar.read_numeric_research(uuid,uuid,uuid) TO ar_control,ar_research;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.numeric_research_bindings,ar.numeric_research_scores IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.numeric_research_bindings NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.numeric_research_bindings) THEN
                RAISE EXCEPTION 'retain numeric research binding and evidence history before downgrading';
            END IF;
        END $$;
        DROP FUNCTION ar.read_numeric_research(uuid,uuid,uuid),ar.numeric_admission_pins(uuid,uuid,uuid,uuid),
            ar.finish_numeric_research(uuid,uuid,uuid,text,bigint,boolean,jsonb,text),
            ar.numeric_research_active(uuid,uuid,uuid,text,bigint,boolean),
            ar.claim_numeric_research(uuid,uuid,text,integer,boolean),
            ar.bind_numeric_research(uuid,uuid,uuid,uuid,jsonb,bytea,bytea,bytea,bytea),
            ar.numeric_profiles_live(uuid,uuid,uuid,uuid);
        DROP TABLE ar.numeric_research_scores,ar.numeric_research_bindings;
        ALTER TABLE ar.restricted_execution_bindings
            DROP CONSTRAINT restricted_execution_bindings_execution_profile_check,
            ADD CONSTRAINT restricted_execution_bindings_execution_profile_check
            CHECK (execution_profile IN ('integer-decision-v1','python-decision-v1'));
    """)

