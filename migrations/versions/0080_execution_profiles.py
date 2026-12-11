"""Add append-only, independently approved research execution profile metadata."""

from alembic import op

revision = "0080_execution_profiles"
down_revision = "0079_restricted_cleanup"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.execution_profiles (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            profile text NOT NULL CHECK (profile ~ '^[a-z][a-z0-9-]{0,62}$'),
            revision integer NOT NULL CHECK (revision BETWEEN 1 AND 1000000),
            contract_sha256 ar.sha256 NOT NULL,
            workspace_manifest_id uuid NOT NULL,
            workspace_manifest_sha256 ar.sha256 NOT NULL,
            environment_id uuid NOT NULL,
            environment_sha256 ar.sha256 NOT NULL,
            dataset_id uuid NOT NULL,
            dataset_version_id uuid NOT NULL,
            dataset_manifest_sha256 ar.sha256 NOT NULL,
            development_split_id uuid NOT NULL,
            development_split_sha256 ar.sha256 NOT NULL,
            execution_adapter text NOT NULL CHECK (execution_adapter ~ '^[a-z][a-z0-9-]{0,62}$'),
            runtime_version text NOT NULL CHECK (runtime_version ~ '^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$'),
            image_digest text NOT NULL CHECK (image_digest ~ '^sha256:[0-9a-f]{64}$'),
            evaluator_adapter text NOT NULL CHECK (evaluator_adapter ~ '^[a-z][a-z0-9-]{0,62}$'),
            evaluator_version text NOT NULL CHECK (evaluator_version ~ '^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$'),
            output_schema_sha256 ar.sha256 NOT NULL,
            max_seconds integer NOT NULL CHECK (max_seconds BETWEEN 1 AND 600),
            max_memory_mib integer NOT NULL CHECK (max_memory_mib BETWEEN 64 AND 4096),
            max_disk_mib integer NOT NULL CHECK (max_disk_mib BETWEEN 16 AND 8192),
            max_cpus integer NOT NULL CHECK (max_cpus BETWEEN 1 AND 4),
            max_output_bytes integer NOT NULL CHECK (max_output_bytes BETWEEN 1 AND 33554432),
            registered_by name NOT NULL,
            registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id,project_id,profile,revision),
            UNIQUE (workspace_id,project_id,profile,revision,contract_sha256),
            FOREIGN KEY (workspace_id,project_id) REFERENCES ar.projects,
            FOREIGN KEY (workspace_id,project_id,workspace_manifest_id) REFERENCES ar.artifacts,
            FOREIGN KEY (workspace_id,project_id,environment_id) REFERENCES ar.artifacts,
            FOREIGN KEY (workspace_id,project_id,dataset_id) REFERENCES ar.datasets,
            FOREIGN KEY (workspace_id,project_id,dataset_version_id) REFERENCES ar.dataset_versions,
            FOREIGN KEY (workspace_id,project_id,development_split_id) REFERENCES ar.benchmark_splits,
            CHECK (workspace_manifest_id<>environment_id)
        );

        CREATE TABLE ar.execution_profile_approvals (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            profile text NOT NULL,
            revision integer NOT NULL,
            contract_sha256 ar.sha256 NOT NULL,
            approved_by name NOT NULL,
            approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id,project_id,profile,revision),
            FOREIGN KEY (workspace_id,project_id,profile,revision,contract_sha256)
                REFERENCES ar.execution_profiles
                    (workspace_id,project_id,profile,revision,contract_sha256)
        );

        CREATE TABLE ar.execution_profile_revocations (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            profile text NOT NULL,
            revision integer NOT NULL,
            reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
            revoked_by name NOT NULL,
            revoked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id,project_id,profile,revision),
            FOREIGN KEY (workspace_id,project_id,profile,revision)
                REFERENCES ar.execution_profile_approvals
        );
    """)
    for table in ("execution_profiles", "execution_profile_approvals", "execution_profile_revocations"):
        op.execute(f"""
            ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY execution_profile_registry_scope ON ar.{table} TO CURRENT_USER
                USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
            REVOKE ALL ON ar.{table} FROM PUBLIC;
            CREATE TRIGGER immutable_registry_row BEFORE UPDATE OR DELETE ON ar.{table}
                FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();
        """)
    _functions()


def _functions():
    op.execute("""
        CREATE FUNCTION ar.execution_profile_inputs_live(p_spec ar.execution_profiles)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT coalesce(($1).workspace_id=ar.workspace_context()
                AND ar.sandbox_scope_active(($1).workspace_id,($1).project_id)
                AND EXISTS (
                    SELECT FROM ar.artifacts manifest
                    JOIN ar.artifacts environment
                        ON (environment.workspace_id,environment.project_id)=(manifest.workspace_id,manifest.project_id)
                    JOIN ar.dataset_versions dataset
                        ON (dataset.workspace_id,dataset.project_id)=(manifest.workspace_id,manifest.project_id)
                    JOIN ar.corpus_versions corpus
                        ON (corpus.workspace_id,corpus.project_id,corpus.id)
                            =(dataset.workspace_id,dataset.project_id,dataset.corpus_version_id)
                    JOIN ar.benchmark_splits split
                        ON (split.workspace_id,split.project_id,split.dataset_version_id)
                            =(dataset.workspace_id,dataset.project_id,dataset.id)
                    WHERE (manifest.workspace_id,manifest.project_id,manifest.id)
                              =(($1).workspace_id,($1).project_id,($1).workspace_manifest_id)
                        AND (environment.id,environment.sha256)=(($1).environment_id,($1).environment_sha256)
                        AND manifest.sha256=($1).workspace_manifest_sha256
                        AND manifest.status='ready' AND environment.status='ready'
                        AND manifest.kind='execution_manifest' AND environment.kind='execution_environment'
                        AND (dataset.dataset_id,dataset.id,dataset.manifest_sha256)
                            =(($1).dataset_id,($1).dataset_version_id,($1).dataset_manifest_sha256)
                        AND dataset.status='frozen' AND corpus.status='frozen'
                        AND split.split='development'
                        AND (split.id,split.split_sha256)=(($1).development_split_id,($1).development_split_sha256)
                ),false)
        $$;

        CREATE FUNCTION ar.register_execution_profile(w uuid,p uuid,spec jsonb)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE
            registration ar.execution_profiles;
            existing ar.execution_profiles;
            digest text;
            permitted constant text[] := ARRAY['profile','revision','workspace_manifest_id','workspace_manifest_sha256',
                'environment_id','environment_sha256','dataset_id','dataset_version_id','dataset_manifest_sha256',
                'development_split_id','development_split_sha256','execution_adapter','runtime_version','image_digest',
                'evaluator_adapter','evaluator_version','output_schema_sha256','max_seconds','max_memory_mib',
                'max_disk_mib','max_cpus','max_output_bytes'];
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR NOT pg_has_role(session_user,'ar_control','MEMBER')
            THEN RAISE EXCEPTION 'invalid execution profile registration scope' USING ERRCODE='42501'; END IF;
            IF spec IS NULL OR jsonb_typeof(spec)<>'object' OR octet_length(spec::text)>4000
                OR NOT spec ?& permitted OR spec - permitted <> '{}'::jsonb
                OR EXISTS (SELECT FROM jsonb_each(spec) item WHERE item.value='null'::jsonb)
                OR EXISTS (SELECT FROM unnest(ARRAY['revision','max_seconds','max_memory_mib','max_disk_mib','max_cpus',
                    'max_output_bytes']) key WHERE jsonb_typeof(spec->key)<>'number' OR spec->>key !~ '^[0-9]{1,8}$')
            THEN RAISE EXCEPTION 'invalid execution profile contract' USING ERRCODE='22023'; END IF;
            digest := encode(sha256(convert_to(jsonb_build_array('recursion-execution-profile-v1',w,p,spec)::text,'UTF8')),'hex');
            registration := jsonb_populate_record(NULL::ar.execution_profiles,spec || jsonb_build_object(
                'workspace_id',w,'project_id',p,'contract_sha256',digest,'registered_by',session_user,
                'registered_at',clock_timestamp()));
            IF NOT ar.execution_profile_inputs_live(registration) THEN
                RAISE EXCEPTION 'execution profile inputs are not ready, pinned and scoped' USING ERRCODE='23514';
            END IF;
            INSERT INTO ar.execution_profiles SELECT (registration).*
                ON CONFLICT (workspace_id,project_id,profile,revision) DO NOTHING
                RETURNING * INTO existing;
            IF NOT FOUND THEN
                SELECT * INTO STRICT existing FROM ar.execution_profiles current_profile
                    WHERE (current_profile.workspace_id,current_profile.project_id,current_profile.profile,current_profile.revision)
                        =(w,p,registration.profile,registration.revision);
                IF existing.contract_sha256<>digest THEN
                    RAISE EXCEPTION 'execution profile revision already identifies a different contract' USING ERRCODE='23505';
                END IF;
            END IF;
            RETURN to_jsonb(existing);
        END;
        $$;
    """)
    op.execute("""
        CREATE FUNCTION ar.read_registered_execution_profile(w uuid,p uuid,slug text,ver integer)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT to_jsonb(registered)
            FROM ar.execution_profiles registered
            WHERE w=ar.workspace_context() AND ar.sandbox_scope_active(w,p)
                AND (registered.workspace_id,registered.project_id,registered.profile,registered.revision)=(w,p,slug,ver)
        $$;
        CREATE FUNCTION ar.approve_execution_profile(w uuid,p uuid,slug text,ver integer,digest text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE registration ar.execution_profiles;
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR digest IS NULL OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
            THEN RETURN false; END IF;
            SELECT registered.* INTO registration FROM ar.execution_profiles registered
            WHERE (registered.workspace_id,registered.project_id,registered.profile,registered.revision)
                =(w,p,slug,ver)
            FOR SHARE;
            IF registration.profile IS NULL OR registration.contract_sha256<>digest
                OR registration.registered_by=session_user OR NOT ar.execution_profile_inputs_live(registration)
                OR EXISTS (SELECT FROM ar.execution_profile_revocations revoked
                    WHERE (revoked.workspace_id,revoked.project_id,revoked.profile,revoked.revision)=(w,p,slug,ver))
            THEN RETURN false; END IF;
            INSERT INTO ar.execution_profile_approvals (workspace_id,project_id,profile,revision,contract_sha256,approved_by)
            VALUES (w,p,slug,ver,digest,session_user) ON CONFLICT (workspace_id,project_id,profile,revision) DO NOTHING;
            RETURN true;
        END;
        $$;

        CREATE FUNCTION ar.revoke_execution_profile(w uuid,p uuid,slug text,ver integer,digest text,reason_code text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR reason_code IS NULL OR reason_code !~ '^[a-z][a-z0-9_]{0,63}$'
                OR NOT pg_has_role(session_user,'ar_evaluator','MEMBER')
            THEN RETURN false; END IF;
            INSERT INTO ar.execution_profile_revocations (workspace_id,project_id,profile,revision,reason,revoked_by)
            SELECT w,p,slug,ver,reason_code,session_user FROM ar.execution_profile_approvals approval
            WHERE (approval.workspace_id,approval.project_id,approval.profile,approval.revision,approval.contract_sha256)
                =(w,p,slug,ver,digest)
            ON CONFLICT (workspace_id,project_id,profile,revision) DO NOTHING;
            RETURN FOUND;
        END;
        $$;

        CREATE FUNCTION ar.approved_execution_profile(w uuid,p uuid,slug text,ver integer)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT to_jsonb(registered) || jsonb_build_object('approved_by',approval.approved_by,
                'approved_at',approval.approved_at)
            FROM ar.execution_profiles registered
            JOIN ar.execution_profile_approvals approval
              USING (workspace_id,project_id,profile,revision,contract_sha256)
            WHERE w=ar.workspace_context()
                AND (registered.workspace_id,registered.project_id,registered.profile,registered.revision)=(w,p,slug,ver)
                AND approval.approved_by<>registered.registered_by
                AND ar.execution_profile_inputs_live(registered)
                AND NOT EXISTS (SELECT FROM ar.execution_profile_revocations revoked
                    WHERE (revoked.workspace_id,revoked.project_id,revoked.profile,revoked.revision)=(w,p,slug,ver))
        $$;

        CREATE FUNCTION ar.approved_runner_profile(w uuid,p uuid,slug text,ver integer)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT jsonb_object_agg(field.key,field.value)
            FROM jsonb_each(ar.approved_execution_profile(w,p,slug,ver)) field
            WHERE field.key IN ('profile','revision','contract_sha256','execution_adapter','runtime_version','image_digest',
                'workspace_manifest_id','workspace_manifest_sha256','environment_id','environment_sha256',
                'output_schema_sha256','max_seconds','max_memory_mib','max_disk_mib','max_cpus','max_output_bytes')
        $$;

        REVOKE ALL ON FUNCTION ar.execution_profile_inputs_live(ar.execution_profiles),
            ar.register_execution_profile(uuid,uuid,jsonb),
            ar.read_registered_execution_profile(uuid,uuid,text,integer),
            ar.approve_execution_profile(uuid,uuid,text,integer,text),
            ar.revoke_execution_profile(uuid,uuid,text,integer,text,text),
            ar.approved_execution_profile(uuid,uuid,text,integer),
            ar.approved_runner_profile(uuid,uuid,text,integer) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.register_execution_profile(uuid,uuid,jsonb) TO ar_control;
        GRANT EXECUTE ON FUNCTION ar.approve_execution_profile(uuid,uuid,text,integer,text),
            ar.revoke_execution_profile(uuid,uuid,text,integer,text,text) TO ar_evaluator;
        GRANT EXECUTE ON FUNCTION ar.approved_execution_profile(uuid,uuid,text,integer),
            ar.read_registered_execution_profile(uuid,uuid,text,integer) TO ar_control,ar_evaluator;
        GRANT EXECUTE ON FUNCTION ar.approved_runner_profile(uuid,uuid,text,integer) TO ar_execution;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.execution_profile_revocations,ar.execution_profile_approvals,ar.execution_profiles
            IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.execution_profiles NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.execution_profiles) THEN
                RAISE EXCEPTION 'retain execution profile registry history before downgrading';
            END IF;
        END $$;
        DROP FUNCTION ar.approved_runner_profile(uuid,uuid,text,integer),
            ar.approved_execution_profile(uuid,uuid,text,integer),
            ar.revoke_execution_profile(uuid,uuid,text,integer,text,text),
            ar.read_registered_execution_profile(uuid,uuid,text,integer),
            ar.approve_execution_profile(uuid,uuid,text,integer,text),
            ar.register_execution_profile(uuid,uuid,jsonb),
            ar.execution_profile_inputs_live(ar.execution_profiles);
        DROP TABLE ar.execution_profile_revocations,ar.execution_profile_approvals,ar.execution_profiles;
    """)


