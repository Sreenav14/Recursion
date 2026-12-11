"""Publish one exact measured-parent successor without granting approval."""
from alembic import op


revision = "0098_object_successor_manifest"
down_revision = "0097_python_review_status"
branch_labels = None
depends_on = None


_CONTEXT = "ar.object_revision_context(uuid,uuid,uuid)"
_RETAINED = "ar.retained_manifest_candidate_matches(uuid,uuid,uuid,text,text,jsonb)"
_REQUEST = "ar.request_execution_manifest_registration(uuid,uuid,uuid,text,integer,text)"
_NEXT = "ar.next_execution_manifest_registration(uuid,uuid)"
_REVIEW = "ar.next_object_successor_review(uuid,uuid,uuid)"
_PROOF = "ar.execution_manifest_successor_proof(uuid,uuid,uuid,text,text)"
_CONTROL = "ar.control_retained_successor_manifest(uuid,uuid,uuid,text,text,uuid,text,integer,text)"
_ROLE_KEY = "recursion.migration_0098_entry_role"

_PROOF_SQL = """
CREATE FUNCTION ar.execution_manifest_successor_proof(w uuid,p uuid,plan uuid,plan_digest text,version_digest text)
RETURNS jsonb LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT jsonb_build_object('manifest',outcome.manifest,'proposal_sha256',outcome.proposal_sha256,
            'baseline',jsonb_build_array(binding.baseline_profile,binding.baseline_revision,
                                                   binding.baseline_contract_sha256))
    FROM ar.object_model_revision_outcomes outcome
    JOIN ar.object_model_revision_requests request ON
        (request.workspace_id,request.project_id,request.plan_id,request.comparison_id)
        =(outcome.workspace_id,outcome.project_id,outcome.plan_id,outcome.comparison_id)
    JOIN ar.jobs model_job ON (model_job.workspace_id,model_job.project_id,model_job.id)
        =(request.workspace_id,request.project_id,request.job_id)
    JOIN ar.object_research_bindings binding ON
        (binding.workspace_id,binding.project_id,binding.plan_id,binding.comparison_id)
        =(outcome.workspace_id,outcome.project_id,outcome.plan_id,outcome.comparison_id)
    JOIN ar.research_runs run ON (run.workspace_id,run.project_id,run.plan_id)
        =(outcome.workspace_id,outcome.project_id,outcome.plan_id)
    CROSS JOIN LATERAL (SELECT ar.object_revision_context($1,$2,$3) AS score) context
    WHERE $1=ar.workspace_context() AND ar.sandbox_scope_active($1,$2)
      AND (pg_has_role(session_user,'ar_evaluator','MEMBER') OR pg_has_role(session_user,'ar_control','MEMBER'))
      AND (outcome.workspace_id,outcome.project_id,outcome.plan_id)=($1,$2,$3)
      AND run.plan_sha256=$4 AND run.work_deadline>clock_timestamp()+interval '10 seconds'
      AND context.score->>'comparison_id'=outcome.comparison_id::text
      AND context.score->>'evaluation_job_id'=request.evaluation_job_id::text
      AND context.score->>'prior_version'=outcome.manifest->>'parent_sha256'
      AND context.score->>'prior_version'<>$5 AND context.score->>'baseline_version'<>$5
      AND model_job.status='succeeded' AND model_job.lease_owner IS NULL AND model_job.lease_until IS NULL
      AND outcome.proposal_sha256 IS NOT NULL AND outcome.reason IS NULL
      AND outcome.manifest->>'version_sha256'=$5
      AND outcome.manifest->>'execution_status'='awaiting_isolated_runner'
      AND NOT EXISTS (SELECT FROM ar.restricted_successor_bindings old
        WHERE (old.workspace_id,old.project_id,old.plan_id)=($1,$2,$3))
$$;
"""

_RETAINED_ORIGINAL = """
CREATE OR REPLACE FUNCTION ar.retained_manifest_candidate_matches(w uuid,p uuid,plan uuid,plan_digest text,
    version_digest text,body jsonb)
RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
   SELECT $1=ar.workspace_context() AND pg_has_role(session_user,'ar_evaluator','MEMBER') AND
     (SELECT count(*)=1 AND bool_and(retained.item=$6)
      FROM ar.pending_python_evaluation_intents($1,$2,8) pending
      CROSS JOIN LATERAL jsonb_array_elements(pending.manifests) retained(item)
      WHERE pending.plan_id=$3 AND pending.plan_sha256=$4
        AND retained.item->>'version_sha256'=$5)
$$;
"""
_RETAINED_NEW = _RETAINED_ORIGINAL.replace(
    "AND\n     (SELECT", "AND (\n     (SELECT",
).replace(
    "AND retained.item->>'version_sha256'=$5)\n",
    """AND retained.item->>'version_sha256'=$5)
      OR ((ar.execution_manifest_successor_proof($1,$2,$3,$4,$5)->'manifest')=$6) IS TRUE)
""",
)
_REQUEST_CHECK = "AND ar.retained_manifest_candidate_matches($1,$2,x.plan_id,x.plan_sha256,x.version_sha256,x.manifest);"
_REQUEST_GUARDED = """AND ar.retained_manifest_candidate_matches($1,$2,x.plan_id,x.plan_sha256,x.version_sha256,x.manifest)
         AND coalesce(ar.execution_manifest_successor_proof($1,$2,x.plan_id,x.plan_sha256,x.version_sha256)->'baseline',
                      jsonb_build_array($4,$5,$6))=jsonb_build_array($4,$5,$6);"""
