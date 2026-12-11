"""Owner-visible exact Python package drafts; only the evaluator can approve."""
from alembic import op

revision = "0101_python_evaluation_package"
down_revision = "0100_python_plan_authorization"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE ar.python_evaluation_packages (
        workspace_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
        plan_sha256 ar.sha256 NOT NULL, package_sha256 ar.sha256 NOT NULL,
        profile text NOT NULL, profile_revision integer NOT NULL, contract_sha256 ar.sha256 NOT NULL,
        draft jsonb NOT NULL CHECK (jsonb_typeof(draft)='object' AND octet_length(draft::text)<=118000),
        requested_by uuid NOT NULL REFERENCES ar.users(id),
        requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(workspace_id,project_id,plan_id),
        UNIQUE(workspace_id,project_id,plan_id,package_sha256),
        FOREIGN KEY(workspace_id,project_id,plan_id,plan_sha256)
           REFERENCES ar.python_plan_review_requests(workspace_id,project_id,plan_id,plan_sha256),
        FOREIGN KEY(workspace_id,project_id,profile,profile_revision,contract_sha256)
           REFERENCES ar.execution_profiles(workspace_id,project_id,profile,revision,contract_sha256)
    );
    CREATE TABLE ar.python_evaluation_package_reviews (
        workspace_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
        package_sha256 ar.sha256 NOT NULL, cohort_sha256 ar.sha256 NOT NULL,
        reviewed_by name NOT NULL, reviewed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        reused_source_plan_id uuid,
        FOREIGN KEY(workspace_id,project_id,reused_source_plan_id,package_sha256)
           REFERENCES ar.python_evaluation_packages(workspace_id,project_id,plan_id,package_sha256),
        PRIMARY KEY(workspace_id,project_id,plan_id),
        FOREIGN KEY(workspace_id,project_id,plan_id,package_sha256)
           REFERENCES ar.python_evaluation_packages(workspace_id,project_id,plan_id,package_sha256)
    );
    ALTER TABLE ar.python_evaluation_packages ENABLE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_evaluation_packages FORCE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_evaluation_package_reviews ENABLE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_evaluation_package_reviews FORCE ROW LEVEL SECURITY;
    CREATE POLICY evaluator_package_definer ON ar.python_evaluation_packages TO CURRENT_USER
       USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
    CREATE POLICY evaluator_package_review_definer ON ar.python_evaluation_package_reviews TO CURRENT_USER
       USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
    CREATE POLICY evaluator_package_control_read ON ar.python_evaluation_packages FOR SELECT TO ar_control
       USING (workspace_id=ar.workspace_context());
    CREATE POLICY evaluator_package_control_insert ON ar.python_evaluation_packages FOR INSERT TO ar_control
       WITH CHECK (workspace_id=ar.workspace_context()
           AND requested_by=nullif(current_setting('app.user_id',true),'')::uuid
           AND EXISTS (SELECT FROM ar.memberships m WHERE m.workspace_id=python_evaluation_packages.workspace_id
             AND m.user_id=python_evaluation_packages.requested_by AND m.role='owner')
           AND EXISTS (SELECT FROM ar.python_plan_review_requests q
             WHERE (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256,q.requested_by)=
               (python_evaluation_packages.workspace_id,python_evaluation_packages.project_id,
                python_evaluation_packages.plan_id,python_evaluation_packages.plan_sha256,python_evaluation_packages.requested_by)));
    CREATE TRIGGER immutable_evaluator_package BEFORE UPDATE OR DELETE ON ar.python_evaluation_packages
       FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
    CREATE TRIGGER immutable_evaluator_package_review BEFORE UPDATE OR DELETE ON ar.python_evaluation_package_reviews
       FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
    REVOKE ALL ON ar.python_evaluation_packages,ar.python_evaluation_package_reviews FROM PUBLIC;
    GRANT SELECT (workspace_id,project_id,plan_id,plan_sha256,package_sha256,profile,profile_revision,
      contract_sha256,requested_at), INSERT ON ar.python_evaluation_packages TO ar_control;

    CREATE FUNCTION ar.pending_python_evaluation_packages(w uuid,p uuid,batch_size integer)
    RETURNS TABLE(plan_id uuid,plan_sha256 text,package_sha256 text,profile text,profile_revision integer,
                  contract_sha256 text,draft jsonb,development_split_id uuid)
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT q.plan_id,q.plan_sha256::text,q.package_sha256::text,q.profile,q.profile_revision,
               q.contract_sha256::text,q.draft,x.development_split_id
        FROM ar.python_evaluation_packages q
        JOIN ar.execution_profiles x ON (x.workspace_id,x.project_id,x.profile,x.revision,x.contract_sha256)=
                                        (q.workspace_id,q.project_id,q.profile,q.profile_revision,q.contract_sha256)
        WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER')
          AND ar.sandbox_scope_active(w,p) AND (q.workspace_id,q.project_id)=(w,p)
          AND x.execution_adapter='research-python-v2' AND x.evaluator_adapter='numeric-metrics'
          AND ar.execution_profile_inputs_live(x)
          AND EXISTS (SELECT FROM ar.pending_python_plan_reviews(w,p,20) r
                      WHERE (r.plan_id,r.plan_sha256)=(q.plan_id,q.plan_sha256))
          AND NOT EXISTS (SELECT FROM ar.python_evaluation_package_reviews reviewed
             WHERE (reviewed.workspace_id,reviewed.project_id,reviewed.plan_id)=(w,p,q.plan_id))
        ORDER BY q.requested_at,q.plan_id
        LIMIT CASE WHEN batch_size BETWEEN 1 AND 8 THEN batch_size ELSE 0 END
    $$;

    CREATE FUNCTION ar.finish_python_evaluation_package(
        w uuid,p uuid,plan uuid,plan_digest text,package_digest text,cohort_digest text
    )
    RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    DECLARE q ar.python_evaluation_packages;
    BEGIN
        IF w IS DISTINCT FROM ar.workspace_context() OR NOT ar.sandbox_scope_active(w,p)
           OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
           OR cohort_digest IS NULL OR cohort_digest !~ '^[a-f0-9]{64}$' THEN RETURN false; END IF;
        SELECT x.* INTO q FROM ar.python_evaluation_packages x
            WHERE (x.workspace_id,x.project_id,x.plan_id,x.plan_sha256,x.package_sha256)
                =(w,p,plan,plan_digest,package_digest) FOR UPDATE;
        IF NOT FOUND OR ar.approved_execution_profile(w,p,q.profile,q.profile_revision)->>'contract_sha256'
                IS DISTINCT FROM q.contract_sha256 THEN RETURN false; END IF;
        IF NOT ar.decide_python_plan_review(w,p,plan,plan_digest,'approved',q.profile,q.profile_revision,
                                            q.contract_sha256,NULL) THEN RETURN false; END IF;
        INSERT INTO ar.python_evaluation_package_reviews
          (workspace_id,project_id,plan_id,package_sha256,cohort_sha256,reviewed_by)
        VALUES (w,p,plan,package_digest,cohort_digest,session_user);
        RETURN true;
    END $$;

    CREATE FUNCTION ar.approved_python_evaluation_package(w uuid,p uuid,plan uuid,plan_digest text)
    RETURNS TABLE(plan_id uuid, plan_sha256 text, profile text, profile_revision integer,
                  contract_sha256 text,draft jsonb,cohort_sha256 text)
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT q.plan_id,q.plan_sha256::text,q.profile,q.profile_revision,q.contract_sha256::text,q.draft,r.cohort_sha256::text
        FROM ar.python_evaluation_packages q JOIN ar.python_evaluation_package_reviews r
          USING(workspace_id,project_id,plan_id,package_sha256)
        WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER')
          AND ar.sandbox_scope_active(w,p)
          AND (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=(w,p,plan,plan_digest)
          AND ar.python_plan_review_allows_baseline(w,p,q.plan_id,q.plan_sha256,q.profile,q.profile_revision,q.contract_sha256)
        LIMIT 1
    $$;

    -- The alternate path neither invents nor approves any source asset.
    -- It only reuses one previously independent, exact compatible development package.
    CREATE FUNCTION ar.reusable_python_evaluation_package(w uuid,p uuid,destination uuid,destination_sha text)
    RETURNS TABLE(source_plan_id uuid, package_sha256 text, cohort_sha256 text,
                  profile text, profile_revision integer, contract_sha256 text,draft jsonb)
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        WITH target AS (
            SELECT q.plan_id,i.plan
            FROM ar.python_plan_review_requests q
            JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id,i.plan_sha256)=
                                         (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)
            JOIN ar.memberships m ON (m.workspace_id,m.user_id)=(q.workspace_id,q.requested_by) AND m.role='owner'
            WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER')
              AND ar.sandbox_scope_active(w,p)
              AND (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=(w,p,destination,destination_sha)
              AND i.plan->'python_evaluation_draft'='true'::jsonb
              AND NOT EXISTS (SELECT FROM ar.research_intakes n
                  WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(w,p,destination))
              AND NOT EXISTS (SELECT FROM ar.python_plan_review_decisions n
                  WHERE (n.workspace_id,n.project_id,n.plan_id)=(w,p,destination))
              AND NOT EXISTS (SELECT FROM ar.research_runs n
                  WHERE (n.workspace_id,n.project_id,n.plan_id)=(w,p,destination))
              AND NOT EXISTS (SELECT FROM ar.python_evaluation_packages n
                  WHERE (n.workspace_id,n.project_id,n.plan_id)=(w,p,destination))
        ), compatible AS (
            SELECT DISTINCT ON (old.package_sha256,receipt.cohort_sha256,old.contract_sha256)
                   old.plan_id,old.package_sha256,receipt.cohort_sha256,old.profile,
                   old.profile_revision,old.contract_sha256,old.draft
            FROM target
            JOIN ar.python_evaluation_packages old ON (old.workspace_id,old.project_id)=(w,p)
            JOIN ar.python_evaluation_package_reviews receipt
                ON (receipt.workspace_id,receipt.project_id,receipt.plan_id,receipt.package_sha256)
                   =(old.workspace_id,old.project_id,old.plan_id,old.package_sha256)
            JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id,i.plan_sha256)=
                                         (old.workspace_id,old.project_id,old.plan_id,old.plan_sha256)
            WHERE old.plan_id<>target.plan_id
              AND i.plan->'python_evaluation_draft'='true'::jsonb
              AND i.plan->>'objective'=target.plan->>'objective'
              AND coalesce(i.plan->'constraints','[]'::jsonb)=coalesce(target.plan->'constraints','[]'::jsonb)
              AND i.plan->'domain' IS NOT DISTINCT FROM target.plan->'domain'
              AND i.plan->'work_limits' IS NOT DISTINCT FROM target.plan->'work_limits'
              AND i.plan->'require_objective_completeness'
                    IS NOT DISTINCT FROM target.plan->'require_objective_completeness'
              AND ar.approved_execution_profile(w,p,old.profile,old.profile_revision)->>'contract_sha256'=old.contract_sha256
            ORDER BY old.package_sha256,receipt.cohort_sha256,old.contract_sha256,old.plan_id
            LIMIT 2
        )
        SELECT c.plan_id,c.package_sha256::text,c.cohort_sha256::text,c.profile,
               c.profile_revision,c.contract_sha256::text,c.draft
        FROM compatible c WHERE (SELECT count(*) FROM compatible)=1
    $$;

    CREATE FUNCTION ar.reuse_python_evaluation_package(
        w uuid,p uuid,destination uuid,destination_sha text,source_plan uuid,package_digest text
    )
    RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    DECLARE candidate record; actor uuid;
    BEGIN
        IF w IS DISTINCT FROM ar.workspace_context() OR NOT ar.sandbox_scope_active(w,p)
           OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER') THEN RETURN false; END IF;
        SELECT q.requested_by INTO actor FROM ar.python_plan_review_requests q
            WHERE (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=(w,p,destination,destination_sha)
            FOR UPDATE;
        IF NOT FOUND THEN RETURN false; END IF;
        SELECT * INTO candidate FROM ar.reusable_python_evaluation_package(w,p,destination,destination_sha);
        IF NOT FOUND OR candidate.source_plan_id IS DISTINCT FROM source_plan
           OR candidate.package_sha256 IS DISTINCT FROM package_digest THEN RETURN false; END IF;
        INSERT INTO ar.python_evaluation_packages
          (workspace_id,project_id,plan_id,plan_sha256,package_sha256,profile,profile_revision,contract_sha256,draft,requested_by)
        VALUES (w,p,destination,destination_sha,candidate.package_sha256,candidate.profile,
                candidate.profile_revision,candidate.contract_sha256,candidate.draft,actor)
        ON CONFLICT DO NOTHING;
        IF NOT FOUND THEN RETURN false; END IF;
        IF NOT ar.decide_python_plan_review(w,p,destination,destination_sha,'approved',candidate.profile,
                                            candidate.profile_revision,candidate.contract_sha256,NULL)
        THEN RAISE EXCEPTION 'current independent package reuse no longer eligible' USING ERRCODE='40001'; END IF;
        INSERT INTO ar.python_evaluation_package_reviews
          (workspace_id,project_id,plan_id,package_sha256,cohort_sha256,reviewed_by,reused_source_plan_id)
        VALUES (w,p,destination,candidate.package_sha256,candidate.cohort_sha256,session_user,source_plan);
        RETURN true;
    END $$;

    REVOKE ALL ON FUNCTION ar.reusable_python_evaluation_package(uuid,uuid,uuid,text),
      ar.reuse_python_evaluation_package(uuid,uuid,uuid,text,uuid,text) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION ar.reusable_python_evaluation_package(uuid,uuid,uuid,text),
      ar.reuse_python_evaluation_package(uuid,uuid,uuid,text,uuid,text) TO ar_evaluator;

    CREATE FUNCTION ar.approved_python_package_selector(w uuid,p uuid,requested_plan_id uuid)
    RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT jsonb_build_object('dataset',q.draft#>'{proposal,dataset}',
            'reference_baseline',q.draft#>'{proposal,reference_baseline}',
            'resource_profile',q.draft#>'{proposal,resource_profile}',
            'metric',q.draft#>'{proposal,metric}','k',q.draft#>'{proposal,k}',
            'minimum_improvement',q.draft#>'{proposal,minimum_improvement}')
        FROM ar.python_evaluation_packages q
        JOIN ar.python_evaluation_package_reviews checked USING(workspace_id,project_id,plan_id,package_sha256)
        JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id,i.plan_sha256)=(w,p,q.plan_id,q.plan_sha256)
        WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
          AND ar.sandbox_scope_active(w,p) AND (q.workspace_id,q.project_id,q.plan_id)=(w,p,requested_plan_id)
          AND i.plan->'python_evaluation_draft'='true'::jsonb
          AND ar.approved_execution_profile(w,p,q.profile,q.profile_revision)->>'contract_sha256'=q.contract_sha256
          AND NOT EXISTS (SELECT FROM ar.research_intakes n WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(w,p,requested_plan_id))
    $$;
    REVOKE ALL ON FUNCTION ar.approved_python_package_selector(uuid,uuid,uuid) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION ar.approved_python_package_selector(uuid,uuid,uuid) TO ar_control;

    REVOKE ALL ON FUNCTION ar.pending_python_evaluation_packages(uuid,uuid,integer),
      ar.finish_python_evaluation_package(uuid,uuid,uuid,text,text,text),
      ar.approved_python_evaluation_package(uuid,uuid,uuid,text) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION ar.pending_python_evaluation_packages(uuid,uuid,integer),
      ar.finish_python_evaluation_package(uuid,uuid,uuid,text,text,text),
      ar.approved_python_evaluation_package(uuid,uuid,uuid,text) TO ar_evaluator;
    """)


def downgrade():
    op.execute("""
    ALTER TABLE ar.python_evaluation_packages NO FORCE ROW LEVEL SECURITY;
    DO $$ BEGIN
      IF EXISTS(SELECT FROM ar.python_evaluation_packages)
      THEN RAISE EXCEPTION 'preserve Python evaluation package review history'; END IF;
    END $$;
    DROP FUNCTION ar.approved_python_package_selector(uuid,uuid,uuid),
      ar.reusable_python_evaluation_package(uuid,uuid,uuid,text),
      ar.reuse_python_evaluation_package(uuid,uuid,uuid,text,uuid,text),
      ar.pending_python_evaluation_packages(uuid,uuid,integer),
      ar.finish_python_evaluation_package(uuid,uuid,uuid,text,text,text),
      ar.approved_python_evaluation_package(uuid,uuid,uuid,text);
    DROP TABLE ar.python_evaluation_package_reviews,ar.python_evaluation_packages;
    """)
