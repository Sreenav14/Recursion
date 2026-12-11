"""Fence first-baseline artifact publication to the exact reviewed plan and bytes."""
from alembic import op

revision = "0105_python_baseline_handoff"
down_revision = "0104_local_runtime_review"
branch_labels = None
depends_on = None

SQL = r"""
DO $$ BEGIN
    IF NOT has_function_privilege(current_user,'ar.resolve_runtime_catalog(uuid,uuid,text)','EXECUTE')
    THEN RAISE EXCEPTION 'baseline handoff owner needs the existing scoped runtime catalog EXECUTE privilege';
    END IF;
END $$;


ALTER TABLE ar.numeric_development_features ADD COLUMN reference_attestation jsonb
    CHECK (reference_attestation IS NULL OR
           (jsonb_typeof(reference_attestation)='object' AND octet_length(reference_attestation::text)<=3500));
CREATE FUNCTION ar.scalar_reference_attestation(w uuid,p uuid,d uuid,v uuid,digest text)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT f.reference_attestation
    FROM ar.numeric_development_features f
    JOIN ar.dataset_versions ds ON (ds.workspace_id,ds.project_id,ds.dataset_id,ds.id,ds.manifest_sha256)=
        (f.workspace_id,f.project_id,f.dataset_id,f.dataset_version_id,f.dataset_manifest_sha256)
    JOIN ar.projects pr ON (pr.workspace_id,pr.id)=(ds.workspace_id,ds.project_id)
    WHERE w=ar.workspace_context()
      AND (pg_has_role(session_user,'ar_control','MEMBER') OR pg_has_role(session_user,'ar_evaluator','MEMBER'))
      AND (f.workspace_id,f.project_id,f.dataset_id,f.dataset_version_id,f.dataset_manifest_sha256::text)=(w,p,d,v,digest)
      AND pr.status='active' AND ds.input_kind='numeric_development' AND ds.status='frozen'
      AND f.reference_attestation->>'format'='supervised-scalar-development-v1'
      AND f.reference_attestation->>'feature_sha256'=f.feature_sha256
      AND f.feature_media_type='application/json'
$$;
REVOKE ALL ON FUNCTION ar.scalar_reference_attestation(uuid,uuid,uuid,uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.scalar_reference_attestation(uuid,uuid,uuid,uuid,text) TO ar_control,ar_evaluator;

CREATE FUNCTION ar.python_baseline_stage_key(w uuid,p uuid,plan uuid,handoff text,kind text,digest text)
RETURNS text LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog,pg_temp AS $$
    SELECT concat(w,'/',p,'/execution-manifests/',plan,'/baseline-v1/',handoff,'/',kind,'/',digest,'.json')
$$;

-- Legacy control cleanup stays possible once a stage expires, but control
-- cannot create, rearm or mark a baseline object as independently verified.
CREATE POLICY python_baseline_stage_definer ON ar.staged_assets TO CURRENT_USER
    USING (workspace_id=ar.workspace_context() AND bucket='ar-artifacts'
           AND object_key LIKE workspace_id::text||'/'||project_id::text||'/execution-manifests/%/baseline-v1/%')
    WITH CHECK (workspace_id=ar.workspace_context() AND bucket='ar-artifacts'
           AND object_key LIKE workspace_id::text||'/'||project_id::text||'/execution-manifests/%/baseline-v1/%');
CREATE POLICY python_baseline_control_insert ON ar.staged_assets AS RESTRICTIVE FOR INSERT TO ar_control
    WITH CHECK (bucket<>'ar-artifacts'
           OR object_key NOT LIKE workspace_id::text||'/'||project_id::text||'/execution-manifests/%/baseline-v1/%');
CREATE POLICY python_baseline_control_update ON ar.staged_assets AS RESTRICTIVE FOR UPDATE TO ar_control
    USING (bucket<>'ar-artifacts'
           OR object_key NOT LIKE workspace_id::text||'/'||project_id::text||'/execution-manifests/%/baseline-v1/%'
           OR (state IN ('staging','deleting') AND expires_at<=clock_timestamp()))
    WITH CHECK (bucket<>'ar-artifacts'
           OR object_key NOT LIKE workspace_id::text||'/'||project_id::text||'/execution-manifests/%/baseline-v1/%'
           OR state IN ('deleting','removed'));

CREATE FUNCTION ar.python_baseline_publication_context(
    w uuid,p uuid,plan_id uuid,plan_digest text,handoff text,mbody bytea,ebody bytea
) RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE plan_json jsonb; e jsonb; m jsonb; feature jsonb; ds jsonb; rt jsonb;
    reference_recipe jsonb; attestation jsonb;
    md text; ed text; runtimes integer := 0;
BEGIN
    IF $1 IS DISTINCT FROM ar.workspace_context() OR $2 IS NULL OR $3 IS NULL
       OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
       OR NOT ar.sandbox_scope_active($1,$2)
       OR coalesce($4,'') !~ '^[0-9a-f]{64}$' OR coalesce($5,'') !~ '^[0-9a-f]{64}$'
       OR coalesce(octet_length($6),0) NOT BETWEEN 2 AND 48000
       OR coalesce(octet_length($7),0) NOT BETWEEN 2 AND 48000
    THEN RETURN NULL; END IF;
    md:=encode(sha256($6),'hex'); ed:=encode(sha256($7),'hex');
    IF handoff IS DISTINCT FROM encode(sha256(convert_to(concat(plan_digest,':',md,':',ed),'UTF8')),'hex')
    THEN RETURN NULL; END IF;

    -- Serialize with control's project lock on scope changes or plan revision.
    PERFORM 1 FROM ar.projects pr
        WHERE (pr.workspace_id,pr.id,pr.status)=($1,$2,'active') FOR UPDATE;
    IF NOT FOUND THEN RETURN NULL; END IF;
    SELECT i.plan INTO plan_json
    FROM ar.research_intakes i
    JOIN ar.python_plan_review_requests q
         ON (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=(i.workspace_id,i.project_id,i.id,i.plan_sha256)
    JOIN ar.memberships owner ON (owner.workspace_id,owner.user_id)=(q.workspace_id,q.requested_by)
         AND owner.role='owner'
    LEFT JOIN ar.artifacts source ON (source.workspace_id,source.project_id)=(i.workspace_id,i.project_id)
         AND source.id::text=i.plan#>>'{python_reference_baseline,artifact_id}'
    WHERE (i.workspace_id,i.project_id,i.id,i.plan_sha256)=($1,$2,$3,$4)
      AND i.plan->'python_evaluation_draft'='true'::jsonb
      AND ((i.plan->'python_scalar_reference' IS NULL
            AND source.bucket='ar-artifacts' AND source.kind='manual_evidence'
            AND source.status='ready' AND source.media_type='application/json'
            AND (source.retention_until IS NULL OR source.retention_until>clock_timestamp())
            AND source.object_version=i.plan#>>'{python_reference_baseline,object_version}'
            AND source.media_type=i.plan#>>'{python_reference_baseline,media_type}'
            AND to_jsonb(source.size_bytes)=i.plan#>'{python_reference_baseline,size_bytes}'
            AND source.sha256=i.plan#>>'{python_reference_baseline,artifact_sha256}'
            AND (source.sha256,source.size_bytes)=(md,octet_length($6)))
           OR (source.id IS NULL AND i.plan->'python_reference_baseline' IS NULL
               AND jsonb_typeof(i.plan->'python_scalar_reference')='object'))
      AND NOT EXISTS (SELECT FROM ar.research_intakes newer
          WHERE (newer.workspace_id,newer.project_id,newer.supersedes_plan_id)=($1,$2,$3))
      AND NOT EXISTS (SELECT FROM ar.python_plan_review_decisions d
          WHERE (d.workspace_id,d.project_id,d.plan_id)=($1,$2,$3))
      AND NOT EXISTS (SELECT FROM ar.research_runs r
          WHERE (r.workspace_id,r.project_id,r.plan_id)=($1,$2,$3))
    ; -- project row above already serializes the control plan revision path
    IF NOT FOUND THEN RETURN NULL; END IF;

    m:=convert_from($6,'UTF8')::jsonb; e:=convert_from($7,'UTF8')::jsonb;
    ds:=plan_json->'development_dataset';
    IF jsonb_typeof(m) IS DISTINCT FROM 'object'
       OR m->'format_version' IS DISTINCT FROM '1'::jsonb
       OR m->>'execution_status' IS DISTINCT FROM 'awaiting_isolated_runner'
       OR coalesce(m->>'version_sha256','') !~ '^[0-9a-f]{64}$'
       OR jsonb_typeof(e) IS DISTINCT FROM 'object'
       OR e-ARRAY['profile','workspace_id','project_id','image_ref','image_digest','network','platform',
           'resources','wheel_roots','wheels','datasets','resource_policy'] <> '{}'::jsonb
       OR e->>'workspace_id' IS DISTINCT FROM $1::text OR e->>'project_id' IS DISTINCT FROM $2::text
       OR e->>'profile' IS DISTINCT FROM 'research-environment-v2'
       OR e->>'resource_policy' IS DISTINCT FROM 'microsandbox-local-capacity-v1'
       OR e->>'platform' IS DISTINCT FROM 'linux/amd64' OR e->>'network' IS DISTINCT FROM 'none'
       OR coalesce(e->>'image_ref','') !~ '^[a-z0-9][a-z0-9._:/-]+@sha256:[a-f0-9]{64}$'
       OR e->>'image_digest' IS DISTINCT FROM split_part(e->>'image_ref','@',2)
       OR jsonb_typeof(e->'resources') IS DISTINCT FROM 'object'
       OR e->'resources' IS DISTINCT FROM plan_json->'python_execution_resources'
       OR coalesce(e#>>'{resources,max_artifacts}','') !~ '^[01]$'
       OR jsonb_typeof(e->'wheels') IS DISTINCT FROM 'array'
       OR jsonb_typeof(e->'wheel_roots') IS DISTINCT FROM 'array'
       OR jsonb_typeof(e->'datasets') IS DISTINCT FROM 'array'
       OR jsonb_typeof(ds) IS DISTINCT FROM 'object'
       OR coalesce(ds->>'dataset_id','') !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       OR coalesce(ds->>'version_id','') !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       OR coalesce(ds->>'manifest_sha256','') !~ '^[0-9a-f]{64}$'
    THEN RETURN NULL; END IF;
    IF NOT EXISTS (
        SELECT FROM ar.benchmark_splits s
        WHERE (s.workspace_id,s.project_id,s.dataset_version_id,s.split)
            =($1,$2,(ds->>'version_id')::uuid,'development')
          AND s.query_count>0
    ) THEN RETURN NULL; END IF;
    feature:=ar.numeric_development_feature_receipt(
        $1,$2,(ds->>'dataset_id')::uuid,(ds->>'version_id')::uuid,ds->>'manifest_sha256'
    );
    reference_recipe:=plan_json->'python_scalar_reference';
    IF reference_recipe IS NOT NULL THEN
        IF coalesce(reference_recipe->>'metric','') NOT IN ('mae','rmse') THEN RETURN NULL; END IF;
        attestation:=ar.scalar_reference_attestation(
          $1,$2,(ds->>'dataset_id')::uuid,(ds->>'version_id')::uuid,ds->>'manifest_sha256');
        IF attestation IS NULL OR reference_recipe IS DISTINCT FROM
            ((attestation-'mae'-'rmse') || (attestation->(reference_recipe->>'metric')) ||
             jsonb_build_object('metric',reference_recipe->>'metric'))
          OR reference_recipe->>'manifest_sha256' IS DISTINCT FROM md
          OR reference_recipe->>'workspace_version_sha256' IS DISTINCT FROM m->>'version_sha256'
          OR reference_recipe->>'feature_sha256' IS DISTINCT FROM feature->>'sha256'
        THEN RETURN NULL; END IF;
    END IF;
    IF feature IS NULL OR e->'datasets' IS DISTINCT FROM jsonb_build_array(jsonb_build_object(
        'workspace_id',$1::text,'project_id',$2::text,'dataset_id',ds->'dataset_id','version_id',ds->'version_id',
        'content_sha256',feature->'sha256','schema_sha256',feature->'schema_sha256',
        'byte_count',feature->'size_bytes','media_type',feature->'media_type','purpose','development_features'
    )) THEN RETURN NULL; END IF;

    -- Use the scoped existing catalog so this handoff is not limited to local
    -- image commissioning policies. This is preparation, not an execution
    -- grant; package approval and the runner independently recheck revocation.
    FOR rt IN
        SELECT r.manifest FROM ar.resolve_runtime_catalog($1,$2,e->>'image_ref') r
        WHERE r.manifest->>'language'='python' AND r.manifest->>'adapter'='research-python-v2'
          AND r.manifest->>'platform'='linux/amd64' AND (r.manifest->'capabilities') ? 'run'
        LIMIT 2
    LOOP
        runtimes:=runtimes+1;
        IF rt->'dependencies' IS DISTINCT FROM e->'wheels'
           OR rt->'dependency_roots' IS DISTINCT FROM e->'wheel_roots'
        THEN RETURN NULL; END IF;
    END LOOP;
    IF runtimes<>1 THEN RETURN NULL; END IF;
    RETURN jsonb_build_object('execution_manifest',md,'execution_environment',ed,
        'workspace_version_sha256',m->>'version_sha256');
EXCEPTION WHEN invalid_text_representation OR character_not_in_repertoire OR untranslatable_character THEN
    RETURN NULL;
END $$;

CREATE FUNCTION ar.reserve_python_baseline(
    w uuid,p uuid,plan uuid,plan_digest text,handoff text,mbody bytea,ebody bytea
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ctx jsonb; s ar.staged_assets; key text; kind text; digest text; n int; result jsonb:='[]'::jsonb;
BEGIN
    ctx:=ar.python_baseline_publication_context($1,$2,$3,$4,$5,$6,$7);
    IF ctx IS NULL THEN RETURN NULL; END IF;
    FOREACH kind IN ARRAY ARRAY['execution_manifest','execution_environment'] LOOP
        digest:=ctx->>kind; n:=octet_length(CASE WHEN kind='execution_manifest' THEN $6 ELSE $7 END);
        key:=ar.python_baseline_stage_key($1,$2,$3,$5,kind,digest);
        INSERT INTO ar.staged_assets AS a(workspace_id,project_id,bucket,object_key,expires_at,state)
        VALUES($1,$2,'ar-artifacts',key,clock_timestamp()+interval '2 hours','staging')
        ON CONFLICT(workspace_id,project_id,bucket,object_key) DO UPDATE
        SET expires_at=excluded.expires_at,state='staging',object_version=CASE
            WHEN a.state='removed' THEN NULL ELSE a.object_version END
        WHERE a.state IN ('staging','removed');
        SELECT * INTO s FROM ar.staged_assets a
        WHERE (a.workspace_id,a.project_id,a.bucket,a.object_key)=($1,$2,'ar-artifacts',key) FOR UPDATE;
        IF NOT FOUND OR s.state NOT IN ('staging','registered') THEN RETURN NULL; END IF;
        result:=result||jsonb_build_array(jsonb_build_object('kind',kind,'key',key,'sha256',digest,
            'size_bytes',n,'object_version',s.object_version,'state',s.state));
    END LOOP;
    RETURN result;
END $$;

CREATE FUNCTION ar.record_python_baseline_version(
    w uuid,p uuid,plan uuid,plan_digest text,handoff text,kind text,digest text,verified_version text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s ar.staged_assets; key text;
BEGIN
    IF $1 IS DISTINCT FROM ar.workspace_context() OR $2 IS NULL OR $3 IS NULL
       OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
       OR coalesce($4,'') !~ '^[0-9a-f]{64}$' OR coalesce($5,'') !~ '^[0-9a-f]{64}$'
       OR coalesce($6,'') NOT IN ('execution_manifest','execution_environment')
       OR coalesce($7,'') !~ '^[0-9a-f]{64}$'
       OR coalesce(length($8),0) NOT BETWEEN 1 AND 256 OR $8<>btrim($8)
       OR lower($8)='null' OR $8 ~ '[[:cntrl:]]'
       OR NOT EXISTS (SELECT FROM ar.python_plan_review_requests q
           WHERE (q.workspace_id,q.project_id,q.plan_id,q.plan_sha256)=($1,$2,$3,$4))
    THEN RETURN false; END IF;
    key:=ar.python_baseline_stage_key($1,$2,$3,$5,$6,$7);
    SELECT * INTO s FROM ar.staged_assets a
       WHERE (a.workspace_id,a.project_id,a.bucket,a.object_key)=($1,$2,'ar-artifacts',key) FOR UPDATE;
    IF NOT FOUND OR s.state NOT IN ('staging','registered') THEN RETURN false; END IF;
    IF s.object_version IS NOT NULL THEN RETURN s.object_version=$8; END IF;
    IF s.state<>'staging' OR s.expires_at<=clock_timestamp() THEN RETURN false; END IF;
    UPDATE ar.staged_assets a SET object_version=$8
       WHERE (a.workspace_id,a.project_id,a.bucket,a.object_key)=($1,$2,'ar-artifacts',key);
    RETURN FOUND;
END $$;

CREATE FUNCTION ar.finish_python_baseline(
    w uuid,p uuid,plan uuid,plan_digest text,handoff text,mbody bytea,ebody bytea
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ctx jsonb; stages ar.staged_assets[]:='{}'; s ar.staged_assets; registered_artifact ar.artifacts;
    ids jsonb:='{}'; key text; kind text; digest text; n bigint; i integer:=0;
    kinds text[]:=ARRAY['execution_manifest','execution_environment'];
BEGIN
    ctx:=ar.python_baseline_publication_context($1,$2,$3,$4,$5,$6,$7);
    IF ctx IS NULL THEN RETURN NULL; END IF;
    -- Confirm both stage receipts before creating either ready artifact.
    FOREACH kind IN ARRAY kinds LOOP
        key:=ar.python_baseline_stage_key($1,$2,$3,$5,kind,ctx->>kind);
        SELECT * INTO s FROM ar.staged_assets a
            WHERE (a.workspace_id,a.project_id,a.bucket,a.object_key)=($1,$2,'ar-artifacts',key) FOR UPDATE;
        IF NOT FOUND OR s.state NOT IN ('staging','registered') OR s.object_version IS NULL
           OR (s.state='staging' AND s.expires_at<=clock_timestamp())
        THEN RETURN NULL; END IF;
        stages:=array_append(stages,s);
    END LOOP;
    FOREACH kind IN ARRAY kinds LOOP
        i:=i+1; s:=stages[i]; digest:=ctx->>kind;
        n:=octet_length(CASE WHEN kind='execution_manifest' THEN $6 ELSE $7 END);
        INSERT INTO ar.artifacts(workspace_id,project_id,kind,bucket,object_key,object_version,
                                 sha256,size_bytes,media_type,status,metadata)
        VALUES ($1,$2,kind,'ar-artifacts',s.object_key,s.object_version,digest,n,'application/json','ready',
            jsonb_build_object('source','owner-reviewed-python-baseline','plan_id',$3,'plan_sha256',$4,
                               'handoff_sha256',$5,'workspace_version_sha256',ctx->>'workspace_version_sha256'))
        ON CONFLICT(bucket,object_key,object_version) DO NOTHING;
        SELECT * INTO registered_artifact FROM ar.artifacts item
            WHERE (item.workspace_id,item.project_id,item.bucket,item.object_key,item.object_version)=
                  ($1,$2,'ar-artifacts',s.object_key,s.object_version);
        IF NOT FOUND OR (registered_artifact.kind,registered_artifact.sha256,registered_artifact.size_bytes,registered_artifact.media_type,registered_artifact.status)
                     IS DISTINCT FROM (kind,digest,n,'application/json'::text,'ready'::text)
           OR registered_artifact.metadata->>'source' IS DISTINCT FROM 'owner-reviewed-python-baseline'
           OR registered_artifact.metadata->>'handoff_sha256' IS DISTINCT FROM $5
           OR (registered_artifact.retention_until IS NOT NULL AND registered_artifact.retention_until<=clock_timestamp())
        THEN RAISE EXCEPTION 'baseline publication pin conflict' USING ERRCODE='23514'; END IF;
        UPDATE ar.staged_assets stage SET state='registered'
            WHERE (stage.workspace_id,stage.project_id,stage.bucket,stage.object_key)=
                  ($1,$2,'ar-artifacts',s.object_key);
        ids:=ids||jsonb_build_object(kind,registered_artifact.id);
    END LOOP;
    RETURN ids;
END $$;

REVOKE ALL ON FUNCTION ar.python_baseline_stage_key(uuid,uuid,uuid,text,text,text),
    ar.python_baseline_publication_context(uuid,uuid,uuid,text,text,bytea,bytea),
    ar.reserve_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea),
    ar.record_python_baseline_version(uuid,uuid,uuid,text,text,text,text,text),
    ar.finish_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ar.reserve_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea),
    ar.record_python_baseline_version(uuid,uuid,uuid,text,text,text,text,text),
    ar.finish_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea) TO ar_evaluator;
"""


