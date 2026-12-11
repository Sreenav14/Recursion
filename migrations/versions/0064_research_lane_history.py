"""Keep committed lane transitions available after worker and browser restarts."""

from alembic import op

revision = "0064_research_lane_history"
down_revision = "0063_repository_intake_queue"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE ar.research_lane_history (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            job_id uuid NOT NULL,
            id bigint GENERATED ALWAYS AS IDENTITY,
            status text NOT NULL,
            attempt integer NOT NULL,
            occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (workspace_id, project_id, job_id, id),
            FOREIGN KEY (workspace_id, project_id, job_id) REFERENCES ar.jobs(workspace_id, project_id, id)
                ON DELETE CASCADE
        );
        ALTER TABLE ar.research_lane_history ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.research_lane_history FORCE ROW LEVEL SECURITY;
        CREATE POLICY research_lane_history_scope ON ar.research_lane_history
            USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());
        GRANT SELECT ON ar.research_lane_history TO ar_control;

        CREATE FUNCTION ar.record_research_lane_history() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF NEW.job_type IN ('repository_fixture_investigation', 'repository_fixture_experiment',
                                'repository_fixture_confirmation')
                AND (TG_OP = 'INSERT' OR (NEW.status, NEW.attempt_count) IS DISTINCT FROM (OLD.status, OLD.attempt_count))
            THEN
                INSERT INTO ar.research_lane_history(workspace_id, project_id, job_id, status, attempt)
                VALUES (NEW.workspace_id, NEW.project_id, NEW.id, NEW.status, NEW.attempt_count);
            END IF;
            RETURN NULL;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.record_research_lane_history() FROM PUBLIC;
        CREATE TRIGGER research_lane_history AFTER INSERT OR UPDATE OF status, attempt_count ON ar.jobs
            FOR EACH ROW EXECUTE FUNCTION ar.record_research_lane_history()
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.jobs IN SHARE ROW EXCLUSIVE MODE;
        ALTER TABLE ar.research_lane_history NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM ar.research_lane_history) THEN
                RAISE EXCEPTION 'archive research lane history before downgrading';
            END IF;
        END $$;
        DROP TRIGGER research_lane_history ON ar.jobs;
        DROP FUNCTION ar.record_research_lane_history();
        DROP TABLE ar.research_lane_history
    """)
