"""Require durable independent review before opted-in Python research dispatch."""

from alembic import op

revision = "0091_reviewed_object_admission"
down_revision = "0090_runtime_catalog"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.object_evaluation_approvals (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            comparison_id uuid NOT NULL,
            plan_sha256 ar.sha256 NOT NULL,
            proposal_sha256 ar.sha256 NOT NULL,
            approval_sha256 ar.sha256 NOT NULL,
            minimum_improvement numeric NOT NULL CHECK (minimum_improvement BETWEEN 0 AND 1000000000000),
            approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id,project_id,plan_id),
            FOREIGN KEY (workspace_id,project_id,plan_id,comparison_id) REFERENCES ar.object_research_bindings
        );
        ALTER TABLE ar.object_evaluation_approvals ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.object_evaluation_approvals FORCE ROW LEVEL SECURITY;
        CREATE POLICY object_approval_definer ON ar.object_evaluation_approvals TO CURRENT_USER
            USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
        REVOKE ALL ON ar.object_evaluation_approvals FROM PUBLIC;
        CREATE TRIGGER immutable_object_evaluation_approval BEFORE UPDATE OR DELETE ON ar.object_evaluation_approvals
            FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

        CREATE FUNCTION ar.bind_reviewed_object_research(
            w uuid,p uuid,plan uuid,comparison uuid,spec jsonb,baseline_bytes bytea,candidate_bytes bytea,
            environment_bytes bytea,proposal_bytes bytea,approval_bytes bytea)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE
            approval jsonb;
            proposal jsonb;
            draft jsonb;
            pin text;
            approval_hash text;
            registered jsonb;
        BEGIN
            IF w IS NULL OR p IS NULL OR $3 IS NULL OR $4 IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER') OR NOT ar.sandbox_scope_active(w,p)
                OR coalesce(octet_length(proposal_bytes),0) NOT BETWEEN 1 AND 4096
                OR coalesce(octet_length(approval_bytes),0) NOT BETWEEN 1 AND 8192
                OR coalesce(octet_length(baseline_bytes),0) NOT BETWEEN 1 AND 48000
                OR coalesce(octet_length(candidate_bytes),0) NOT BETWEEN 1 AND 48000
                OR coalesce(octet_length(environment_bytes),0) NOT BETWEEN 1 AND 48000
            THEN RETURN false; END IF;
            approval:=convert_from(approval_bytes,'UTF8')::jsonb;
            proposal:=convert_from(proposal_bytes,'UTF8')::jsonb;
            approval_hash:=encode(sha256(approval_bytes),'hex');
            SELECT r.plan_sha256,i_draft INTO pin,draft FROM ar.research_runs r
            JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
            JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id)=(r.workspace_id,r.project_id,r.plan_id)
            CROSS JOIN LATERAL (SELECT r.investigation_evidence#>'{proposal,python_evaluation_proposal}' AS i_draft) d
            WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,$3)
                AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
                AND a.deadline>clock_timestamp()+interval '10 seconds'
                AND i.plan_sha256=r.plan_sha256 AND i.plan->'python_evaluation_draft'='true'::jsonb
                AND r.objective_review AND r.control_state='running'
            FOR UPDATE OF r;
            IF pin IS NULL OR jsonb_typeof(draft) IS DISTINCT FROM 'object'
                OR draft IS DISTINCT FROM proposal
                OR approval->>'workspace_id' IS DISTINCT FROM w::text
                OR approval->>'project_id' IS DISTINCT FROM p::text
                OR approval->>'plan_id' IS DISTINCT FROM $3::text
                OR approval->>'plan_sha256' IS DISTINCT FROM pin
                OR approval->>'proposal_sha256' IS DISTINCT FROM encode(sha256(proposal_bytes),'hex')
                OR approval->>'split' IS DISTINCT FROM 'development'
                OR approval->>'dataset' IS DISTINCT FROM proposal->>'dataset'
                OR approval->>'reference_baseline' IS DISTINCT FROM proposal->>'reference_baseline'
                OR approval->>'resource_profile' IS DISTINCT FROM proposal->>'resource_profile'
                OR approval->>'metric' IS DISTINCT FROM proposal->>'metric'
                OR approval->'k' IS DISTINCT FROM proposal->'k'
                OR approval->>'metric' IS DISTINCT FROM spec->>'metric'
                OR approval->'k' IS DISTINCT FROM spec->'k'
                OR approval->'minimum_improvement' IS DISTINCT FROM proposal->'minimum_improvement'
                OR jsonb_typeof(approval->'minimum_improvement') IS DISTINCT FROM 'number'
                OR approval->>'baseline_version_sha256' IS DISTINCT FROM
                    (convert_from(baseline_bytes,'UTF8')::jsonb)->>'version_sha256'
                OR approval->>'environment_sha256' IS DISTINCT FROM encode(sha256(environment_bytes),'hex')
            THEN RETURN false; END IF;
            registered:=ar.approved_execution_profile(w,p,spec->>'baseline_profile',(spec->>'baseline_revision')::integer);
            IF registered IS NULL
                OR (registered->>'dataset_id',registered->>'dataset_version_id',
                    registered->>'development_split_id',registered->>'output_schema_sha256')
                  IS DISTINCT FROM
                   (approval->>'dataset_id',approval->>'dataset_version_id',
                    approval->>'development_split_id',approval->>'output_schema_sha256')
            THEN RETURN false; END IF;
            IF EXISTS (SELECT FROM ar.object_evaluation_approvals a
                WHERE (a.workspace_id,a.project_id,a.plan_id)=(w,p,$3)) THEN
                RETURN EXISTS (SELECT FROM ar.object_evaluation_approvals a
                    WHERE (a.workspace_id,a.project_id,a.plan_id,a.comparison_id)=(w,p,$3,$4)
                      AND a.approval_sha256=approval_hash
                      AND ar.object_profiles_live(w,p,$3,$4))
                    AND ar.bind_object_research(w,p,$3,$4,spec,baseline_bytes,candidate_bytes,environment_bytes);
            END IF;
            IF EXISTS (SELECT FROM ar.restricted_execution_phases f
                WHERE (f.workspace_id,f.project_id,f.plan_id)=(w,p,$3)) THEN RETURN false; END IF;
            IF NOT ar.bind_object_research(w,p,$3,$4,spec,baseline_bytes,candidate_bytes,environment_bytes)
            THEN RETURN false; END IF;
            INSERT INTO ar.object_evaluation_approvals (workspace_id,project_id,plan_id,comparison_id,
                plan_sha256,proposal_sha256,approval_sha256,minimum_improvement)
            VALUES (w,p,$3,$4,pin,approval->>'proposal_sha256',approval_hash,
                    (approval->>'minimum_improvement')::numeric);
            RETURN true;
        END;
        $$;

        CREATE FUNCTION ar.next_reviewed_object_admission(w uuid,p uuid)
        RETURNS TABLE (plan_id uuid,comparison_id uuid,approved_by uuid,max_seconds smallint,deadline timestamptz)
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT r.plan_id,review.comparison_id,a.approved_by,a.max_execution_seconds,a.deadline
            FROM ar.object_evaluation_approvals review
            JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
            JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
            WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
                AND ar.sandbox_scope_active(w,p) AND (r.workspace_id,r.project_id)=(w,p)
                AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
                AND review.plan_sha256=r.plan_sha256 AND a.deadline>clock_timestamp()+interval '10 seconds'
                AND ar.object_admission_pins(w,p,r.plan_id,review.comparison_id) IS NOT NULL
                AND ar.object_runtime_ready(w,p,r.plan_id,review.comparison_id)
                AND NOT EXISTS (SELECT FROM ar.restricted_execution_phases f
                    WHERE (f.workspace_id,f.project_id,f.plan_id)=(w,p,r.plan_id))
            ORDER BY a.deadline,r.plan_id LIMIT 1 FOR UPDATE OF r SKIP LOCKED
        $$;

        CREATE FUNCTION ar.guard_reviewed_object_initial_phase()
        RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            IF NEW.iteration=1 AND EXISTS (
                SELECT FROM ar.research_intakes i
                WHERE (i.workspace_id,i.project_id,i.id)=(NEW.workspace_id,NEW.project_id,NEW.plan_id)
                    AND i.plan->'python_evaluation_draft'='true'::jsonb
            ) AND NOT EXISTS (
                SELECT FROM ar.object_evaluation_approvals review
                JOIN ar.restricted_auto_admissions a USING (workspace_id,project_id,plan_id)
                JOIN ar.research_runs r USING (workspace_id,project_id,plan_id)
                WHERE (review.workspace_id,review.project_id,review.plan_id,review.comparison_id)
                    =(NEW.workspace_id,NEW.project_id,NEW.plan_id,NEW.comparison_id)
                    AND review.plan_sha256=r.plan_sha256
                    AND (a.plan_sha256,a.deadline,a.approved_by)=(r.plan_sha256,r.work_deadline,r.approved_by)
                    AND a.approved_by=NEW.approved_by AND NEW.deadline<=a.deadline
                    AND NEW.deadline<=NEW.created_at+make_interval(secs=>a.max_execution_seconds)
                    AND ar.object_admission_pins(NEW.workspace_id,NEW.project_id,NEW.plan_id,NEW.comparison_id) IS NOT NULL
                    AND ar.object_runtime_ready(NEW.workspace_id,NEW.project_id,NEW.plan_id,NEW.comparison_id)
            ) THEN RAISE EXCEPTION 'Python experiment requires exact independent and user approval' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER guard_reviewed_object_initial_phase BEFORE INSERT ON ar.restricted_execution_phases
            FOR EACH ROW EXECUTE FUNCTION ar.guard_reviewed_object_initial_phase();
        REVOKE ALL ON FUNCTION ar.bind_reviewed_object_research(uuid,uuid,uuid,uuid,jsonb,bytea,bytea,bytea,bytea,bytea),
            ar.next_reviewed_object_admission(uuid,uuid), ar.guard_reviewed_object_initial_phase() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.bind_reviewed_object_research(uuid,uuid,uuid,uuid,jsonb,bytea,bytea,bytea,bytea,bytea) TO ar_evaluator;
        GRANT EXECUTE ON FUNCTION ar.next_reviewed_object_admission(uuid,uuid) TO ar_control;
    """)


def downgrade():
    op.execute("""
        ALTER TABLE ar.object_evaluation_approvals NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.object_evaluation_approvals) THEN
                RAISE EXCEPTION 'preserve independent Python approval and campaign history';
            END IF;
        END $$;
        DROP TRIGGER guard_reviewed_object_initial_phase ON ar.restricted_execution_phases;
        DROP FUNCTION ar.guard_reviewed_object_initial_phase(), ar.next_reviewed_object_admission(uuid,uuid),
            ar.bind_reviewed_object_research(uuid,uuid,uuid,uuid,jsonb,bytea,bytea,bytea,bytea,bytea);
        DROP TABLE ar.object_evaluation_approvals;
    """)
