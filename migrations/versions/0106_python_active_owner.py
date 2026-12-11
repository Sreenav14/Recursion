"""Allow the existing admission checker to see only its plan's active owner."""
from alembic import op

revision = "0106_python_active_owner"
down_revision = "0105_python_baseline_handoff"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(r"""
        DO $policy$
        DECLARE checker name;
        BEGIN
            SELECT pg_get_userbyid(p.proowner) INTO STRICT checker
            FROM pg_proc p WHERE p.oid=to_regprocedure('ar.next_authorized_python_plan(uuid,uuid,text)');
            EXECUTE $ddl$
                CREATE POLICY python_authorized_owner_active_lookup ON ar.users FOR SELECT TO $ddl$ || quote_ident(checker) || $rule$
                USING (disabled_at IS NULL AND pg_has_role(session_user,'ar_control','MEMBER') AND EXISTS (
                    SELECT FROM ar.python_plan_authorizations a WHERE a.workspace_id=ar.workspace_context()
                      AND a.authorized_by=users.id AND a.expires_at>clock_timestamp()
                ))
            $rule$;
        END $policy$;
    """)


def downgrade():
    op.execute("DROP POLICY python_authorized_owner_active_lookup ON ar.users")
