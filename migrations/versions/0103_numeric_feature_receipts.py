"""Retain exact immutable feature receipts for new numeric development imports."""
from alembic import op

revision = "0103_numeric_feature_receipts"
down_revision = "0102_numeric_dev_datasets"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.numeric_development_features (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            dataset_id uuid NOT NULL,
            dataset_version_id uuid NOT NULL,
            dataset_manifest_sha256 ar.sha256 NOT NULL,
            object_version text NOT NULL CHECK (length(object_version) BETWEEN 1 AND 1024
                AND lower(object_version) <> 'null' AND object_version !~ '[[:cntrl:]]'),
            feature_sha256 ar.sha256 NOT NULL,
            feature_schema_sha256 ar.sha256 NOT NULL,
            feature_bytes integer NOT NULL CHECK (feature_bytes BETWEEN 1 AND 33554432),
            feature_media_type text NOT NULL CHECK (feature_media_type IN
                ('application/json','application/x-ndjson','text/csv','text/tab-separated-values')),
            PRIMARY KEY (workspace_id, project_id, dataset_version_id),
            FOREIGN KEY (workspace_id,project_id,dataset_version_id)
                REFERENCES ar.dataset_versions (workspace_id,project_id,id)
        );
        ALTER TABLE ar.numeric_development_features ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.numeric_development_features FORCE ROW LEVEL SECURITY;
        CREATE POLICY numeric_feature_read ON ar.numeric_development_features FOR SELECT
            USING (workspace_id = ar.workspace_context());
        CREATE POLICY numeric_feature_import ON ar.numeric_development_features
            FOR INSERT TO ar_benchmark_importer WITH CHECK (
                workspace_id=ar.workspace_context()
                AND EXISTS (SELECT FROM ar.dataset_versions v
                    WHERE (v.workspace_id,v.project_id,v.dataset_id,v.id,v.manifest_sha256) =
                        (numeric_development_features.workspace_id,numeric_development_features.project_id,
                         numeric_development_features.dataset_id,numeric_development_features.dataset_version_id,
                         numeric_development_features.dataset_manifest_sha256)
                        AND v.input_kind='numeric_development' AND v.status='frozen'
                        AND v.frozen_at=transaction_timestamp())
                AND EXISTS (SELECT FROM ar.staged_assets s
                    WHERE (s.workspace_id,s.project_id,s.bucket,s.object_key,s.object_version,s.state) =
                        (numeric_development_features.workspace_id,numeric_development_features.project_id,
                         'ar-sources',concat('research-features/',numeric_development_features.workspace_id,'/',
                          numeric_development_features.project_id,'/',numeric_development_features.dataset_id,'/',
                          numeric_development_features.dataset_version_id,'/',numeric_development_features.feature_sha256),
                         numeric_development_features.object_version,'registered'))
            );
        REVOKE ALL ON TABLE ar.numeric_development_features FROM PUBLIC;
        GRANT INSERT ON TABLE ar.numeric_development_features TO ar_benchmark_importer;

        CREATE FUNCTION ar.numeric_development_feature_receipt(w uuid,p uuid,d uuid,v uuid,digest text)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT jsonb_build_object('bucket','ar-sources',
                'key',concat('research-features/',w,'/',p,'/',d,'/',v,'/',f.feature_sha256),
                'version_id',f.object_version,'sha256',f.feature_sha256,'size_bytes',f.feature_bytes,
                'schema_sha256',f.feature_schema_sha256,'media_type',f.feature_media_type)
            FROM ar.numeric_development_features f
            JOIN ar.dataset_versions ds ON (ds.workspace_id,ds.project_id,ds.dataset_id,ds.id,ds.manifest_sha256)=
                 (f.workspace_id,f.project_id,f.dataset_id,f.dataset_version_id,f.dataset_manifest_sha256)
            JOIN ar.projects project ON (project.workspace_id,project.id)=(ds.workspace_id,ds.project_id)
            WHERE w=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER')
              AND (f.workspace_id,f.project_id,f.dataset_id,f.dataset_version_id,f.dataset_manifest_sha256::text)=(w,p,d,v,digest)
              AND project.status='active' AND ds.input_kind='numeric_development' AND ds.status='frozen'
        $$;

        CREATE FUNCTION ar.has_numeric_development_feature_receipt(w uuid,p uuid,d uuid,v uuid,digest text)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
              AND EXISTS (SELECT FROM ar.numeric_development_features f
                JOIN ar.dataset_versions ds ON (ds.workspace_id,ds.project_id,ds.dataset_id,ds.id,ds.manifest_sha256)=
                    (f.workspace_id,f.project_id,f.dataset_id,f.dataset_version_id,f.dataset_manifest_sha256)
                JOIN ar.projects project ON (project.workspace_id,project.id)=(ds.workspace_id,ds.project_id)
                WHERE (f.workspace_id,f.project_id,f.dataset_id,f.dataset_version_id,f.dataset_manifest_sha256::text)=(w,p,d,v,digest)
                  AND project.status='active' AND ds.input_kind='numeric_development' AND ds.status='frozen')
        $$;
        REVOKE ALL ON FUNCTION ar.numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text),
            ar.has_numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text) TO ar_evaluator;
        GRANT EXECUTE ON FUNCTION ar.has_numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text) TO ar_control;
    """)


def downgrade():
    # Do not discard durable receipts or try to synthesize them again later.
    op.execute("""
        ALTER TABLE ar.numeric_development_features NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS(SELECT FROM ar.numeric_development_features)
            THEN RAISE EXCEPTION 'preserve registered numeric feature receipts'; END IF;
        END $$;
        DROP FUNCTION ar.numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text),
            ar.has_numeric_development_feature_receipt(uuid,uuid,uuid,uuid,text);
        DROP TABLE ar.numeric_development_features;
    """)
