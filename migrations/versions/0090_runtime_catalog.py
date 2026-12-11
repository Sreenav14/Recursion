"""Independent runtime catalog revisions, approval and revocation."""

from alembic import op

revision = "0090_runtime_catalog"
down_revision = "0089_object_round_history"
branch_labels = None
depends_on = None

SQL = """
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='ar_runtime_approver') THEN
        CREATE ROLE ar_runtime_approver NOLOGIN;
    END IF;
END $$;
GRANT USAGE ON SCHEMA ar TO ar_runtime_approver;
CREATE TABLE ar.runtime_revisions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    runtime_sha256 ar.sha256 NOT NULL,
    image_ref text NOT NULL CHECK (length(image_ref) BETWEEN 74 AND 240),
    manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest)='object' AND octet_length(manifest::text)<=36000),
    registered_by name NOT NULL DEFAULT session_user,
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id,project_id,runtime_sha256),
    FOREIGN KEY (workspace_id,project_id) REFERENCES ar.projects(workspace_id,id)
);
CREATE TABLE ar.runtime_approvals (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    runtime_sha256 ar.sha256 NOT NULL,
    approved_by name NOT NULL DEFAULT session_user,
    approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id,project_id,runtime_sha256),
    FOREIGN KEY (workspace_id,project_id,runtime_sha256) REFERENCES ar.runtime_revisions
);
CREATE TABLE ar.runtime_revocations (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    runtime_sha256 ar.sha256 NOT NULL,
    revoked_by name NOT NULL DEFAULT session_user,
    revoked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id,project_id,runtime_sha256),
    FOREIGN KEY (workspace_id,project_id,runtime_sha256) REFERENCES ar.runtime_approvals
);

CREATE FUNCTION ar.register_runtime_revision(w uuid,p uuid,wanted text,body bytea)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE m jsonb;
BEGIN
    IF NOT pg_has_role(session_user,'ar_control','MEMBER')
      OR w IS DISTINCT FROM ar.workspace_context() OR NOT ar.sandbox_scope_active(w,p)
      OR coalesce(octet_length(body),0) NOT BETWEEN 2 AND 32000
      OR wanted IS DISTINCT FROM encode(sha256(body),'hex') THEN RETURN false; END IF;
    m:=convert_from(body,'UTF8')::jsonb;
    IF jsonb_typeof(m) IS DISTINCT FROM 'object' OR m->>'schema_version' IS DISTINCT FROM '1'
      OR m->>'platform' IS DISTINCT FROM 'linux/amd64' OR m->>'image_ref' IS NULL
      OR m->>'image_ref' !~ '^[a-z0-9][a-z0-9._:/-]+@sha256:[a-f0-9]{64}$'
      OR m-ARRAY['schema_version','image_ref','language','version','platform','abi','adapter','capabilities',
                 'dependency_roots','dependencies'] <> '{}'::jsonb
      OR NOT m ?& ARRAY['schema_version','image_ref','language','version','platform','abi','adapter',
                       'capabilities','dependency_roots','dependencies']
      THEN RETURN false; END IF;
    INSERT INTO ar.runtime_revisions(workspace_id,project_id,runtime_sha256,image_ref,manifest)
    VALUES(w,p,wanted,m->>'image_ref',m) ON CONFLICT DO NOTHING;
    RETURN EXISTS (SELECT FROM ar.runtime_revisions r
                    WHERE (r.workspace_id,r.project_id,r.runtime_sha256)=(w,p,wanted) AND r.manifest=m);
END $$;

CREATE FUNCTION ar.decide_runtime_revision(w uuid,p uuid,wanted text,approve boolean)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE starter name;
BEGIN
    IF NOT pg_has_role(session_user,'ar_runtime_approver','MEMBER')
      OR w IS DISTINCT FROM ar.workspace_context() OR NOT ar.sandbox_scope_active(w,p)
      OR wanted IS NULL OR approve IS NULL THEN RETURN false; END IF;
    SELECT r.registered_by INTO starter FROM ar.runtime_revisions r
      WHERE (r.workspace_id,r.project_id,r.runtime_sha256)=(w,p,wanted) FOR UPDATE;
    IF starter IS NULL OR starter=session_user THEN RETURN false; END IF;
    IF approve THEN
        IF EXISTS (SELECT FROM ar.runtime_revocations rv
                   WHERE (rv.workspace_id,rv.project_id,rv.runtime_sha256)=(w,p,wanted)) THEN RETURN false; END IF;
        INSERT INTO ar.runtime_approvals(workspace_id,project_id,runtime_sha256)
        VALUES(w,p,wanted) ON CONFLICT DO NOTHING;
    ELSE
        IF NOT EXISTS (SELECT FROM ar.runtime_approvals a
                       WHERE (a.workspace_id,a.project_id,a.runtime_sha256)=(w,p,wanted)) THEN RETURN false; END IF;
        INSERT INTO ar.runtime_revocations(workspace_id,project_id,runtime_sha256)
        VALUES(w,p,wanted) ON CONFLICT DO NOTHING;
    END IF;
    RETURN true;
END $$;

CREATE FUNCTION ar.resolve_runtime_catalog(w uuid,p uuid,ref text)
RETURNS TABLE(runtime_sha256 text,manifest jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT r.runtime_sha256::text,r.manifest FROM ar.runtime_revisions r
    JOIN ar.runtime_approvals a USING(workspace_id,project_id,runtime_sha256)
    WHERE w=ar.workspace_context() AND ar.sandbox_scope_active(w,p)
      AND (r.workspace_id,r.project_id)=(w,p) AND (ref IS NULL OR r.image_ref=ref)
      AND NOT EXISTS (SELECT FROM ar.runtime_revocations v
                      WHERE (v.workspace_id,v.project_id,v.runtime_sha256)=(r.workspace_id,r.project_id,r.runtime_sha256))
    ORDER BY r.runtime_sha256 LIMIT 65
$$;
REVOKE ALL ON FUNCTION ar.register_runtime_revision(uuid,uuid,text,bytea),
    ar.decide_runtime_revision(uuid,uuid,text,boolean), ar.resolve_runtime_catalog(uuid,uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.register_runtime_revision(uuid,uuid,text,bytea) TO ar_control;
GRANT EXECUTE ON FUNCTION ar.decide_runtime_revision(uuid,uuid,text,boolean) TO ar_runtime_approver;
GRANT EXECUTE ON FUNCTION ar.resolve_runtime_catalog(uuid,uuid,text) TO ar_control,ar_execution,ar_evaluator,ar_research;
"""


def upgrade():
    op.execute(SQL)
    for table in ("runtime_revisions", "runtime_approvals", "runtime_revocations"):
        op.execute(f"""
            ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY runtime_catalog_owner ON ar.{table} TO CURRENT_USER
                USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
            REVOKE ALL ON ar.{table} FROM PUBLIC;
            CREATE TRIGGER immutable_runtime_revision BEFORE UPDATE OR DELETE ON ar.{table}
                FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
        """)


def downgrade():
    raise RuntimeError("Runtime catalog approval history is not discarded by downgrade.")