_REUSE_SIGNATURE = "ar.reusable_python_evaluation_package(uuid,uuid,uuid,text)"
_REUSE_ANCHOR = "AND i.plan->>'objective'=target.plan->>'objective'"
_REUSE_PINS = """
              AND i.plan->'development_dataset' IS NOT DISTINCT FROM target.plan->'development_dataset'
              AND i.plan->'python_reference_baseline' IS NOT DISTINCT FROM target.plan->'python_reference_baseline'
              AND i.plan->'python_scalar_reference' IS NOT DISTINCT FROM target.plan->'python_scalar_reference'
              AND (target.plan->'python_scalar_reference' IS NULL OR
                   old.draft#>>'{profile,workspace_manifest_sha256}'=target.plan#>>'{python_scalar_reference,manifest_sha256}')
              AND i.plan->'python_execution_resources' IS NOT DISTINCT FROM target.plan->'python_execution_resources'
              AND (target.plan->'python_execution_resources' IS NULL OR
                   old.draft#>'{environment,resources}'=target.plan->'python_execution_resources')
              AND (target.plan->'python_reference_baseline' IS NULL OR (
                   old.draft#>>'{profile,workspace_manifest_sha256}'=target.plan#>>'{python_reference_baseline,artifact_sha256}'
                   AND EXISTS (SELECT FROM ar.artifacts ref
                       WHERE (ref.workspace_id,ref.project_id)=(w,p) AND ref.kind='manual_evidence'
                         AND ref.bucket='ar-artifacts' AND ref.media_type='application/json' AND ref.status='ready'
                         AND (ref.retention_until IS NULL OR ref.retention_until>clock_timestamp())
                         AND ref.id::text=target.plan#>>'{python_reference_baseline,artifact_id}'
                         AND ref.object_version=target.plan#>>'{python_reference_baseline,object_version}'
                         AND ref.sha256=target.plan#>>'{python_reference_baseline,artifact_sha256}'
                         AND to_jsonb(ref.size_bytes)=target.plan#>'{python_reference_baseline,size_bytes}')))"""


