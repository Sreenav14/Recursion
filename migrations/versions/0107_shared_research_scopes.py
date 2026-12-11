"""Expose active scope IDs to the existing promoted research worker."""

from alembic import op

revision = "0107_shared_research_scopes"
down_revision = "0106_python_active_owner"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        GRANT SELECT (id, status) ON ar.workspaces TO recursion_migrator;
        GRANT SELECT (workspace_id, id, status) ON ar.projects TO recursion_migrator;
        CREATE POLICY shared_research_active_workspaces ON ar.workspaces FOR SELECT TO recursion_migrator
          USING (status = 'active' AND session_user = 'recursion_lab_91cce7eb_research');
        CREATE POLICY shared_research_active_projects ON ar.projects FOR SELECT TO recursion_migrator
          USING (status = 'active' AND session_user = 'recursion_lab_91cce7eb_research');

        CREATE FUNCTION ar.shared_research_scopes(after_workspace uuid, after_project uuid)
        RETURNS TABLE (workspace_id uuid, project_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          SELECT p.workspace_id, p.id
          FROM ar.projects p JOIN ar.workspaces w ON w.id = p.workspace_id AND w.status = 'active'
          WHERE p.status = 'active'
            AND (after_workspace IS NULL AND after_project IS NULL
                 OR (p.workspace_id, p.id) > (after_workspace, after_project))
          ORDER BY p.workspace_id, p.id LIMIT 32
        $$;
        REVOKE ALL ON FUNCTION ar.shared_research_scopes(uuid, uuid) FROM PUBLIC;
        ALTER FUNCTION ar.shared_research_scopes(uuid, uuid) OWNER TO recursion_migrator;
        DO $grant$
        BEGIN
          IF current_database() = 'recursion_rehearsal_071_087'
             AND to_regrole('recursion_lab_91cce7eb_research') IS NOT NULL THEN
            GRANT EXECUTE ON FUNCTION ar.shared_research_scopes(uuid, uuid) TO recursion_lab_91cce7eb_research;
          END IF;
        END
        $grant$;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION ar.shared_research_scopes(uuid, uuid);
        DROP POLICY shared_research_active_projects ON ar.projects;
        DROP POLICY shared_research_active_workspaces ON ar.workspaces;
        REVOKE SELECT (workspace_id, id, status) ON ar.projects FROM recursion_migrator;
        REVOKE SELECT (id, status) ON ar.workspaces FROM recursion_migrator;
    """)
