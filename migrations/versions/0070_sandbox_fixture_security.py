"""Reject inactive fixture scopes and separate receipt verification authority."""

from alembic import op

revision = "0070_sandbox_fixture_security"
down_revision = "0069_sandbox_fixture_attempts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION ar.sandbox_scope_active(p_workspace uuid, p_project uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
            previous_scope text := current_setting('app.workspace_id', true);
            active boolean;
        BEGIN
            IF p_workspace IS NULL OR p_project IS NULL THEN RETURN false; END IF;
            PERFORM set_config('app.workspace_id', p_workspace::text, true);
            PERFORM 1 FROM ar.workspaces WHERE id = p_workspace AND status = 'active' FOR SHARE;
            IF FOUND THEN
                PERFORM 1 FROM ar.projects WHERE (workspace_id, id) = (p_workspace, p_project)
                    AND status = 'active' FOR SHARE;
            END IF;
            active := FOUND;
            PERFORM set_config('app.workspace_id', coalesce(previous_scope, ''), true);
            RETURN active;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.sandbox_scope_active(uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.sandbox_scope_active(uuid, uuid) TO ar_execution;

        CREATE FUNCTION ar.guard_sandbox_fixture_attempt() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND OLD.status IN ('succeeded', 'failed', 'cancelled') THEN
                RAISE EXCEPTION 'settled sandbox attempts are immutable' USING ERRCODE = '55000';
            END IF;
            IF (TG_OP = 'INSERT' OR (NEW.status = 'running' AND OLD.status <> 'running'))
                AND NOT ar.sandbox_scope_active(NEW.workspace_id, NEW.project_id) THEN
                RAISE EXCEPTION 'sandbox fixture needs an active workspace and project' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.guard_sandbox_fixture_attempt() FROM PUBLIC;
        CREATE TRIGGER sandbox_fixture_guard BEFORE INSERT OR UPDATE ON ar.sandbox_fixture_attempts
            FOR EACH ROW EXECUTE FUNCTION ar.guard_sandbox_fixture_attempt();

        ALTER TABLE ar.sandbox_fixture_attempts ADD CONSTRAINT sandbox_fixture_scoped_fence
            UNIQUE (workspace_id, project_id, plan_id, id, fence);
        CREATE TABLE ar.sandbox_fixture_verifications (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            plan_id uuid NOT NULL,
            attempt_id uuid NOT NULL PRIMARY KEY,
            fence integer NOT NULL,
            receipt_sha256 ar.sha256 NOT NULL,
            evaluator_version text NOT NULL CHECK (evaluator_version = 'sandbox-fixture-v1'),
            passed boolean NOT NULL,
            verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            FOREIGN KEY (workspace_id, project_id, plan_id, attempt_id, fence)
                REFERENCES ar.sandbox_fixture_attempts(workspace_id, project_id, plan_id, id, fence)
        );
        ALTER TABLE ar.sandbox_fixture_verifications ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ar.sandbox_fixture_verifications FORCE ROW LEVEL SECURITY;
        CREATE POLICY sandbox_evaluator_attempt_read ON ar.sandbox_fixture_attempts FOR SELECT TO ar_evaluator
            USING (workspace_id = ar.workspace_context() AND status = 'succeeded');
        CREATE POLICY sandbox_verification_read ON ar.sandbox_fixture_verifications FOR SELECT TO ar_control, ar_evaluator
            USING (workspace_id = ar.workspace_context());
        CREATE POLICY sandbox_verification_insert ON ar.sandbox_fixture_verifications FOR INSERT TO ar_evaluator
            WITH CHECK (workspace_id = ar.workspace_context() AND EXISTS (
                SELECT 1 FROM ar.sandbox_fixture_attempts AS a
                WHERE (a.workspace_id, a.project_id, a.plan_id, a.id, a.fence) =
                    (sandbox_fixture_verifications.workspace_id, sandbox_fixture_verifications.project_id,
                     sandbox_fixture_verifications.plan_id, sandbox_fixture_verifications.attempt_id,
                     sandbox_fixture_verifications.fence)
                    AND a.status = 'succeeded'
            ));
        REVOKE ALL ON ar.sandbox_fixture_verifications FROM PUBLIC;
        GRANT SELECT ON ar.sandbox_fixture_attempts TO ar_evaluator;
        GRANT SELECT ON ar.sandbox_fixture_verifications TO ar_control, ar_evaluator;
        GRANT INSERT ON ar.sandbox_fixture_verifications TO ar_evaluator;
    """)


def downgrade():
    op.execute("""
        LOCK TABLE ar.sandbox_fixture_verifications IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE ar.sandbox_fixture_verifications NO FORCE ROW LEVEL SECURITY;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM ar.sandbox_fixture_verifications) THEN
                RAISE EXCEPTION 'archive sandbox verifications before downgrading';
            END IF;
        END $$;
        DROP TABLE ar.sandbox_fixture_verifications;
        REVOKE SELECT ON ar.sandbox_fixture_attempts FROM ar_evaluator;
        DROP POLICY sandbox_evaluator_attempt_read ON ar.sandbox_fixture_attempts;
        ALTER TABLE ar.sandbox_fixture_attempts DROP CONSTRAINT sandbox_fixture_scoped_fence;
        DROP TRIGGER sandbox_fixture_guard ON ar.sandbox_fixture_attempts;
        DROP FUNCTION ar.guard_sandbox_fixture_attempt();
        DROP FUNCTION ar.sandbox_scope_active(uuid, uuid);
    """)
