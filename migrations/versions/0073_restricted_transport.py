"""Discriminated restricted comparison transport, separate from fixture workers."""

from alembic import op

revision = "0073_restricted_transport"
down_revision = "0072_restricted_execution"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.restricted_cohorts (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            comparison_id uuid NOT NULL,
            rows jsonb NOT NULL CHECK (jsonb_typeof(rows) = 'array' AND jsonb_array_length(rows) BETWEEN 1 AND 200
                AND octet_length(rows::text) <= 15000),
            labels jsonb NOT NULL CHECK (jsonb_typeof(labels) = 'array' AND jsonb_array_length(labels) = jsonb_array_length(rows)
                AND octet_length(labels::text) <= 1400),
            PRIMARY KEY (workspace_id, project_id, plan_id, comparison_id),
            FOREIGN KEY (workspace_id, project_id, plan_id, comparison_id)
                REFERENCES ar.restricted_execution_bindings
        );
        ALTER TABLE ar.restricted_cohorts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_cohorts FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_cohort_read ON ar.restricted_cohorts
            FOR SELECT TO ar_control, ar_evaluator, CURRENT_USER USING (workspace_id = ar.workspace_context());
        CREATE POLICY scoped_cohort_insert ON ar.restricted_cohorts
            FOR INSERT TO ar_evaluator WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.restricted_cohorts FROM PUBLIC;
        GRANT SELECT, INSERT ON ar.restricted_cohorts TO ar_evaluator;
        GRANT SELECT (workspace_id, project_id, plan_id, comparison_id) ON ar.restricted_cohorts TO ar_control;

        CREATE TABLE ar.restricted_execution_receipts (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            execution_job_id uuid NOT NULL,
            execution_fence bigint NOT NULL CHECK (execution_fence > 0),
            evaluation_job_id uuid NOT NULL,
            baseline_receipt_sha256 ar.sha256 NOT NULL,
            candidate_receipt_sha256 ar.sha256 NOT NULL,
            pair jsonb NOT NULL CHECK (jsonb_typeof(pair) = 'object' AND octet_length(pair::text) <= 34000),
            PRIMARY KEY (workspace_id, project_id, execution_job_id),
            UNIQUE (workspace_id, project_id, evaluation_job_id),
            FOREIGN KEY (workspace_id, project_id, execution_job_id)
                REFERENCES ar.restricted_execution_phases (workspace_id, project_id, execution_job_id),
            FOREIGN KEY (workspace_id, project_id, evaluation_job_id) REFERENCES ar.jobs
        );
        CREATE TABLE ar.restricted_evaluation_results (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            evaluation_job_id uuid NOT NULL,
            evaluation_fence bigint NOT NULL CHECK (evaluation_fence > 0),
            case_count integer NOT NULL CHECK (case_count BETWEEN 1 AND 200),
            baseline_correct integer NOT NULL CHECK (baseline_correct BETWEEN 0 AND case_count),
            candidate_correct integer NOT NULL CHECK (candidate_correct BETWEEN 0 AND case_count),
            baseline_receipt_sha256 ar.sha256 NOT NULL,
            candidate_receipt_sha256 ar.sha256 NOT NULL,
            PRIMARY KEY (workspace_id, project_id, evaluation_job_id),
            FOREIGN KEY (workspace_id, project_id, evaluation_job_id)
                REFERENCES ar.restricted_execution_receipts (workspace_id, project_id, evaluation_job_id)
        );
        ALTER TABLE ar.restricted_execution_receipts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_execution_receipts FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_evaluation_results ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_evaluation_results FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_receipt_definer ON ar.restricted_execution_receipts TO CURRENT_USER
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        CREATE POLICY scoped_receipt_locator ON ar.restricted_execution_receipts FOR SELECT TO ar_control
            USING (workspace_id = ar.workspace_context());
        CREATE POLICY scoped_score_definer ON ar.restricted_evaluation_results TO CURRENT_USER
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        CREATE POLICY scoped_scores ON ar.restricted_evaluation_results FOR SELECT TO ar_control
            USING (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.restricted_execution_receipts, ar.restricted_evaluation_results FROM PUBLIC;
        GRANT SELECT (workspace_id, project_id, execution_job_id, evaluation_job_id)
            ON ar.restricted_execution_receipts TO ar_control;
        GRANT SELECT ON ar.restricted_evaluation_results TO ar_control;

        CREATE FUNCTION ar.restricted_transport_active(w uuid, p uuid, plan uuid, comparison uuid)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT w = ar.workspace_context() AND ar.sandbox_scope_active(w, p) AND EXISTS (
                SELECT FROM ar.restricted_execution_phases phase
                JOIN ar.research_runs r USING (workspace_id, project_id, plan_id)
                JOIN ar.restricted_execution_bindings b
                    ON (b.workspace_id,b.project_id,b.plan_id,b.id) = (w,p,$3,$4)
                JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id) = (w,p,$3)
                WHERE (phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id) = (w,p,$3,$4)
                    AND phase.deadline > clock_timestamp() AND r.control_state='running'
                    AND r.objective_review AND r.plan_sha256 = b.plan_sha256 AND i.plan_sha256 = b.plan_sha256
                    AND NOT EXISTS (SELECT FROM ar.research_intakes successor
                        WHERE (successor.workspace_id,successor.project_id,successor.supersedes_plan_id) = (w,p,$3))
                FOR SHARE OF r
            )
        $$;

        CREATE FUNCTION ar.claim_restricted_transport(w uuid, p uuid, owner text, seconds integer, evaluating boolean)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE selected record;
        BEGIN
            IF w IS DISTINCT FROM ar.workspace_context() OR w IS NULL OR p IS NULL
               OR seconds IS NULL OR seconds NOT BETWEEN 1 AND 600 OR owner IS NULL
               OR length(btrim(owner)) NOT BETWEEN 1 AND 128 OR evaluating IS NULL
               OR NOT pg_has_role(session_user, (CASE WHEN evaluating THEN 'ar_evaluator' ELSE 'ar_execution' END)::name, 'MEMBER')
            THEN RAISE EXCEPTION 'invalid restricted job claim' USING ERRCODE = '42501'; END IF;
            SELECT j.id, phase.plan_id, phase.comparison_id, phase.deadline, c.rows,
                CASE WHEN evaluating THEN c.labels ELSE NULL END AS labels,
                CASE WHEN evaluating THEN a.pair ELSE NULL END AS pair,
                CASE WHEN evaluating THEN a.baseline_receipt_sha256 ELSE NULL END AS baseline_receipt_sha256,
                CASE WHEN evaluating THEN a.candidate_receipt_sha256 ELSE NULL END AS candidate_receipt_sha256,
                b.feature_names, b.input_sha256, b.runtime_version, b.image_digest, b.baseline_version, b.candidate_version,
                (SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256' = b.baseline_version LIMIT 1) AS baseline,
                (SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256' = b.candidate_version LIMIT 1) AS candidate,
                CASE WHEN evaluating THEN b.evaluation_sha256 ELSE NULL END AS evaluation_sha256,
                b.plan_sha256, j.fencing_token + 1 AS fence
            INTO selected FROM ar.restricted_execution_phases phase
            JOIN ar.research_runs r USING (workspace_id, project_id, plan_id)
            JOIN ar.restricted_execution_bindings b
                ON (b.workspace_id,b.project_id,b.plan_id,b.id) = (phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
            JOIN ar.restricted_cohorts c ON (c.workspace_id,c.project_id,c.plan_id,c.comparison_id) =
                (phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
            LEFT JOIN ar.restricted_execution_receipts a ON (a.workspace_id,a.project_id,a.execution_job_id) =
                (phase.workspace_id,phase.project_id,phase.execution_job_id)
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id) =
                 (phase.workspace_id,phase.project_id,CASE WHEN evaluating THEN a.evaluation_job_id ELSE phase.execution_job_id END)
            WHERE (j.workspace_id,j.project_id) = (w,p) AND j.status = 'queued'
                AND j.job_type = CASE WHEN evaluating THEN 'restricted_candidate_evaluate' ELSE 'restricted_candidate_execute' END
                AND j.run_after <= clock_timestamp() AND j.attempt_count < j.max_attempts
                AND ar.restricted_transport_active(w,p,phase.plan_id,phase.comparison_id)
            ORDER BY j.created_at,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
            IF NOT FOUND THEN RETURN NULL; END IF;
            UPDATE ar.jobs SET status='running', lease_owner=owner,
                lease_until=least(selected.deadline,clock_timestamp()+make_interval(secs=>seconds)),
                fencing_token=selected.fence, attempt_count=attempt_count+1, updated_at=clock_timestamp()
                WHERE (workspace_id,project_id,id)=(w,p,selected.id);
            IF evaluating THEN RETURN to_jsonb(selected); END IF;
            RETURN to_jsonb(selected) - 'labels' - 'pair' - 'evaluation_sha256'
                - 'baseline_receipt_sha256' - 'candidate_receipt_sha256';
        END;
        $$;

        CREATE FUNCTION ar.restricted_transport_lease(w uuid, p uuid, job uuid, owner text, fence bigint, evaluating boolean)
        RETURNS ar.restricted_execution_phases LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE phase ar.restricted_execution_phases;
        BEGIN
            SELECT ph.* INTO phase FROM ar.restricted_execution_phases ph
            LEFT JOIN ar.restricted_execution_receipts a USING (workspace_id,project_id,execution_job_id)
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id) =
                (ph.workspace_id,ph.project_id,CASE WHEN evaluating THEN a.evaluation_job_id ELSE ph.execution_job_id END)
            WHERE (j.workspace_id,j.project_id,j.id)=(w,p,job)
                AND j.job_type=CASE WHEN evaluating THEN 'restricted_candidate_evaluate' ELSE 'restricted_candidate_execute' END
                AND j.status='running' AND j.lease_owner=owner AND j.fencing_token=fence
                AND j.lease_until > clock_timestamp()
            FOR UPDATE OF j;
            RETURN phase;
        END;
        $$;

        CREATE FUNCTION ar.finish_restricted_transport(w uuid,p uuid,job uuid,owner text,fence bigint,
            evaluating boolean,result jsonb,error text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
            phase ar.restricted_execution_phases;
            evaluation_job uuid;
            expected_cases integer;
        BEGIN
            IF w IS DISTINCT FROM ar.workspace_context() OR w IS NULL OR p IS NULL OR evaluating IS NULL
                OR NOT pg_has_role(session_user, (CASE WHEN evaluating THEN 'ar_evaluator' ELSE 'ar_execution' END)::name,'MEMBER')
                OR (result IS NULL) = (error IS NULL) OR (error IS NOT NULL AND error !~ '^[a-z][a-z0-9_]{0,63}$')
            THEN RAISE EXCEPTION 'invalid restricted job completion' USING ERRCODE = '42501'; END IF;
            phase := ar.restricted_transport_lease(w,p,job,owner,fence,evaluating);
            IF phase.plan_id IS NULL THEN RETURN false; END IF;
            IF error IS NULL AND NOT ar.restricted_transport_active(w,p,phase.plan_id,phase.comparison_id) THEN
                RETURN false;
            END IF;
            IF error IS NULL AND NOT evaluating THEN
                IF jsonb_typeof(result) <> 'object' OR result - 'pair' - 'baseline_receipt_sha256' - 'candidate_receipt_sha256' <> '{}'::jsonb
                    OR jsonb_typeof(result->'pair'->'baseline') IS DISTINCT FROM 'object'
                    OR jsonb_typeof(result->'pair'->'candidate') IS DISTINCT FROM 'object'
                THEN RAISE EXCEPTION 'invalid restricted receipt pair' USING ERRCODE='22023'; END IF;
                evaluation_job := ar.enqueue_job(w,p,NULL,NULL,'restricted_candidate_evaluate',
                    'research:'||phase.plan_id::text||':evaluation:'||phase.comparison_id::text,
                    jsonb_build_object('comparison_id',phase.comparison_id),0,clock_timestamp(),1);
                INSERT INTO ar.restricted_execution_receipts VALUES (w,p,job,fence,evaluation_job,
                    result->>'baseline_receipt_sha256',result->>'candidate_receipt_sha256',result->'pair');
            ELSIF error IS NULL THEN
                SELECT jsonb_array_length(rows) INTO STRICT expected_cases FROM ar.restricted_cohorts
                    WHERE (workspace_id,project_id,plan_id,comparison_id)=(w,p,phase.plan_id,phase.comparison_id);
                IF NOT EXISTS (SELECT FROM ar.restricted_execution_receipts source
                    WHERE (source.workspace_id,source.project_id,source.evaluation_job_id)=(w,p,job)
                    AND source.baseline_receipt_sha256 = result->>'baseline_receipt_sha256'
                    AND source.candidate_receipt_sha256 = result->>'candidate_receipt_sha256')
                THEN RAISE EXCEPTION 'receipt evidence does not match' USING ERRCODE='22023'; END IF;
                INSERT INTO ar.restricted_evaluation_results VALUES (w,p,job,fence,expected_cases,
                    (result->>'baseline_correct')::integer,(result->>'candidate_correct')::integer,
                    result->>'baseline_receipt_sha256',result->>'candidate_receipt_sha256');
            END IF;
            IF NOT ar.finish_job(w,p,job,owner,fence,CASE WHEN error IS NULL THEN 'succeeded' ELSE 'failed' END,error)
            THEN RAISE EXCEPTION 'restricted job lease expired before settlement' USING ERRCODE='57014'; END IF;
            RETURN true;
        END;
        $$;
        CREATE FUNCTION ar.is_restricted_transport_active(w uuid,p uuid,job uuid,owner text,fence bigint,evaluating boolean)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE phase ar.restricted_execution_phases;
        BEGIN
            IF w IS NULL OR w IS DISTINCT FROM ar.workspace_context() OR p IS NULL OR evaluating IS NULL
                OR NOT pg_has_role(session_user, (CASE WHEN evaluating THEN 'ar_evaluator' ELSE 'ar_execution' END)::name,'MEMBER')
            THEN RETURN false; END IF;
            phase := ar.restricted_transport_lease(w,p,job,owner,fence,evaluating);
            RETURN phase.plan_id IS NOT NULL AND ar.restricted_transport_active(w,p,phase.plan_id,phase.comparison_id);
        END;
        $$;

        CREATE FUNCTION ar.read_restricted_evaluation(w uuid,p uuid,plan uuid)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT jsonb_build_object('cases',score.case_count,'baseline_correct',score.baseline_correct,
                'candidate_correct',score.candidate_correct,'baseline_receipt_sha256',score.baseline_receipt_sha256,
                'candidate_receipt_sha256',score.candidate_receipt_sha256)
            FROM ar.restricted_execution_phases phase
            JOIN ar.restricted_execution_receipts receipt USING (workspace_id,project_id,execution_job_id)
            JOIN ar.restricted_evaluation_results score USING (workspace_id,project_id,evaluation_job_id)
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(score.workspace_id,score.project_id,score.evaluation_job_id)
            WHERE w = ar.workspace_context() AND (phase.workspace_id,phase.project_id,phase.plan_id)=(w,p,$3)
                AND j.status='succeeded'
        $$;
        REVOKE ALL ON FUNCTION ar.read_restricted_evaluation(uuid,uuid,uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.read_restricted_evaluation(uuid,uuid,uuid) TO ar_control, ar_research;

        REVOKE ALL ON FUNCTION ar.is_restricted_transport_active(uuid,uuid,uuid,text,bigint,boolean),
            ar.restricted_transport_active(uuid,uuid,uuid,uuid),
            ar.restricted_transport_lease(uuid,uuid,uuid,text,bigint,boolean),
            ar.claim_restricted_transport(uuid,uuid,text,integer,boolean),
            ar.finish_restricted_transport(uuid,uuid,uuid,text,bigint,boolean,jsonb,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.is_restricted_transport_active(uuid,uuid,uuid,text,bigint,boolean),
            ar.claim_restricted_transport(uuid,uuid,text,integer,boolean),
            ar.finish_restricted_transport(uuid,uuid,uuid,text,bigint,boolean,jsonb,text) TO ar_execution, ar_evaluator;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.restricted_evaluation_results, ar.restricted_execution_receipts, ar.restricted_cohorts
            IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.restricted_cohorts NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_execution_receipts NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_evaluation_results NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.restricted_evaluation_results) OR EXISTS (SELECT FROM ar.restricted_execution_receipts)
                OR EXISTS (SELECT FROM ar.restricted_cohorts) THEN
                RAISE EXCEPTION 'retain restricted transport history before downgrading';
            END IF;
        END $$;
        DROP FUNCTION ar.read_restricted_evaluation(uuid,uuid,uuid),
            ar.is_restricted_transport_active(uuid,uuid,uuid,text,bigint,boolean),
            ar.finish_restricted_transport(uuid,uuid,uuid,text,bigint,boolean,jsonb,text),
            ar.claim_restricted_transport(uuid,uuid,text,integer,boolean),
            ar.restricted_transport_lease(uuid,uuid,uuid,text,bigint,boolean),
            ar.restricted_transport_active(uuid,uuid,uuid,uuid);
        DROP TABLE ar.restricted_evaluation_results, ar.restricted_execution_receipts, ar.restricted_cohorts;
    """)
