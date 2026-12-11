"""Reserve and publish exact retained execution manifests with evaluator-only authority."""
from alembic import op


revision = "0096_exec_manifest_publish"
down_revision = "0095_workspace_guest_checks"
branch_labels = None
depends_on = None


_SIGNATURES = (
    "ar.retained_manifest_candidate_matches(uuid,uuid,uuid,text,text,jsonb)",
    "ar.reserve_execution_manifest_publication(uuid,uuid,uuid,text,text,bytea)",
    "ar.finish_execution_manifest_publication(uuid,uuid,uuid,text)",
    "ar.ready_execution_manifest_artifact(uuid,uuid,uuid,text,text)",
    "ar.request_execution_manifest_registration(uuid,uuid,uuid,text,integer,text)",
    "ar.next_execution_manifest_registration(uuid,uuid)",
)

_SQL = """
CREATE TABLE ar.execution_manifest_publications (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    plan_id uuid NOT NULL,
    plan_sha256 ar.sha256 NOT NULL,
    version_sha256 ar.sha256 NOT NULL,
    artifact_id uuid NOT NULL DEFAULT gen_random_uuid(),
    manifest_sha256 ar.sha256 NOT NULL,
    size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 2 AND 48000),
    manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest)='object' AND octet_length(manifest::text)<=48000),
    object_key text NOT NULL,
    object_version text CHECK (object_version IS NULL OR length(btrim(object_version)) BETWEEN 1 AND 256
                               AND object_version <> 'null'),
    reserved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    published_at timestamptz,
    baseline_profile text,
    baseline_revision integer,
    baseline_contract_sha256 ar.sha256,
    PRIMARY KEY (workspace_id,project_id,plan_id,version_sha256),
    UNIQUE (workspace_id,project_id,artifact_id),
    UNIQUE (object_key),
    FOREIGN KEY (workspace_id,project_id,plan_id) REFERENCES ar.research_runs(workspace_id,project_id,plan_id),
    CHECK (published_at IS NULL OR object_version IS NOT NULL)
);
ALTER TABLE ar.execution_manifest_publications ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.execution_manifest_publications FORCE ROW LEVEL SECURITY;
CREATE POLICY scoped_execution_manifest_publisher ON ar.execution_manifest_publications TO CURRENT_USER
    USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
REVOKE ALL ON ar.execution_manifest_publications FROM PUBLIC;

CREATE FUNCTION ar.retained_manifest_candidate_matches(w uuid,p uuid,plan uuid,plan_digest text,
    version_digest text,body jsonb)
RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
   SELECT $1=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER') AND
     (SELECT count(*)=1 AND bool_and(retained.item=$6)
      FROM ar.pending_python_evaluation_intents($1,$2,8) pending
      CROSS JOIN LATERAL jsonb_array_elements(pending.manifests) retained(item)
      WHERE pending.plan_id=$3 AND pending.plan_sha256=$4
        AND retained.item->>'version_sha256'=$5)
$$;

CREATE FUNCTION ar.reserve_execution_manifest_publication(w uuid,p uuid,plan uuid,plan_digest text,
    version_digest text,body bytea)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE proposal jsonb; digest text; pub ar.execution_manifest_publications;
BEGIN
    IF $1 IS NULL OR $2 IS NULL OR $3 IS NULL OR $1 IS DISTINCT FROM ar.workspace_context()
       OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER') OR NOT ar.sandbox_scope_active($1,$2)
       OR coalesce($4,'') !~ '^[a-f0-9]{64}$' OR coalesce($5,'') !~ '^[a-f0-9]{64}$'
       OR coalesce(octet_length($6),0) NOT BETWEEN 2 AND 48000 THEN RETURN NULL; END IF;
    proposal:=convert_from($6,'UTF8')::jsonb;
    digest:=encode(sha256($6),'hex');
    IF jsonb_typeof(proposal) IS DISTINCT FROM 'object' OR proposal->>'version_sha256' IS DISTINCT FROM $5
       OR octet_length(proposal::text)>48000
       OR NOT coalesce(ar.retained_manifest_candidate_matches($1,$2,$3,$4,$5,proposal),false)
       THEN RETURN NULL; END IF;
    PERFORM 1 FROM ar.research_runs r WHERE (r.workspace_id,r.project_id,r.plan_id)=($1,$2,$3)
       FOR SHARE;
    IF NOT FOUND OR NOT coalesce(ar.retained_manifest_candidate_matches($1,$2,$3,$4,$5,proposal),false)
       THEN RETURN NULL; END IF;
    INSERT INTO ar.execution_manifest_publications(workspace_id,project_id,plan_id,plan_sha256,version_sha256,
          manifest_sha256,size_bytes,manifest,object_key)
    VALUES($1,$2,$3,$4,$5,digest,octet_length($6),proposal,
           $1::text||'/'||$2::text||'/execution-manifests/'||$3::text||'/'||$5||'/'||digest||'.json')
    ON CONFLICT(workspace_id,project_id,plan_id,version_sha256) DO NOTHING;
    SELECT * INTO pub FROM ar.execution_manifest_publications x
      WHERE (x.workspace_id,x.project_id,x.plan_id,x.version_sha256)=($1,$2,$3,$5);
    IF NOT FOUND OR (pub.plan_sha256,pub.manifest_sha256,pub.size_bytes,pub.manifest)
        IS DISTINCT FROM ($4,digest,octet_length($6),proposal) THEN RETURN NULL; END IF;
    RETURN jsonb_build_object('artifact_id',pub.artifact_id,'key',pub.object_key,
         'sha256',pub.manifest_sha256,'size_bytes',pub.size_bytes,'object_version',pub.object_version,
         'ready',pub.published_at IS NOT NULL);
END $$;

CREATE FUNCTION ar.finish_execution_manifest_publication(w uuid,p uuid,artifact uuid,verified_version text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE pub ar.execution_manifest_publications;
BEGIN
    IF $1 IS NULL OR $2 IS NULL OR $3 IS NULL OR $1 IS DISTINCT FROM ar.workspace_context()
       OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
       OR coalesce(length(btrim($4)),0) NOT BETWEEN 1 AND 256 OR $4='null'
       THEN RETURN false; END IF;
    SELECT * INTO pub FROM ar.execution_manifest_publications x
        WHERE (x.workspace_id,x.project_id,x.artifact_id)=($1,$2,$3) FOR UPDATE;
    IF NOT FOUND OR (pub.object_version IS NOT NULL AND pub.object_version IS DISTINCT FROM $4)
       THEN RETURN false; END IF;
    IF pub.object_version IS NULL THEN
        -- Retain the exact version for reconciliation even if authorization changed
        -- during upload. It is not an artifact or profile until checks below pass.
        UPDATE ar.execution_manifest_publications x SET object_version=$4
            WHERE (x.workspace_id,x.project_id,x.artifact_id)=($1,$2,$3);
    END IF;
    PERFORM 1 FROM ar.research_runs r
      WHERE (r.workspace_id,r.project_id,r.plan_id)=($1,$2,pub.plan_id) FOR SHARE;
    IF NOT FOUND OR NOT coalesce(ar.retained_manifest_candidate_matches($1,$2,pub.plan_id,
           pub.plan_sha256,pub.version_sha256,pub.manifest),false) THEN RETURN false; END IF;
    IF pub.published_at IS NOT NULL THEN
       RETURN EXISTS (SELECT FROM ar.artifacts a WHERE (a.workspace_id,a.project_id,a.id)=($1,$2,$3)
          AND (a.bucket,a.object_key,a.object_version,a.sha256,a.size_bytes,a.kind,a.status,a.media_type)
            =('ar-artifacts',pub.object_key,$4,pub.manifest_sha256,pub.size_bytes::bigint,
               'execution_manifest','ready','application/json'));
    END IF;
    INSERT INTO ar.artifacts(workspace_id,project_id,id,kind,bucket,object_key,object_version,
        sha256,size_bytes,media_type,status,metadata)
    VALUES($1,$2,$3,'execution_manifest','ar-artifacts',pub.object_key,$4,pub.manifest_sha256,pub.size_bytes,
           'application/json','ready',jsonb_build_object('source','retained-reviewed-candidate',
           'plan_id',pub.plan_id,'plan_sha256',pub.plan_sha256,'version_sha256',pub.version_sha256));
    UPDATE ar.execution_manifest_publications x SET published_at=clock_timestamp()
        WHERE (x.workspace_id,x.project_id,x.artifact_id)=($1,$2,$3);
    RETURN true;
END $$;

CREATE FUNCTION ar.ready_execution_manifest_artifact(w uuid,p uuid,plan uuid,plan_digest text,version_digest text)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT x.artifact_id FROM ar.execution_manifest_publications x
    JOIN ar.artifacts a ON (a.workspace_id,a.project_id,a.id)=(x.workspace_id,x.project_id,x.artifact_id)
    JOIN ar.research_runs r ON (r.workspace_id,r.project_id,r.plan_id)=(x.workspace_id,x.project_id,x.plan_id)
    WHERE $1=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
      AND ar.sandbox_scope_active($1,$2) AND (x.workspace_id,x.project_id,x.plan_id)=($1,$2,$3)
      AND x.plan_sha256=$4 AND r.plan_sha256=x.plan_sha256 AND x.version_sha256=$5
      AND r.control_state='running' AND r.work_deadline>clock_timestamp()+interval '10 seconds'
      AND x.published_at IS NOT NULL AND a.kind='execution_manifest' AND a.status='ready'
      AND (a.bucket,a.object_key,a.object_version,a.sha256,a.size_bytes,a.media_type)
        =('ar-artifacts',x.object_key,x.object_version,x.manifest_sha256,x.size_bytes::bigint,'application/json')
$$;

CREATE FUNCTION ar.request_execution_manifest_registration(w uuid,p uuid,artifact uuid,slug text,rev integer,digest text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE base jsonb; applied integer;
BEGIN
    IF $1 IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
       OR NOT ar.sandbox_scope_active($1,$2) THEN RETURN false; END IF;
    base:=ar.approved_execution_profile($1,$2,$4,$5);
    IF base IS NULL OR base->>'contract_sha256' IS DISTINCT FROM $6 OR
       base->>'evaluator_adapter' IS DISTINCT FROM 'numeric-metrics' OR
       base->>'execution_adapter' IS DISTINCT FROM 'research-python-v2' THEN RETURN false; END IF;
    UPDATE ar.execution_manifest_publications AS x
       SET baseline_profile=$4,baseline_revision=$5,baseline_contract_sha256=$6
       WHERE (x.workspace_id,x.project_id,x.artifact_id)=($1,$2,$3) AND x.published_at IS NOT NULL
         AND (x.baseline_profile IS NULL OR
              (x.baseline_profile,x.baseline_revision,x.baseline_contract_sha256)=($4,$5,$6))
         AND ar.retained_manifest_candidate_matches($1,$2,x.plan_id,x.plan_sha256,x.version_sha256,x.manifest);
    GET DIAGNOSTICS applied = ROW_COUNT;
    RETURN applied=1;
END $$;

CREATE FUNCTION ar.next_execution_manifest_registration(w uuid,p uuid)
RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT jsonb_build_object('plan_id',x.plan_id,'plan_sha256',x.plan_sha256,
           'version_sha256',x.version_sha256,'baseline',jsonb_build_array(
               x.baseline_profile,x.baseline_revision,x.baseline_contract_sha256))
    FROM ar.execution_manifest_publications x
    WHERE $1=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
      AND (x.workspace_id,x.project_id)=($1,$2) AND x.baseline_profile IS NOT NULL
      AND ar.ready_execution_manifest_artifact($1,$2,x.plan_id,x.plan_sha256,x.version_sha256)=x.artifact_id
      AND ar.approved_execution_profile($1,$2,x.baseline_profile,x.baseline_revision)->>'contract_sha256'
            = x.baseline_contract_sha256
      AND NOT EXISTS (SELECT FROM ar.execution_profiles p
          WHERE (p.workspace_id,p.project_id,p.workspace_manifest_id)=($1,$2,x.artifact_id))
    ORDER BY x.published_at,x.artifact_id LIMIT 1
$$;

"""


def upgrade():
    op.execute(_SQL)
    op.execute("REVOKE ALL ON FUNCTION " + ", ".join(_SIGNATURES) + " FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION " + ", ".join(_SIGNATURES[1:3]) + " TO ar_evaluator")
    op.execute("GRANT EXECUTE ON FUNCTION " + _SIGNATURES[4] + " TO ar_evaluator")
    op.execute("GRANT EXECUTE ON FUNCTION " + ", ".join((_SIGNATURES[3], _SIGNATURES[5])) + " TO ar_control")


def downgrade():
    op.execute("LOCK TABLE ar.execution_manifest_publications IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE ar.execution_manifest_publications DISABLE ROW LEVEL SECURITY")
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM ar.execution_manifest_publications) THEN
               RAISE EXCEPTION 'retain execution manifest publication evidence before downgrading';
               END IF; END $$""")
    op.execute("DROP FUNCTION " + ", ".join(reversed(_SIGNATURES)))
    op.execute("DROP TABLE ar.execution_manifest_publications")