_NEXT_ORIGINAL = "'version_sha256',x.version_sha256,'baseline',jsonb_build_array("
_NEXT_SUCCESSOR = """'version_sha256',x.version_sha256,
           'successor',ar.execution_manifest_successor_proof($1,$2,x.plan_id,x.plan_sha256,x.version_sha256) IS NOT NULL,
           'baseline',jsonb_build_array("""
_REVIEW_ORIGINAL = "'plan_id',outcome.plan_id,'original_comparison_id',outcome.comparison_id,"
_REVIEW_PINNED = """'plan_id',outcome.plan_id,'original_comparison_id',outcome.comparison_id,
        'plan_sha256',(SELECT r.plan_sha256 FROM ar.research_runs r
                       WHERE (r.workspace_id,r.project_id,r.plan_id)=($1,$2,outcome.plan_id)),"""
_CONTROL_SQL = """
CREATE FUNCTION ar.control_retained_successor_manifest(w uuid,p uuid,plan uuid,plan_digest text,
    version_digest text,artifact uuid,baseline_slug text,baseline_revision integer,baseline_digest text)
RETURNS jsonb LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT proof.value->'manifest' FROM ar.execution_manifest_publications publication
    CROSS JOIN LATERAL (
        SELECT ar.execution_manifest_successor_proof($1,$2,$3,$4,$5) AS value
    ) proof
    WHERE $1=ar.workspace_context() AND pg_has_role(session_user,'ar_control','MEMBER')
      AND (publication.workspace_id,publication.project_id,publication.plan_id,publication.artifact_id)
           =($1,$2,$3,$6)
      AND (publication.plan_sha256,publication.version_sha256)=($4,$5)
      AND (publication.baseline_profile,publication.baseline_revision,publication.baseline_contract_sha256)
           =($7,$8,$9)
      AND ar.ready_execution_manifest_artifact($1,$2,$3,$4,$5)=$6
      AND proof.value->'baseline'=jsonb_build_array($7,$8,$9)
      AND proof.value->'manifest'=publication.manifest
$$;
"""


def _owner(signature):
    op.execute(f"""SELECT set_config('role',pg_get_userbyid(proowner),true)
        FROM pg_proc WHERE oid='{signature}'::regprocedure""")


def _rewrite_function(signature, old, new):
    op.execute(f"""
        DO $body$
        DECLARE definition text:=replace(pg_get_functiondef('{signature}'::regprocedure),chr(13)||chr(10),chr(10));
                previous text:=replace($old${old}$old$,chr(13)||chr(10),chr(10));
        BEGIN
            IF (length(definition)-length(replace(definition,previous,'')))<>length(previous)
            THEN RAISE EXCEPTION 'unexpected object registration authorization predecessor'; END IF;
            EXECUTE replace(definition,previous,replace($replacement${new}$replacement$,chr(13)||chr(10),chr(10)));
        END
        $body$;
    """)


def upgrade():
    # 0092 may be owned by the old admin while 0096 objects belong to the
    # migrator. The same migration session that owns both predecessors must
    # select the exact function owner for each replacement.
    op.execute(f"SELECT set_config('{_ROLE_KEY}',current_user,true)")
    _owner(_CONTEXT)
    op.execute(_PROOF_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {_PROOF} FROM PUBLIC")
    op.execute(f"""
      DO $grant$
      DECLARE registrar name;
      BEGIN
        SELECT pg_get_userbyid(proowner) INTO STRICT registrar FROM pg_proc WHERE oid='{_RETAINED}'::regprocedure;
        EXECUTE 'GRANT EXECUTE ON FUNCTION {_PROOF} TO ' || quote_ident(registrar);
      END $grant$;
    """)
    _owner(_REVIEW)
    _rewrite_function(_REVIEW, _REVIEW_ORIGINAL, _REVIEW_PINNED)
    _owner(_RETAINED)
    op.execute(_RETAINED_NEW)
    _rewrite_function(_REQUEST, _REQUEST_CHECK, _REQUEST_GUARDED)
    _rewrite_function(_NEXT, _NEXT_ORIGINAL, _NEXT_SUCCESSOR)
    op.execute(_CONTROL_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {_CONTROL} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_CONTROL} TO ar_control")
    op.execute(f"SELECT set_config('role',current_setting('{_ROLE_KEY}'),true)")


def downgrade():
    op.execute(f"SELECT set_config('{_ROLE_KEY}',current_user,true)")
    _owner(_RETAINED)
    op.execute(f"DROP FUNCTION {_CONTROL}")
    _rewrite_function(_NEXT, _NEXT_SUCCESSOR, _NEXT_ORIGINAL)
    _rewrite_function(_REQUEST, _REQUEST_GUARDED, _REQUEST_CHECK)
    op.execute(_RETAINED_ORIGINAL)
    _owner(_REVIEW)
    _rewrite_function(_REVIEW, _REVIEW_PINNED, _REVIEW_ORIGINAL)
    _owner(_CONTEXT)
    op.execute(f"DROP FUNCTION {_PROOF}")
    op.execute(f"SELECT set_config('role',current_setting('{_ROLE_KEY}'),true)")
