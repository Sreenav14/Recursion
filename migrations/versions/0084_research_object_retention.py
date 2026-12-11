"""Reserve bounded object storage and fence exact-version expiration."""

from alembic import op

revision = "0084_research_object_retention"
down_revision = "0083_object_ui_admission"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.research_object_reservations (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            execution_job_id uuid NOT NULL,
            reserved_bytes bigint NOT NULL CHECK (reserved_bytes BETWEEN 2 AND 9437184),
            PRIMARY KEY (workspace_id,project_id,execution_job_id),
            FOREIGN KEY (workspace_id,project_id,execution_job_id)
                REFERENCES ar.restricted_execution_phases(workspace_id,project_id,execution_job_id)
        );
        CREATE TABLE ar.research_object_retention (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            execution_job_id uuid NOT NULL,
            attempt_id uuid NOT NULL,
            channel text NOT NULL CHECK (channel IN ('predictions','models')),
            object_key text NOT NULL,
            sha256 ar.sha256 NOT NULL,
            size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 4194304),
            runner_owner text NOT NULL,
            runner_fence bigint NOT NULL CHECK (runner_fence > 0),
            version_id text,
            retain_until timestamptz NOT NULL DEFAULT clock_timestamp(),
            cleanup_token uuid,
            cleanup_until timestamptz,
            retry_after timestamptz NOT NULL DEFAULT clock_timestamp(),
            removed_at timestamptz,
            failure_count bigint NOT NULL DEFAULT 0 CHECK (failure_count>=0),
            last_failure text CHECK (last_failure IN ('access_denied','unavailable','unconfirmed')),
            last_failure_at timestamptz,
            CHECK ((last_failure IS NULL)=(last_failure_at IS NULL)),
            outcome text CHECK (outcome IN ('removed','already_absent','access_denied','unavailable','unconfirmed')),
            PRIMARY KEY (workspace_id,project_id,attempt_id,channel),
            UNIQUE (workspace_id,project_id,object_key),
            FOREIGN KEY (workspace_id,project_id,execution_job_id)
                REFERENCES ar.research_object_reservations(workspace_id,project_id,execution_job_id),
            CONSTRAINT research_object_version_format CHECK (version_id IS NULL OR (length(version_id) BETWEEN 1 AND 1024 AND version_id !~ '[^!-~]' AND lower(version_id)<>'null')),
            CHECK ((cleanup_token IS NULL)=(cleanup_until IS NULL)),
            CHECK (removed_at IS NULL OR (version_id IS NOT NULL AND cleanup_token IS NULL
                AND outcome IS NOT NULL AND outcome IN ('removed','already_absent')))
        );
        CREATE INDEX research_object_retention_due
            ON ar.research_object_retention (workspace_id,project_id,retain_until,retry_after)
            WHERE removed_at IS NULL AND version_id IS NOT NULL;
    """)
    for table in ("research_object_reservations", "research_object_retention"):
        op.execute(f"""
            ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY object_retention_owner_scope ON ar.{table} TO CURRENT_USER
                USING (workspace_id=ar.workspace_context()) WITH CHECK (workspace_id=ar.workspace_context());
            REVOKE ALL ON ar.{table} FROM PUBLIC;
        """)
    _reservation()
    _runner()
    _receipts()
    _cleanup()


def _reservation():
    op.execute("""
        CREATE FUNCTION ar.research_object_held_bytes(w uuid,p uuid)
        RETURNS bigint LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT coalesce(sum(x.reserved_bytes),0)::bigint
            FROM ar.research_object_reservations x
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=(x.workspace_id,x.project_id,x.execution_job_id)
            WHERE x.workspace_id=w AND w=ar.workspace_context() AND (p IS NULL OR x.project_id=p) AND
                (j.status NOT IN ('succeeded','failed','cancelled') OR EXISTS (
                    SELECT FROM ar.research_object_retention r
                    WHERE (r.workspace_id,r.project_id,r.execution_job_id)
                        =(x.workspace_id,x.project_id,x.execution_job_id) AND r.removed_at IS NULL))
        $$;

        CREATE FUNCTION ar.reserve_research_object_phase()
        RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE bytes bigint;
        BEGIN
            SELECT 2*((binding.environment->'resources'->>'max_prediction_bytes')::bigint+
                      (binding.environment->'resources'->>'max_artifact_bytes')::bigint)
            INTO bytes FROM ar.object_research_bindings binding
            WHERE (binding.workspace_id,binding.project_id,binding.plan_id,binding.comparison_id)
                =(NEW.workspace_id,NEW.project_id,NEW.plan_id,NEW.comparison_id);
            IF NOT FOUND THEN RETURN NEW; END IF;
            IF NEW.workspace_id IS DISTINCT FROM ar.workspace_context() OR bytes NOT BETWEEN 2 AND 9437184
                THEN RAISE EXCEPTION 'invalid research object quota reservation' USING ERRCODE='22023';
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended('research-object-retention:'||NEW.workspace_id::text,0));
            IF ar.research_object_held_bytes(NEW.workspace_id,NEW.project_id)+bytes>67108864 OR
                ar.research_object_held_bytes(NEW.workspace_id,NULL)+bytes>268435456
            THEN RAISE EXCEPTION 'research object retention quota exhausted' USING ERRCODE='53000'; END IF;
            INSERT INTO ar.research_object_reservations
                VALUES (NEW.workspace_id,NEW.project_id,NEW.execution_job_id,bytes);
            RETURN NEW;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.research_object_held_bytes(uuid,uuid),
            ar.reserve_research_object_phase() FROM PUBLIC;
        CREATE TRIGGER reserve_research_object_phase AFTER INSERT ON ar.restricted_execution_phases
            FOR EACH ROW EXECUTE FUNCTION ar.reserve_research_object_phase();
    """)


def _runner():
    op.execute("""
        CREATE FUNCTION ar.reserve_research_object_put(w uuid,p uuid,job uuid,claimant text,fence bigint,
            attempt uuid,channel text,digest text,bytes integer)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE lease jsonb; maximum integer; intent ar.research_object_retention;
        BEGIN
            IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_execution','MEMBER')
                OR coalesce(digest,'') !~ '^[0-9a-f]{64}$'
                OR channel IS NULL OR channel NOT IN ('models','predictions') THEN RETURN false; END IF;
            lease:=ar.object_handoff_lease(w,p,job,claimant,fence);
            IF lease IS NULL OR attempt IS NULL OR attempt::text NOT IN (
                lease->>'baseline_attempt_id',lease->>'candidate_attempt_id') OR NOT EXISTS (
                SELECT FROM ar.research_object_reservations r
                    WHERE (r.workspace_id,r.project_id,r.execution_job_id)=(w,p,job))
            THEN RETURN false; END IF;
            maximum:=(lease->'environment'->'resources'->>
                (CASE channel WHEN 'models' THEN 'max_artifact_bytes' ELSE 'max_prediction_bytes' END))::integer;
            IF bytes IS NULL OR bytes NOT BETWEEN 1 AND maximum THEN RETURN false; END IF;
            INSERT INTO ar.research_object_retention (workspace_id,project_id,execution_job_id,attempt_id,channel,
                object_key,sha256,size_bytes,runner_owner,runner_fence)
            VALUES (w,p,job,attempt,channel,'research-results/'||w::text||'/'||p::text||'/'||attempt::text||'/'||channel||'/'||digest,
                digest,bytes,claimant,fence)
            ON CONFLICT ON CONSTRAINT research_object_retention_pkey DO NOTHING;
            SELECT * INTO intent FROM ar.research_object_retention r
                WHERE (r.workspace_id,r.project_id,r.attempt_id,r.channel)=(w,p,attempt,$7);
            RETURN coalesce(intent.execution_job_id=job AND intent.runner_owner=claimant AND intent.runner_fence=fence
                AND intent.sha256=digest AND intent.size_bytes=bytes AND intent.version_id IS NULL,false);
        END;
        $$;

        CREATE FUNCTION ar.record_research_object_put(w uuid,p uuid,job uuid,claimant text,fence bigint,
            attempt uuid,channel text,ref jsonb)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_execution','MEMBER')
                OR channel IS NULL OR channel NOT IN ('models','predictions')
                OR NOT ar.object_lane_ref_ok(w,p,attempt,channel,ref,4194304)
                OR length(ref->>'version_id') NOT BETWEEN 1 AND 1024 OR (ref->>'version_id') ~ '[^!-~]'
            THEN RETURN false; END IF;
            UPDATE ar.research_object_retention r SET version_id=ref->>'version_id'
            WHERE (r.workspace_id,r.project_id,r.execution_job_id,r.attempt_id,r.channel)=(w,p,job,attempt,$7)
                AND (r.runner_owner,r.runner_fence,r.object_key,r.sha256,r.size_bytes)
                    =(claimant,fence,ref->>'key',ref->>'sha256',(ref->>'size_bytes')::integer)
                AND r.removed_at IS NULL AND r.cleanup_token IS NULL
                AND (r.version_id IS NULL OR r.version_id=ref->>'version_id');
            RETURN FOUND;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.reserve_research_object_put(uuid,uuid,uuid,text,bigint,uuid,text,text,integer),
            ar.record_research_object_put(uuid,uuid,uuid,text,bigint,uuid,text,jsonb) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.reserve_research_object_put(uuid,uuid,uuid,text,bigint,uuid,text,text,integer),
            ar.record_research_object_put(uuid,uuid,uuid,text,bigint,uuid,text,jsonb) TO ar_execution;
    """)


def _receipts():
    op.execute("""
        CREATE FUNCTION ar.retain_fenced_object_research_receipt()
        RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE retention_seconds integer; lane text; channel_name text; body jsonb; ref jsonb;
        BEGIN
            SELECT (n.environment->'resources'->>'artifact_retention_seconds')::integer INTO retention_seconds
            FROM ar.restricted_execution_phases ph JOIN ar.object_research_bindings n
                ON (n.workspace_id,n.project_id,n.plan_id,n.comparison_id)
                    =(ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
            WHERE (ph.workspace_id,ph.project_id,ph.execution_job_id)=(NEW.workspace_id,NEW.project_id,NEW.execution_job_id);
            IF NOT FOUND THEN RETURN NEW; END IF;
            FOREACH lane IN ARRAY ARRAY['baseline','candidate'] LOOP
                body:=NEW.pair->lane;
                FOREACH channel_name IN ARRAY ARRAY['predictions','models'] LOOP
                    ref:=body->(CASE channel_name WHEN 'models' THEN 'model' ELSE 'predictions' END);
                    IF ref='null'::jsonb AND channel_name='models' THEN CONTINUE; END IF;
                    UPDATE ar.research_object_retention r SET retain_until=clock_timestamp()+
                        make_interval(secs=>CASE channel_name WHEN 'models' THEN retention_seconds ELSE 0 END)
                    WHERE (r.workspace_id,r.project_id,r.execution_job_id,r.attempt_id,r.channel)
                        =(NEW.workspace_id,NEW.project_id,NEW.execution_job_id,(body->>'attempt_id')::uuid,channel_name)
                        AND (r.runner_fence,r.object_key,r.version_id,r.sha256,r.size_bytes)
                            =(NEW.execution_fence,ref->>'key',ref->>'version_id',ref->>'sha256',(ref->>'size_bytes')::integer)
                        AND r.cleanup_token IS NULL AND r.removed_at IS NULL;
                    IF NOT FOUND THEN
                        RAISE EXCEPTION 'missing exact pre-publication research object record' USING ERRCODE='22023';
                    END IF;
                END LOOP;
            END LOOP;
            RETURN NEW;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.retain_fenced_object_research_receipt() FROM PUBLIC;
        CREATE TRIGGER retain_fenced_object_research_receipt AFTER INSERT ON ar.restricted_execution_receipts
            FOR EACH ROW EXECUTE FUNCTION ar.retain_fenced_object_research_receipt();
    """)


def _cleanup():
    op.execute("""
        CREATE FUNCTION ar.research_object_removable(r ar.research_object_retention)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT ($1).workspace_id=ar.workspace_context() AND ($1).removed_at IS NULL
                AND ($1).version_id IS NOT NULL AND ($1).retain_until<=clock_timestamp()
                AND EXISTS (SELECT FROM ar.jobs execution
                    WHERE (execution.workspace_id,execution.project_id,execution.id)
                        =(($1).workspace_id,($1).project_id,($1).execution_job_id)
                    AND execution.status IN ('succeeded','failed','cancelled'))
                AND NOT EXISTS (SELECT FROM ar.restricted_execution_receipts rr
                    JOIN ar.jobs evaluation ON (evaluation.workspace_id,evaluation.project_id,evaluation.id)
                        =(rr.workspace_id,rr.project_id,rr.evaluation_job_id)
                    WHERE (rr.workspace_id,rr.project_id,rr.execution_job_id)
                        =(($1).workspace_id,($1).project_id,($1).execution_job_id)
                    AND evaluation.status NOT IN ('succeeded','failed','cancelled'))
                AND NOT EXISTS (SELECT FROM ar.artifacts a
                    WHERE (a.workspace_id,a.project_id,a.bucket,a.object_key,a.object_version)
                        =(($1).workspace_id,($1).project_id,'ar-artifacts',($1).object_key,($1).version_id)
                    AND a.status IN ('pending','ready'))
        $$;

        CREATE FUNCTION ar.guard_retained_research_artifact_reference()
        RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE tracked ar.research_object_retention;
        BEGIN
            IF NEW.bucket<>'ar-artifacts' OR left(NEW.object_key,17)<>'research-results/'
                OR NEW.status NOT IN ('pending','ready') THEN RETURN NEW; END IF;
            IF NEW.workspace_id IS DISTINCT FROM ar.workspace_context() THEN
                RAISE EXCEPTION 'wrong research artifact scope' USING ERRCODE='42501';
            END IF;
            SELECT * INTO tracked FROM ar.research_object_retention r
                WHERE (r.workspace_id,r.project_id,r.object_key,r.version_id)
                    =(NEW.workspace_id,NEW.project_id,NEW.object_key,NEW.object_version) FOR UPDATE;
            IF NOT FOUND OR tracked.removed_at IS NOT NULL OR tracked.cleanup_token IS NOT NULL
                OR tracked.sha256<>NEW.sha256 OR tracked.size_bytes<>NEW.size_bytes
            THEN RAISE EXCEPTION 'research artifact version is not retained' USING ERRCODE='55000'; END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER guard_retained_research_artifact_reference
            BEFORE INSERT OR UPDATE OF bucket,object_key,object_version,workspace_id,project_id,sha256,size_bytes,status
            ON ar.artifacts FOR EACH ROW EXECUTE FUNCTION ar.guard_retained_research_artifact_reference();

        CREATE FUNCTION ar.claim_research_object_removal(w uuid,p uuid,seconds integer)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE picked ar.research_object_retention;
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context() OR seconds IS NULL
                OR seconds NOT BETWEEN 5 AND 300 OR NOT pg_has_role(session_user,'ar_control','MEMBER')
            THEN RETURN NULL; END IF;
            SELECT * INTO picked FROM ar.research_object_retention r
                WHERE (r.workspace_id,r.project_id)=(w,p) AND r.retry_after<=clock_timestamp()
                    AND (r.cleanup_token IS NULL OR r.cleanup_until<=clock_timestamp())
                    AND ar.research_object_removable(r)
                ORDER BY r.retain_until,r.attempt_id,r.channel LIMIT 1 FOR UPDATE SKIP LOCKED;
            IF NOT FOUND THEN RETURN NULL; END IF;
            UPDATE ar.research_object_retention r SET cleanup_token=gen_random_uuid(),
                cleanup_until=clock_timestamp()+make_interval(secs=>seconds)
                WHERE (r.workspace_id,r.project_id,r.attempt_id,r.channel)=(w,p,picked.attempt_id,picked.channel)
                RETURNING * INTO picked;
            RETURN jsonb_build_object('attempt_id',picked.attempt_id,'channel',picked.channel,
                'lease_token',picked.cleanup_token,'retention_until',picked.retain_until,'ref',
                jsonb_build_object('bucket','ar-artifacts','key',picked.object_key,'version_id',picked.version_id,
                    'sha256',picked.sha256,'size_bytes',picked.size_bytes));
        END;
        $$;

        CREATE FUNCTION ar.active_research_object_removal(w uuid,p uuid,attempt uuid,channel text,token uuid,version text)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER') AND EXISTS (
                SELECT FROM ar.research_object_retention r
                WHERE (r.workspace_id,r.project_id,r.attempt_id,r.channel,r.cleanup_token,r.version_id)=(w,p,attempt,$4,token,version)
                    AND r.cleanup_until>clock_timestamp() AND ar.research_object_removable(r))
        $$;

        CREATE FUNCTION ar.finish_research_object_removal(w uuid,p uuid,attempt uuid,channel text,
            token uuid,version text,status text)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        BEGIN
            IF w IS DISTINCT FROM ar.workspace_context() OR NOT pg_has_role(session_user,'ar_control','MEMBER')
                OR status IS NULL OR status NOT IN ('removed','already_absent','access_denied','unavailable','unconfirmed')
            THEN RETURN false; END IF;
            UPDATE ar.research_object_retention r SET outcome=status,cleanup_token=NULL,cleanup_until=NULL,
                failure_count=r.failure_count+CASE WHEN status IN ('access_denied','unavailable','unconfirmed') THEN 1 ELSE 0 END,
                last_failure=CASE WHEN status IN ('access_denied','unavailable','unconfirmed') THEN status ELSE r.last_failure END,
                last_failure_at=CASE WHEN status IN ('access_denied','unavailable','unconfirmed')
                    THEN clock_timestamp() ELSE r.last_failure_at END,
                removed_at=CASE WHEN status IN ('removed','already_absent') THEN clock_timestamp() ELSE NULL END,
                retry_after=clock_timestamp()+make_interval(secs=>CASE status WHEN 'access_denied' THEN 3600 ELSE 300 END)
            WHERE (r.workspace_id,r.project_id,r.attempt_id,r.channel,r.cleanup_token,r.version_id)
                =(w,p,attempt,$4,token,version)
                AND r.cleanup_until>clock_timestamp() AND ar.research_object_removable(r);
            RETURN FOUND;
        END;
        $$;

        CREATE FUNCTION ar.research_object_retention_status(w uuid,p uuid)
        RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            SELECT CASE WHEN w=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
            THEN jsonb_build_object('project_reserved_bytes',ar.research_object_held_bytes(w,p),
                'workspace_reserved_bytes',ar.research_object_held_bytes(w,NULL),
                'unknown_versions',count(*) FILTER (WHERE r.version_id IS NULL),
                'access_denied',count(*) FILTER (WHERE r.removed_at IS NULL AND r.outcome='access_denied'),
                'failed_cleanup_attempts',coalesce(sum(r.failure_count),0),
                'retained_objects',count(*) FILTER (WHERE r.removed_at IS NULL AND r.version_id IS NOT NULL),
                'removed_objects',count(*) FILTER (WHERE r.removed_at IS NOT NULL)) ELSE NULL END
            FROM ar.research_object_retention r WHERE (r.workspace_id,r.project_id)=(w,p)
        $$;
        REVOKE ALL ON FUNCTION ar.research_object_removable(ar.research_object_retention),
            ar.guard_retained_research_artifact_reference(),
            ar.claim_research_object_removal(uuid,uuid,integer),
            ar.active_research_object_removal(uuid,uuid,uuid,text,uuid,text),
            ar.finish_research_object_removal(uuid,uuid,uuid,text,uuid,text,text),
            ar.research_object_retention_status(uuid,uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.claim_research_object_removal(uuid,uuid,integer),
            ar.active_research_object_removal(uuid,uuid,uuid,text,uuid,text),
            ar.finish_research_object_removal(uuid,uuid,uuid,text,uuid,text,text),
            ar.research_object_retention_status(uuid,uuid) TO ar_control;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.research_object_retention,ar.research_object_reservations IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.research_object_retention NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE ar.research_object_reservations NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.research_object_reservations) OR EXISTS (SELECT FROM ar.research_object_retention)
                THEN RAISE EXCEPTION 'retain research object quota and cleanup evidence before downgrading'; END IF;
        END $$;
        DROP TRIGGER guard_retained_research_artifact_reference ON ar.artifacts;
        DROP TRIGGER retain_fenced_object_research_receipt ON ar.restricted_execution_receipts;
        DROP TRIGGER reserve_research_object_phase ON ar.restricted_execution_phases;
        DROP FUNCTION ar.guard_retained_research_artifact_reference(),
            ar.retain_fenced_object_research_receipt(),
            ar.reserve_research_object_phase(),
            ar.research_object_retention_status(uuid,uuid),
            ar.finish_research_object_removal(uuid,uuid,uuid,text,uuid,text,text),
            ar.active_research_object_removal(uuid,uuid,uuid,text,uuid,text),
            ar.claim_research_object_removal(uuid,uuid,integer),
            ar.research_object_removable(ar.research_object_retention),
            ar.record_research_object_put(uuid,uuid,uuid,text,bigint,uuid,text,jsonb),
            ar.reserve_research_object_put(uuid,uuid,uuid,text,bigint,uuid,text,text,integer),
            ar.research_object_held_bytes(uuid,uuid);
        DROP TABLE ar.research_object_retention,ar.research_object_reservations;
    """)

