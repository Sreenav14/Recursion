"""Add scoped findings, search-build records and the outbox for M4.

Chunk text and embeddings stay in the derived search index; PostgreSQL keeps
the canonical finding records, build identity and readiness, and the durable
outbox that feeds the index. research_findings.hypothesis_id carries no
foreign key yet: ar.hypotheses belongs to a later M3 revision, and the M1/M2
review convention is to add the FK when its target table arrives.
"""

from alembic import op

revision = "0006_knowledge"
down_revision = "0005_research_tasks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE ar.search_builds (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            purpose text NOT NULL CHECK (purpose IN ('knowledge', 'memory', 'candidate')),
            corpus_version_id uuid,
            build_sha256 ar.sha256 NOT NULL,
            index_name text NOT NULL,
            mapping_version text NOT NULL,
            embedding_model text NOT NULL,
            embedding_dimension integer NOT NULL CHECK (embedding_dimension > 0),
            settings jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(settings) = 'object'),
            status text NOT NULL CHECK (status IN ('pending', 'building', 'ready', 'failed', 'deleting', 'deleted')),
            document_count integer NOT NULL CHECK (document_count >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            ready_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, corpus_version_id)
                REFERENCES ar.corpus_versions (workspace_id, project_id, id),
            UNIQUE (index_name),
            UNIQUE (workspace_id, project_id, purpose, build_sha256),
            CHECK (purpose <> 'candidate' OR corpus_version_id IS NOT NULL)
        );

        CREATE TABLE ar.research_findings (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            agent_id uuid,
            hypothesis_id uuid,
            evaluation_id uuid,
            kind text NOT NULL CHECK (kind IN ('observation', 'hypothesis', 'verified_result', 'negative_result')),
            title text NOT NULL,
            body text NOT NULL,
            revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
            status text NOT NULL CHECK (status IN ('active', 'superseded', 'retracted')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, agent_id)
                REFERENCES ar.agents (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, evaluation_id)
                REFERENCES ar.evaluations (workspace_id, project_id, campaign_id, id),
            CHECK (kind NOT IN ('verified_result', 'negative_result') OR evaluation_id IS NOT NULL)
        );

        CREATE TABLE ar.finding_sources (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            finding_id uuid NOT NULL,
            source_version_id uuid NOT NULL,
            locator text NOT NULL,
            excerpt_sha256 ar.sha256 NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, finding_id)
                REFERENCES ar.research_findings (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, source_version_id)
                REFERENCES ar.source_versions (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, campaign_id, finding_id, source_version_id, locator)
        );

        CREATE TABLE ar.attempt_search_builds (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            campaign_id uuid NOT NULL,
            attempt_id uuid NOT NULL,
            search_build_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, project_id, campaign_id, attempt_id, search_build_id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id)
                REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id),
            FOREIGN KEY (workspace_id, project_id, search_build_id)
                REFERENCES ar.search_builds (workspace_id, project_id, id)
        );

        CREATE TABLE ar.outbox_events (
            workspace_id uuid NOT NULL,
            project_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            campaign_id uuid,
            event_type text NOT NULL,
            aggregate_id uuid NOT NULL,
            aggregate_version bigint NOT NULL CHECK (aggregate_version >= 0),
            schema_version integer NOT NULL CHECK (schema_version > 0),
            payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
            status text NOT NULL CHECK (status IN ('pending', 'publishing', 'published', 'failed')),
            run_after timestamptz NOT NULL DEFAULT now(),
            lease_owner text,
            lease_until timestamptz,
            fencing_token bigint NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
            attempt_count integer NOT NULL CHECK (attempt_count >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            published_at timestamptz,
            PRIMARY KEY (workspace_id, project_id, id),
            FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
            FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
            UNIQUE (workspace_id, project_id, event_type, aggregate_id, aggregate_version)
        );

        CREATE INDEX findings_by_status ON ar.research_findings
            (workspace_id, project_id, campaign_id, status, created_at);
        CREATE INDEX pending_outbox_events ON ar.outbox_events (workspace_id, project_id, run_after, id)
            WHERE status IN ('pending', 'failed');

        CREATE TRIGGER search_build_identity BEFORE UPDATE ON ar.search_builds FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'id', 'purpose', 'corpus_version_id', 'build_sha256',
            'index_name', 'mapping_version', 'embedding_model', 'embedding_dimension', 'settings', 'created_at'
        );
        CREATE TRIGGER finding_identity BEFORE UPDATE ON ar.research_findings FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'campaign_id', 'id', 'agent_id', 'hypothesis_id',
            'evaluation_id', 'kind', 'created_at'
        );
        CREATE TRIGGER outbox_identity BEFORE UPDATE ON ar.outbox_events FOR EACH ROW
        EXECUTE FUNCTION ar.protect_columns(
            'workspace_id', 'project_id', 'id', 'campaign_id', 'event_type', 'aggregate_id',
            'aggregate_version', 'schema_version', 'payload', 'created_at'
        );

        GRANT SELECT ON ar.search_builds TO ar_control, ar_evaluator, ar_research;
        GRANT SELECT, INSERT ON ar.search_builds TO ar_ingestion, ar_execution;
        GRANT UPDATE (status, document_count, ready_at) ON ar.search_builds TO ar_ingestion, ar_execution;
        GRANT SELECT ON ar.research_findings, ar.finding_sources TO ar_control;
        GRANT SELECT, INSERT ON ar.research_findings, ar.finding_sources TO ar_research;
        GRANT UPDATE (title, body, revision, status, updated_at) ON ar.research_findings TO ar_research;
        GRANT SELECT ON ar.attempt_search_builds TO ar_control, ar_evaluator;
        GRANT INSERT ON ar.attempt_search_builds TO ar_execution;
        GRANT SELECT, INSERT ON ar.outbox_events TO ar_control, ar_ingestion;
        GRANT UPDATE (status, run_after, lease_owner, lease_until, fencing_token, attempt_count, published_at)
            ON ar.outbox_events TO ar_ingestion
    """)
    for table in ("search_builds", "research_findings", "finding_sources", "attempt_search_builds", "outbox_events"):
        op.execute(f"ALTER TABLE ar.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE ar.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_scope ON ar.{table} "
                   "USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context())")
    for table in ("finding_sources", "attempt_search_builds"):
        op.execute(f"CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON ar.{table} FOR EACH ROW "
                   "EXECUTE FUNCTION ar.reject_mutation()")


def downgrade() -> None:
    op.execute("""
        DROP TABLE ar.outbox_events, ar.attempt_search_builds, ar.finding_sources,
            ar.research_findings, ar.search_builds
    """)