def _set_reuse_pins(*, enabled):
    # Retain the existing function owner/grants; restore its exact predecessor on downgrade.
    expanded = _REUSE_ANCHOR + _REUSE_PINS
    before, after = (_REUSE_ANCHOR, expanded) if enabled else (expanded, _REUSE_ANCHOR)
    before, after = "$old$" + before + "$old$", "$new$" + after + "$new$"
    op.execute(f"""
    DO $bound_reuse$
    DECLARE definition text := replace(pg_get_functiondef('{_REUSE_SIGNATURE}'::regprocedure),chr(13)||chr(10),chr(10));
            anchor text := replace({before},chr(13)||chr(10),chr(10));
    BEGIN
        IF length(definition)-length(replace(definition,anchor,'')) <> length(anchor) THEN
            RAISE EXCEPTION 'unexpected evaluation package reuse predecessor';
        END IF;
        EXECUTE replace(definition,anchor,replace({after},chr(13)||chr(10),chr(10)));
    END $bound_reuse$;
    """)


def upgrade():
    op.execute(SQL)
    _set_reuse_pins(enabled=True)


def downgrade():
    _set_reuse_pins(enabled=False)
    # Published artifacts already belong to immutable research provenance.
    op.execute("""
        DROP FUNCTION ar.finish_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea),
            ar.record_python_baseline_version(uuid,uuid,uuid,text,text,text,text,text),
            ar.reserve_python_baseline(uuid,uuid,uuid,text,text,bytea,bytea),
            ar.python_baseline_publication_context(uuid,uuid,uuid,text,text,bytea,bytea),
            ar.python_baseline_stage_key(uuid,uuid,uuid,text,text,text);
        -- Do not silently discard an existing supervised training attestation.
        ALTER TABLE ar.numeric_development_features NO FORCE ROW LEVEL SECURITY;
        DO $preserve$ BEGIN
          IF EXISTS (SELECT FROM ar.numeric_development_features WHERE reference_attestation IS NOT NULL) THEN
            RAISE EXCEPTION 'restore the verified backup to preserve scalar training attestations';
          END IF;
        END $preserve$;
        DROP FUNCTION ar.scalar_reference_attestation(uuid,uuid,uuid,uuid,text);
        ALTER TABLE ar.numeric_development_features DROP COLUMN reference_attestation;
        ALTER TABLE ar.numeric_development_features FORCE ROW LEVEL SECURITY;
        DROP POLICY python_baseline_control_update ON ar.staged_assets;
        DROP POLICY python_baseline_control_insert ON ar.staged_assets;
        DROP POLICY python_baseline_stage_definer ON ar.staged_assets;
    """)
