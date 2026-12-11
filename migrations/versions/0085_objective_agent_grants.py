"""Pin objective specialist grants before fenced model dispatch."""

from alembic import op

revision = "0085_objective_agent_grants"
down_revision = "0084_research_object_retention"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.objective_specialist_grants (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            specialist_id uuid NOT NULL,
            parent_specialist_id uuid,
            iteration integer NOT NULL CHECK (iteration BETWEEN 0 AND 3),
            grant_sha256 ar.sha256 NOT NULL,
            grant_record jsonb NOT NULL CHECK (
                jsonb_typeof(grant_record) = 'object' AND octet_length(grant_record::text) <= 8192
                AND (grant_record->>'schema') = 'objective-specialist-grant-v1'
            ),
            lease_job_id uuid NOT NULL,
            lease_owner text NOT NULL CHECK (length(lease_owner) BETWEEN 1 AND 500),
            fencing_token bigint NOT NULL CHECK (fencing_token > 0),
            pinned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, project_id, plan_id, specialist_id),
            FOREIGN KEY (workspace_id, project_id, plan_id)
                REFERENCES ar.research_runs(workspace_id, project_id, plan_id),
            FOREIGN KEY (workspace_id, project_id, plan_id, parent_specialist_id)
                REFERENCES ar.objective_specialist_grants(workspace_id, project_id, plan_id, specialist_id),
            CHECK ((parent_specialist_id IS NULL AND iteration = 0)
                    OR (parent_specialist_id IS NOT NULL AND parent_specialist_id <> specialist_id AND iteration > 0)),
            CHECK ((
                grant_record->'assignment'->>'id' = specialist_id::text
                AND grant_record->'assignment'->>'iteration' = iteration::text
                AND (grant_record->'assignment'->>'parent_id') IS NOT DISTINCT FROM parent_specialist_id::text
                AND (grant_record->'resources'->>'model_calls')::integer BETWEEN 1 AND 2
                AND (grant_record->'resources'->>'model_tokens')::integer BETWEEN 1 AND 250000
                AND (grant_record->'resources'->>'context_bytes')::integer BETWEEN 1 AND 72000
                AND grant_record->'resources'->>'tool_calls' = '0'
                AND grant_record->'resources'->>'workspace_bytes' = '0'
                AND grant_record->'resources'->>'execution_seconds' = '0'
            ) IS TRUE)
        );
        ALTER TABLE ar.objective_specialist_grants ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.objective_specialist_grants FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_objective_specialist_grants ON ar.objective_specialist_grants TO ar_control
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        REVOKE ALL ON ar.objective_specialist_grants FROM PUBLIC;
        GRANT SELECT, INSERT ON ar.objective_specialist_grants TO ar_control;

        CREATE FUNCTION ar.guard_objective_specialist_grant() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, ar
        AS $$
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                RAISE EXCEPTION 'objective specialist grants are immutable';
            END IF;
            IF NOT EXISTS (
                SELECT 1
                FROM ar.research_runs r
                JOIN ar.projects p ON (p.workspace_id,p.id)=(r.workspace_id,r.project_id)
                JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)=
                    (r.workspace_id,r.project_id,r.investigation_job_id)
                WHERE (r.workspace_id,r.project_id,r.plan_id)=
                    (NEW.workspace_id,NEW.project_id,NEW.plan_id)
                    AND p.status='active' AND r.objective_review AND r.control_state='running'
                    AND (r.work_deadline IS NULL OR r.work_deadline>clock_timestamp())
                    AND j.id=NEW.lease_job_id AND j.status='running' AND j.lease_owner=NEW.lease_owner
                    AND j.fencing_token=NEW.fencing_token AND j.lease_until>clock_timestamp()
                    AND (j.payload#>'{model_budget,specialist_budget,durable_grants}')='true'::jsonb
            ) THEN
                RAISE EXCEPTION 'objective specialist grant lacks an active fenced authorization';
            END IF;
            RETURN NEW;
        END
        $$;
        CREATE TRIGGER guard_objective_specialist_grant
            BEFORE INSERT OR UPDATE OR DELETE ON ar.objective_specialist_grants
            FOR EACH ROW EXECUTE FUNCTION ar.guard_objective_specialist_grant();
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.objective_specialist_grants IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.objective_specialist_grants DISABLE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.objective_specialist_grants) THEN
                RAISE EXCEPTION 'retain objective specialist grant evidence before downgrading';
            END IF;
        END $$;
        DROP TABLE ar.objective_specialist_grants;
        DROP FUNCTION ar.guard_objective_specialist_grant();
    """)

