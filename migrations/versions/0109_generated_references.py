"""Pin generated reference manifests to a frozen dataset and plan."""
from alembic import op

revision = "0109_generated_references"
down_revision = "0108_research_schema_usage"
branch_labels = depends_on = None

_CONTEXT = "ar.python_baseline_publication_context(uuid,uuid,uuid,text,text,bytea,bytea)"
_REUSE = "ar.reusable_python_evaluation_package(uuid,uuid,uuid,text)"
_MANUAL = "AND ((i.plan->'python_scalar_reference' IS NULL"
_SCALAR = "AND jsonb_typeof(i.plan->'python_scalar_reference')='object'))"
_CHECK = "reference_recipe:=plan_json->'python_scalar_reference';"
_MATCH = "AND i.plan->'python_scalar_reference' IS NOT DISTINCT FROM target.plan->'python_scalar_reference'"
_EDITS = (
    (_CONTEXT, _MANUAL, _MANUAL + " AND i.plan->'python_generated_reference' IS NULL"),
    (_CONTEXT, _SCALAR, """AND i.plan->'python_generated_reference' IS NULL
               AND jsonb_typeof(i.plan->'python_scalar_reference')='object')
           OR (source.id IS NULL AND i.plan->'python_reference_baseline' IS NULL
               AND i.plan->'python_scalar_reference' IS NULL
               AND jsonb_typeof(i.plan->'python_generated_reference')='object'))"""),
    (_CONTEXT, _CHECK, """
    reference_recipe:=plan_json->'python_generated_reference';
    IF reference_recipe IS NOT NULL THEN
        IF reference_recipe->>'manifest_sha256' IS DISTINCT FROM md
           OR reference_recipe->>'workspace_version_sha256' IS DISTINCT FROM m->>'version_sha256'
           OR reference_recipe->>'feature_sha256' IS DISTINCT FROM feature->>'sha256'
           OR reference_recipe->>'schema_sha256' IS DISTINCT FROM feature->>'schema_sha256'
           OR coalesce(reference_recipe->>'training_sha256','') !~ '^[0-9a-f]{64}$'
        THEN RETURN NULL; END IF;
        IF reference_recipe->>'metric' IN ('mae','rmse') THEN
            attestation:=ar.scalar_reference_attestation(
                $1,$2,(ds->>'dataset_id')::uuid,(ds->>'version_id')::uuid,ds->>'manifest_sha256');
            IF attestation IS NULL OR attestation->>'training_sha256' IS DISTINCT FROM reference_recipe->>'training_sha256'
               OR reference_recipe->>'k' IS NOT NULL
               OR ((reference_recipe->>'method'='seasonal-lag-v1'
                        AND coalesce(reference_recipe->>'period','') ~ '^[1-9][0-9]*$')
                   OR (reference_recipe->>'method'='last-training-observation-v1'
                        AND reference_recipe->>'period' IS NULL)) IS NOT TRUE
            THEN RETURN NULL; END IF;
        ELSIF reference_recipe->>'metric' IN ('recall_at_k','ndcg_at_k') THEN
            IF reference_recipe->>'method' IS DISTINCT FROM 'training-item-popularity-v1'
               OR reference_recipe->>'period' IS NOT NULL
               OR coalesce(reference_recipe->>'k','') !~ '^[1-9][0-9]*$'
            THEN RETURN NULL; END IF;
        ELSE RETURN NULL;
        END IF;
    END IF;
    """ + _CHECK),
    (_REUSE, _MATCH, _MATCH + """
              AND i.plan->'python_generated_reference' IS NOT DISTINCT FROM target.plan->'python_generated_reference'
              AND (target.plan->'python_generated_reference' IS NULL OR
                   old.draft#>>'{profile,workspace_manifest_sha256}'=target.plan#>>'{python_generated_reference,manifest_sha256}')"""),
)


def _change(reverse=False):
    for signature, before, after in (reversed(_EDITS) if reverse else _EDITS):
        if reverse:
            before, after = after, before
        op.execute(f"""
        DO $edit$
        DECLARE definition text := replace(pg_get_functiondef('{signature}'::regprocedure),chr(13),'');
                anchor text := replace($old${before}$old$,chr(13),'');
        BEGIN
            IF length(definition)-length(replace(definition,anchor,'')) <> length(anchor) THEN
                RAISE EXCEPTION 'unexpected generated reference migration predecessor';
            END IF;
            EXECUTE replace(definition,anchor,replace($new${after}$new$,chr(13),''));
        END $edit$;
        """)


def upgrade():
    op.execute("""
    CREATE FUNCTION ar.plan_development_feature_receipt(w uuid,p uuid,d uuid,v uuid,digest text)
    RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT jsonb_build_object('bucket','ar-sources',
            'key',concat('research-features/',w,'/',p,'/',d,'/',v,'/',f.feature_sha256),
            'version_id',f.object_version,'sha256',f.feature_sha256,'size_bytes',f.feature_bytes,
            'schema_sha256',f.feature_schema_sha256,'media_type',f.feature_media_type)
        FROM ar.numeric_development_features f
        JOIN ar.dataset_versions ds ON (ds.workspace_id,ds.project_id,ds.dataset_id,ds.id,ds.manifest_sha256)=
            (f.workspace_id,f.project_id,f.dataset_id,f.dataset_version_id,f.dataset_manifest_sha256)
        JOIN ar.projects pr ON (pr.workspace_id,pr.id)=(ds.workspace_id,ds.project_id)
        WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
          AND (f.workspace_id,f.project_id,f.dataset_id,f.dataset_version_id,f.dataset_manifest_sha256::text)=(w,p,d,v,digest)
          AND pr.status='active' AND ds.input_kind='numeric_development' AND ds.status='frozen'
    $$;
    REVOKE ALL ON FUNCTION ar.plan_development_feature_receipt(uuid,uuid,uuid,uuid,text) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION ar.plan_development_feature_receipt(uuid,uuid,uuid,uuid,text) TO ar_control;

    CREATE FUNCTION ar.python_generated_reference_pin(w uuid,p uuid,plan_id uuid,digest text)
    RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        SELECT i.plan->'python_generated_reference' FROM ar.research_intakes i
        JOIN ar.projects pr ON (pr.workspace_id,pr.id)=(i.workspace_id,i.project_id)
        WHERE w=ar.workspace_context() AND pr.status='active'
          AND (pg_has_role(session_user,'ar_control','MEMBER') OR pg_has_role(session_user,'ar_evaluator','MEMBER'))
          AND (i.workspace_id,i.project_id,i.id,i.plan_sha256)=(w,p,$3,digest)
          AND NOT EXISTS (SELECT FROM ar.research_intakes n
            WHERE (n.workspace_id,n.project_id,n.supersedes_plan_id)=(w,p,$3))
    $$;
    REVOKE ALL ON FUNCTION ar.python_generated_reference_pin(uuid,uuid,uuid,text) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION ar.python_generated_reference_pin(uuid,uuid,uuid,text) TO ar_control,ar_evaluator;
    """)
    _change()


def downgrade():
    op.execute("""
    DO $$ BEGIN
        IF EXISTS (SELECT FROM ar.research_intakes WHERE plan ? 'python_generated_reference') THEN
            RAISE EXCEPTION 'restore a verified backup to preserve generated comparator bindings';
        END IF;
    END $$;
    """)
    _change(reverse=True)
    op.execute("""
    DROP FUNCTION ar.python_generated_reference_pin(uuid,uuid,uuid,text);
    DROP FUNCTION ar.plan_development_feature_receipt(uuid,uuid,uuid,uuid,text);
    """)
