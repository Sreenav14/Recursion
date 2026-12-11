"""Durable owner request and independent, exact-plan Python route decision."""
from alembic import op

revision = "0099_python_plan_review"
down_revision = "0098_object_successor_manifest"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE ar.python_plan_review_requests (
        workspace_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
        plan_sha256 ar.sha256 NOT NULL, requested_by uuid NOT NULL REFERENCES ar.users(id),
        requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(workspace_id,project_id,plan_id),
        UNIQUE(workspace_id,project_id,plan_id,plan_sha256),
        FOREIGN KEY(workspace_id,project_id,plan_id) REFERENCES ar.research_intakes(workspace_id,project_id,id)
    );
    CREATE TABLE ar.python_plan_review_decisions (
        workspace_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
        plan_sha256 ar.sha256 NOT NULL, status text NOT NULL CHECK (status IN ('approved','declined')),
        profile text, profile_revision integer, contract_sha256 ar.sha256,
        reason text CHECK (reason IN ('no_approved_dataset','no_approved_baseline','policy_mismatch','out_of_scope')),
        decided_by name NOT NULL, decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(workspace_id,project_id,plan_id),
        FOREIGN KEY(workspace_id,project_id,plan_id,plan_sha256) REFERENCES ar.python_plan_review_requests(workspace_id,project_id,plan_id,plan_sha256),
        CHECK ((status='approved' AND profile IS NOT NULL AND profile_revision>0
                AND profile_revision IS NOT NULL AND contract_sha256 IS NOT NULL AND reason IS NULL)
            OR (status='declined' AND profile IS NULL AND profile_revision IS NULL
                AND contract_sha256 IS NULL AND reason IS NOT NULL))
    );
    ALTER TABLE ar.python_plan_review_requests ENABLE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_plan_review_requests FORCE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_plan_review_decisions ENABLE ROW LEVEL SECURITY;
    ALTER TABLE ar.python_plan_review_decisions FORCE ROW LEVEL SECURITY;
    CREATE POLICY review_request_definer_scope ON ar.python_plan_review_requests TO CURRENT_USER
        USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
    CREATE POLICY review_request_control_read ON ar.python_plan_review_requests FOR SELECT TO ar_control
        USING (workspace_id=ar.workspace_context());
    CREATE POLICY review_request_owner_insert ON ar.python_plan_review_requests FOR INSERT TO ar_control
        WITH CHECK (workspace_id=ar.workspace_context()
          AND requested_by=nullif(current_setting('app.user_id',true),'')::uuid
          AND EXISTS (SELECT FROM ar.memberships m WHERE m.workspace_id=python_plan_review_requests.workspace_id
                      AND m.user_id=python_plan_review_requests.requested_by AND m.role='owner')
          AND EXISTS (SELECT FROM ar.research_intakes i WHERE
            (i.workspace_id,i.project_id,i.id,i.plan_sha256)=(python_plan_review_requests.workspace_id,
             python_plan_review_requests.project_id,python_plan_review_requests.plan_id,python_plan_review_requests.plan_sha256)
            AND i.plan->'python_evaluation_draft'='true'::jsonb));
    CREATE POLICY independent_review_decision_scope ON ar.python_plan_review_decisions TO CURRENT_USER
        USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
    CREATE TRIGGER immutable_python_plan_review_request BEFORE UPDATE OR DELETE ON ar.python_plan_review_requests
        FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
    CREATE TRIGGER immutable_python_plan_review_decision BEFORE UPDATE OR DELETE ON ar.python_plan_review_decisions
        FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
    REVOKE ALL ON ar.python_plan_review_requests, ar.python_plan_review_decisions FROM PUBLIC;
    GRANT SELECT, INSERT ON ar.python_plan_review_requests TO ar_control;

    CREATE FUNCTION ar.pending_python_plan_reviews(w uuid,p uuid,batch_size integer)
    RETURNS TABLE(plan_id uuid, plan_sha256 text, review_plan jsonb)
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT q.plan_id,q.plan_sha256::text,jsonb_build_object(
            'objective',i.plan->'objective','constraints',coalesce(i.plan->'constraints','[]'::jsonb),
            'work_limits',i.plan->'work_limits','revision',i.plan->'revision'
        )
        FROM ar.python_plan_review_requests q
        JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id,i.plan_sha256)=(w,p,q.plan_id,q.plan_sha256)
        WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER')
          AND ar.sandbox_scope_active(w,p) AND (q.workspace_id,q.project_id)=(w,p)
          AND i.plan->'python_evaluation_draft'='true'::jsonb
          AND NOT EXISTS (SELECT FROM ar.research_intakes n WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(w,p,q.plan_id))
          AND NOT EXISTS (SELECT FROM ar.python_plan_review_decisions d WHERE (d.workspace_id,d.project_id,d.plan_id)=(w,p,q.plan_id))
          AND NOT EXISTS (SELECT FROM ar.research_runs r WHERE (r.workspace_id,r.project_id,r.plan_id)=(w,p,q.plan_id))
        ORDER BY q.requested_at,q.plan_id
        LIMIT CASE WHEN batch_size BETWEEN 1 AND 20 THEN batch_size ELSE 0 END
    $$;

    CREATE FUNCTION ar.decide_python_plan_review(
        w uuid,p uuid,plan uuid,digest text,decision text,slug text,ver integer,contract text,decision_reason text
    )
    RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    DECLARE approved jsonb;
    BEGIN
        IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
            OR NOT ar.sandbox_scope_active(w,p) OR decision IS NULL OR decision NOT IN ('approved','declined')
        THEN RETURN false; END IF;
        IF NOT EXISTS (
            SELECT FROM ar.python_plan_review_requests q
            JOIN ar.research_intakes i ON (i.workspace_id,i.project_id,i.id,i.plan_sha256)=(w,p,q.plan_id,q.plan_sha256)
            WHERE (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=($1,$2,$3,$4)
              AND i.plan->'python_evaluation_draft'='true'::jsonb
              AND NOT EXISTS (SELECT FROM ar.research_intakes n WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=($1,$2,$3))
              AND NOT EXISTS (SELECT FROM ar.research_runs r WHERE (r.workspace_id,r.project_id,r.plan_id)=($1,$2,$3))
        ) THEN RETURN false; END IF;
        IF decision='approved' THEN
            approved := ar.approved_execution_profile(w,p,slug,ver);
            IF approved IS NULL OR contract IS NULL OR approved->>'contract_sha256' IS DISTINCT FROM contract
                OR approved->>'execution_adapter' IS DISTINCT FROM 'research-python-v2'
                OR approved->>'evaluator_adapter' IS DISTINCT FROM 'numeric-metrics'
                OR decision_reason IS NOT NULL
            THEN RETURN false; END IF;
        ELSIF decision_reason IS NULL OR decision_reason NOT IN (
            'no_approved_dataset','no_approved_baseline','policy_mismatch','out_of_scope'
        ) OR slug IS NOT NULL OR ver IS NOT NULL OR contract IS NOT NULL THEN RETURN false;
        END IF;
        INSERT INTO ar.python_plan_review_decisions VALUES (
            w,p,plan,digest,decision,slug,ver,contract,decision_reason,session_user,clock_timestamp()
        ) ON CONFLICT DO NOTHING;
        RETURN FOUND;
    END $$;

    CREATE FUNCTION ar.python_plan_review_view(w uuid,p uuid,plan uuid,digest text)
    RETURNS TABLE(status text, reason text, requested_at timestamptz, decided_at timestamptz)
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT CASE WHEN d.status='approved' AND
                ar.approved_execution_profile(w,p,d.profile,d.profile_revision)->>'contract_sha256' IS DISTINCT FROM d.contract_sha256
                    THEN 'approval_stale'
                ELSE coalesce(d.status,'pending') END,
            d.reason,q.requested_at,d.decided_at
        FROM ar.python_plan_review_requests q
        LEFT JOIN ar.python_plan_review_decisions d USING(workspace_id,project_id,plan_id,plan_sha256)
        WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
          AND ar.sandbox_scope_active(w,p)
          AND (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=($1,$2,$3,$4)
    $$;
    CREATE FUNCTION ar.python_plan_review_allows_baseline(
        w uuid,p uuid,plan uuid,digest text,slug text,ver integer,contract text
    )
    RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT coalesce(w=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER')
          AND ar.sandbox_scope_active(w,p)
          AND EXISTS (
            SELECT FROM ar.research_intakes i
            LEFT JOIN ar.python_plan_review_requests q ON
              (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=(w,p,i.id,i.plan_sha256)
            LEFT JOIN ar.python_plan_review_decisions d ON
              (d.workspace_id,d.project_id,d.plan_id,d.plan_sha256)=(w,p,q.plan_id,q.plan_sha256)
            WHERE (i.workspace_id,i.project_id,i.id,i.plan_sha256)=($1,$2,$3,$4)
              AND i.plan->'python_evaluation_draft'='true'::jsonb
              AND NOT EXISTS (SELECT FROM ar.research_intakes n WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=($1,$2,$3))
              AND (
                (q.plan_id IS NULL AND i.plan->'python_plan_review_required' IS DISTINCT FROM 'true'::jsonb) OR
                (d.status='approved' AND (d.profile,d.profile_revision,d.contract_sha256)=(slug,ver,contract)
                    AND ar.approved_execution_profile(w,p,slug,ver)->>'contract_sha256'=contract)
              )
          ),false)
    $$;

    REVOKE ALL ON FUNCTION ar.pending_python_plan_reviews(uuid,uuid,integer),
        ar.decide_python_plan_review(uuid,uuid,uuid,text,text,text,integer,text,text),
        ar.python_plan_review_allows_baseline(uuid,uuid,uuid,text,text,integer,text),
        ar.python_plan_review_view(uuid,uuid,uuid,text) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION ar.pending_python_plan_reviews(uuid,uuid,integer),
        ar.decide_python_plan_review(uuid,uuid,uuid,text,text,text,integer,text,text),
        ar.python_plan_review_allows_baseline(uuid,uuid,uuid,text,text,integer,text) TO ar_evaluator;
    GRANT EXECUTE ON FUNCTION ar.python_plan_review_view(uuid,uuid,uuid,text) TO ar_control;
    """)


def downgrade():
    op.execute("""
    DROP FUNCTION ar.python_plan_review_view(uuid,uuid,uuid,text),
        ar.decide_python_plan_review(uuid,uuid,uuid,text,text,text,integer,text,text),
        ar.python_plan_review_allows_baseline(uuid,uuid,uuid,text,text,integer,text),
        ar.pending_python_plan_reviews(uuid,uuid,integer);
    DROP TABLE ar.python_plan_review_decisions, ar.python_plan_review_requests;
    """)
