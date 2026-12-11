"""Admit one independently bound successor without replacing original evidence."""

from alembic import op

revision = "0077_restricted_successor"
down_revision = "0076_restricted_feedback"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE ar.restricted_execution_bindings ADD COLUMN execution_profile text NOT NULL
            DEFAULT 'integer-decision-v1' CHECK (execution_profile IN ('integer-decision-v1','python-decision-v1'));
        ALTER TABLE ar.restricted_feedback DROP CONSTRAINT restricted_feedback_workspace_id_project_id_plan_id_fkey,
            ADD COLUMN source_iteration smallint NOT NULL DEFAULT 1 CHECK (source_iteration=1);
        ALTER TABLE ar.restricted_execution_phases DROP CONSTRAINT restricted_execution_phases_pkey,
            ADD COLUMN iteration smallint NOT NULL DEFAULT 1 CHECK (iteration BETWEEN 1 AND 2),
            ADD PRIMARY KEY (workspace_id,project_id,plan_id,iteration),
            ADD CONSTRAINT restricted_phases_comparison_unique UNIQUE (workspace_id,project_id,plan_id,comparison_id);
        ALTER TABLE ar.restricted_feedback ADD FOREIGN KEY (workspace_id,project_id,plan_id,source_iteration)
            REFERENCES ar.restricted_execution_phases (workspace_id,project_id,plan_id,iteration);
        CREATE POLICY restricted_feedback_definer_read ON ar.restricted_feedback
            FOR SELECT TO CURRENT_USER USING (workspace_id = ar.workspace_context());
        CREATE POLICY restricted_auto_definer_read ON ar.restricted_auto_admissions
            FOR SELECT TO CURRENT_USER USING (workspace_id = ar.workspace_context());
        CREATE POLICY restricted_binding_definer_record ON ar.restricted_execution_bindings
            FOR INSERT TO CURRENT_USER WITH CHECK (workspace_id = ar.workspace_context());
        CREATE POLICY restricted_cohort_definer_record ON ar.restricted_cohorts
            FOR INSERT TO CURRENT_USER WITH CHECK (workspace_id = ar.workspace_context());

        CREATE TABLE ar.restricted_successor_bindings (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            first_comparison_id uuid NOT NULL,
            next_comparison_id uuid NOT NULL,
            approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id,project_id,plan_id),
            UNIQUE (workspace_id,project_id,plan_id,next_comparison_id),
            FOREIGN KEY (workspace_id,project_id,plan_id,first_comparison_id) REFERENCES ar.restricted_execution_phases
                (workspace_id,project_id,plan_id,comparison_id),
            FOREIGN KEY (workspace_id,project_id,plan_id,next_comparison_id) REFERENCES ar.restricted_execution_bindings,
            CHECK (first_comparison_id <> next_comparison_id)
        );
        ALTER TABLE ar.restricted_successor_bindings ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_successor_bindings FORCE ROW LEVEL SECURITY;
        CREATE POLICY restricted_successor_definer ON ar.restricted_successor_bindings TO CURRENT_USER
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        CREATE POLICY restricted_successor_control ON ar.restricted_successor_bindings FOR SELECT TO ar_control
            USING (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.restricted_successor_bindings FROM PUBLIC;
        GRANT SELECT ON ar.restricted_successor_bindings TO ar_control;

        CREATE FUNCTION ar.next_restricted_successor(w uuid,p uuid,requested_plan uuid)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT jsonb_build_object('plan_id',f.plan_id,'comparison_id',f.comparison_id,
                'proposal',f.proposal,'program_sha256',f.program_sha256,
                'baseline_version',b.baseline_version,'candidate_version',b.candidate_version,
                'feature_names',b.feature_names,'execution_profile',b.execution_profile)
            FROM ar.restricted_feedback f
            JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
            JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
            JOIN ar.restricted_execution_phases phase
                ON (phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
                    =(f.workspace_id,f.project_id,f.plan_id,f.comparison_id) AND phase.iteration=1
            JOIN ar.restricted_execution_bindings b
                ON (b.workspace_id,b.project_id,b.plan_id,b.id)=(f.workspace_id,f.project_id,f.plan_id,f.comparison_id)
            JOIN ar.restricted_execution_receipts receipt
                ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id)
                    =(phase.workspace_id,phase.project_id,phase.execution_job_id)
            JOIN ar.restricted_evaluation_results score
                ON (score.workspace_id,score.project_id,score.evaluation_job_id)
                    =(receipt.workspace_id,receipt.project_id,receipt.evaluation_job_id)
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(score.workspace_id,score.project_id,score.evaluation_job_id)
            WHERE w=ar.workspace_context() AND ar.sandbox_scope_active(w,p)
                AND (f.workspace_id,f.project_id)=(w,p) AND ($3 IS NULL OR f.plan_id=$3)
                AND f.action='revision_proposed' AND j.status='succeeded'
                AND score.baseline_receipt_sha256=f.baseline_receipt_sha256
                AND score.candidate_receipt_sha256=f.candidate_receipt_sha256
                AND score.candidate_correct<=score.baseline_correct
                AND f.proposal->>'parent_sha256'=b.candidate_version
                AND f.proposal->>'version_sha256' NOT IN (b.baseline_version,b.candidate_version)
                AND r.stage_limit>=4 AND r.control_state='running'
                AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
                AND a.deadline>clock_timestamp() + interval '10 seconds'
                AND NOT EXISTS (SELECT FROM ar.research_intakes next_plan
                    WHERE (next_plan.workspace_id,next_plan.project_id,next_plan.supersedes_plan_id)=(w,p,f.plan_id))
                AND NOT EXISTS (SELECT FROM ar.restricted_successor_bindings sb
                    WHERE (sb.workspace_id,sb.project_id,sb.plan_id)=(w,p,f.plan_id))
            ORDER BY f.created_at,f.plan_id LIMIT 1
        $$;
        CREATE FUNCTION ar.bind_restricted_successor(w uuid,p uuid,plan uuid,version text,program_hash text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
            proof jsonb;
            next_id uuid := gen_random_uuid();
        BEGIN
            IF w IS NULL OR p IS NULL OR $3 IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR version IS NULL OR version !~ '^[0-9a-f]{64}$'
                OR program_hash IS NULL OR program_hash !~ '^[0-9a-f]{64}$'
                OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
            THEN RETURN false; END IF;
            PERFORM 1 FROM ar.research_runs r WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,$3)
                FOR NO KEY UPDATE;
            proof := ar.next_restricted_successor(w,p,$3);
            IF proof IS NULL OR proof->'proposal'->>'version_sha256' IS DISTINCT FROM version
                OR proof->>'program_sha256' IS DISTINCT FROM program_hash THEN RETURN false; END IF;
            INSERT INTO ar.restricted_execution_bindings (workspace_id,project_id,plan_id,id,plan_sha256,
                baseline_version,candidate_version,feature_names,input_sha256,evaluation_sha256,runtime_version,
                image_digest,max_seconds,execution_profile)
            SELECT w,p,$3,next_id,b.plan_sha256,b.baseline_version,version,b.feature_names,b.input_sha256,
                b.evaluation_sha256,b.runtime_version,b.image_digest,b.max_seconds,b.execution_profile
            FROM ar.restricted_execution_bindings b
            WHERE (b.workspace_id,b.project_id,b.plan_id,b.id)=(w,p,$3,(proof->>'comparison_id')::uuid);
            INSERT INTO ar.restricted_cohorts (workspace_id,project_id,plan_id,comparison_id,rows,labels)
            SELECT w,p,$3,next_id,c.rows,c.labels FROM ar.restricted_cohorts c
            WHERE (c.workspace_id,c.project_id,c.plan_id,c.comparison_id)=(w,p,$3,(proof->>'comparison_id')::uuid);
            IF NOT FOUND THEN
                RAISE EXCEPTION 'original independently approved cohort missing' USING ERRCODE='22023';
            END IF;
            INSERT INTO ar.restricted_successor_bindings (workspace_id,project_id,plan_id,first_comparison_id,next_comparison_id)
            VALUES (w,p,$3,(proof->>'comparison_id')::uuid,next_id);
            RETURN true;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.next_restricted_successor(uuid,uuid,uuid),
            ar.bind_restricted_successor(uuid,uuid,uuid,text,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.next_restricted_successor(uuid,uuid,uuid),
            ar.bind_restricted_successor(uuid,uuid,uuid,text,text) TO ar_evaluator;

        CREATE FUNCTION ar.guard_restricted_successor_phase()
        RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF NEW.iteration=2 AND NOT EXISTS (
                SELECT FROM ar.restricted_successor_bindings sb
                JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
                JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
                WHERE (sb.workspace_id,sb.project_id,sb.plan_id,sb.next_comparison_id)
                    =(NEW.workspace_id,NEW.project_id,NEW.plan_id,NEW.comparison_id)
                    AND a.approved_by=NEW.approved_by AND NEW.deadline<=a.deadline
                    AND NEW.deadline<=NEW.created_at+make_interval(secs=>a.max_execution_seconds)
                    AND r.stage_limit>=4 AND r.control_state='running'
            ) THEN RAISE EXCEPTION 'successor phase requires scoped evaluator and user approval' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.guard_restricted_successor_phase() FROM PUBLIC;
        CREATE TRIGGER guard_restricted_successor_phase BEFORE INSERT ON ar.restricted_execution_phases
            FOR EACH ROW EXECUTE FUNCTION ar.guard_restricted_successor_phase();
    """)
    _claim(adaptive=True)
    _read(adaptive=True)


def downgrade():
    op.execute("""
        ALTER TABLE ar.restricted_successor_bindings NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.restricted_execution_bindings NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.restricted_successor_bindings)
                OR EXISTS (SELECT FROM ar.restricted_execution_bindings WHERE execution_profile<>'integer-decision-v1') THEN
                RAISE EXCEPTION 'retain successor history and execution profiles before downgrading';
            END IF;
        END $$;
        ALTER TABLE ar.restricted_execution_bindings FORCE ROW LEVEL SECURITY;
        DROP TRIGGER guard_restricted_successor_phase ON ar.restricted_execution_phases;
        DROP FUNCTION ar.guard_restricted_successor_phase();
        DROP FUNCTION ar.bind_restricted_successor(uuid,uuid,uuid,text,text), ar.next_restricted_successor(uuid,uuid,uuid);
    """)
    _claim(adaptive=False)
    _read(adaptive=False)
    op.execute("""
        DROP FUNCTION ar.read_restricted_comparison_evaluation(uuid,uuid,uuid,uuid);
        DROP TABLE ar.restricted_successor_bindings;
        DROP POLICY restricted_cohort_definer_record ON ar.restricted_cohorts;
        DROP POLICY restricted_binding_definer_record ON ar.restricted_execution_bindings;
        DROP POLICY restricted_auto_definer_read ON ar.restricted_auto_admissions;
        DROP POLICY restricted_feedback_definer_read ON ar.restricted_feedback;
        ALTER TABLE ar.restricted_feedback DROP COLUMN source_iteration;
        ALTER TABLE ar.restricted_execution_phases DROP COLUMN iteration,
            DROP CONSTRAINT restricted_phases_comparison_unique,
            ADD PRIMARY KEY (workspace_id,project_id,plan_id);
        ALTER TABLE ar.restricted_feedback ADD FOREIGN KEY (workspace_id,project_id,plan_id)
            REFERENCES ar.restricted_execution_phases;
        ALTER TABLE ar.restricted_execution_bindings DROP COLUMN execution_profile;
    """)

def _claim(*, adaptive):
    definition = """
        CREATE OR REPLACE FUNCTION ar.claim_restricted_transport(w uuid, p uuid, owner text, seconds integer, evaluating boolean)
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
                __CANDIDATE__ AS candidate,
                CASE WHEN evaluating THEN b.evaluation_sha256 ELSE NULL END AS evaluation_sha256,
                b.plan_sha256, __PROFILE__ j.fencing_token + 1 AS fence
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
    """
    proposed = """
CASE WHEN phase.iteration=2 THEN (
                    SELECT f.proposal FROM ar.restricted_successor_bindings sb
                    JOIN ar.restricted_feedback f USING (workspace_id,project_id,plan_id)
                    WHERE (sb.workspace_id,sb.project_id,sb.plan_id,sb.next_comparison_id)
                         =(phase.workspace_id,phase.project_id,phase.plan_id,phase.comparison_id)
                ) ELSE (SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256' = b.candidate_version LIMIT 1) END
    """
    previous = """
(SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256' = b.candidate_version LIMIT 1)
    """
    op.execute(definition.replace("__CANDIDATE__", proposed if adaptive else previous).replace(
        "__PROFILE__", "b.execution_profile, phase.iteration," if adaptive else ""))


def _read(*, adaptive):
    definition = """
        CREATE OR REPLACE FUNCTION ar.read_restricted_evaluation(w uuid,p uuid,plan uuid)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT jsonb_build_object('cases',score.case_count,'baseline_correct',score.baseline_correct,
                'candidate_correct',score.candidate_correct,'baseline_receipt_sha256',score.baseline_receipt_sha256,
                'candidate_receipt_sha256',score.candidate_receipt_sha256)
            FROM ar.restricted_execution_phases phase
            JOIN ar.restricted_execution_receipts receipt USING (workspace_id,project_id,execution_job_id)
            JOIN ar.restricted_evaluation_results score USING (workspace_id,project_id,evaluation_job_id)
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(score.workspace_id,score.project_id,score.evaluation_job_id)
            WHERE w = ar.workspace_context() AND (phase.workspace_id,phase.project_id,phase.plan_id)=(w,p,$3)
                AND j.status='succeeded' __ITERATION__
        $$;
    """
    op.execute(definition.replace("__ITERATION__", "AND phase.iteration=1" if adaptive else ""))
    if adaptive:
        op.execute("""
        CREATE OR REPLACE FUNCTION ar.read_restricted_comparison_evaluation(w uuid,p uuid,plan uuid,comparison uuid)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            SELECT jsonb_build_object('cases',score.case_count,'baseline_correct',score.baseline_correct,
                'candidate_correct',score.candidate_correct,'baseline_receipt_sha256',score.baseline_receipt_sha256,
                'candidate_receipt_sha256',score.candidate_receipt_sha256)
            FROM ar.restricted_execution_phases phase
            JOIN ar.restricted_execution_receipts receipt USING (workspace_id,project_id,execution_job_id)
            JOIN ar.restricted_evaluation_results score USING (workspace_id,project_id,evaluation_job_id)
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(score.workspace_id,score.project_id,score.evaluation_job_id)
            WHERE w = ar.workspace_context() AND (phase.workspace_id,phase.project_id,phase.plan_id)=(w,p,$3)
                AND j.status='succeeded' AND phase.comparison_id=$4
        $$;
            REVOKE ALL ON FUNCTION ar.read_restricted_comparison_evaluation(uuid,uuid,uuid,uuid) FROM PUBLIC;
            GRANT EXECUTE ON FUNCTION ar.read_restricted_comparison_evaluation(uuid,uuid,uuid,uuid)
                TO ar_control, ar_research;
        """)

