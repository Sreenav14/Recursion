"""Claim only the exact approved Python runtime requested by an object worker."""

from alembic import op

revision = "0094_python_runtime_claims"
down_revision = "0093_python_evaluation_intents"
branch_labels = None
depends_on = None


def upgrade():
    # Keep the legacy claim function unchanged; catalog dispatch must opt into
    # this exact-image path so another queued image cannot be leased by mistake.
    op.execute("""
        CREATE FUNCTION ar.claim_object_research_for_image(w uuid,p uuid,claimant text,seconds integer,
                                                           evaluating boolean,expected_image_ref text)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
        DECLARE selected record; child jsonb; claimed jsonb;
        BEGIN
            IF w IS NULL OR p IS NULL OR w IS DISTINCT FROM ar.workspace_context()
                OR claimant IS NULL OR length(btrim(claimant)) NOT BETWEEN 1 AND 128
                OR seconds IS NULL OR seconds NOT BETWEEN 1 AND 600 OR evaluating IS NULL
                OR NOT pg_has_role(session_user,(CASE WHEN evaluating THEN 'ar_evaluator' ELSE 'ar_execution' END)::name,'MEMBER')
                OR expected_image_ref IS NULL OR length(expected_image_ref) NOT BETWEEN 1 AND 240
                OR (SELECT count(*) FROM ar.resolve_runtime_catalog(w,p,expected_image_ref) runtime
                    WHERE runtime.manifest->>'adapter'='research-python-v2'
                        AND runtime.manifest->>'language'='python' AND runtime.manifest->>'platform'='linux/amd64'
                        AND runtime.manifest->'capabilities' ? 'run')<>1
            THEN RETURN NULL; END IF;

            SELECT j.id,j.fencing_token+1 AS fence,ph.plan_id,ph.comparison_id,ph.deadline,b.plan_sha256,
                b.execution_profile,b.runtime_version,b.image_digest,b.baseline_version,b.candidate_version,b.input_sha256,
                n.candidate_profile AS profile,n.candidate_revision AS profile_revision,
                n.candidate_contract_sha256 AS profile_contract_sha256,n.environment,
                n.environment->>'environment_sha256' AS environment_sha256,
                n.environment->'datasets'->0->>'dataset_id' AS dataset_id,
                n.environment->'datasets'->0->>'version_id' AS dataset_version_id,
                n.environment->'datasets'->0->>'schema_sha256' AS input_schema_sha256,
                approve_baseline.payload AS baseline_profile,approve_candidate.payload AS candidate_profile,
                n.feature_object,
                ar.object_research_attempt_id(ph.comparison_id,w,p,ph.plan_id,'baseline') AS baseline_attempt_id,
                ar.object_research_attempt_id(ph.comparison_id,w,p,ph.plan_id,'candidate') AS candidate_attempt_id,
                coalesce(
                    (SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                        WHERE m->>'version_sha256'=b.baseline_version LIMIT 1),
                    ar.external_object_baseline_manifest(w,p,r.plan_id,b.baseline_version,n.baseline_contract_sha256)
                ) AS baseline,
                (SELECT m FROM jsonb_array_elements(r.investigation_evidence->'experimental_workspaces') m
                    WHERE m->>'version_sha256'=b.candidate_version LIMIT 1) AS candidate,
                CASE WHEN evaluating THEN n.metric END AS metric,
                CASE WHEN evaluating THEN n.k END AS k,
                CASE WHEN evaluating THEN n.case_object END AS case_object,
                CASE WHEN evaluating THEN n.development_split_id END AS development_split_id,
                CASE WHEN evaluating THEN n.samples END AS samples,
                CASE WHEN evaluating THEN b.evaluation_sha256 END AS protected_cohort_sha256,
                CASE WHEN evaluating THEN receipt.pair END AS pair,
                CASE WHEN evaluating THEN receipt.baseline_receipt_sha256 END AS baseline_receipt_sha256,
                CASE WHEN evaluating THEN receipt.candidate_receipt_sha256 END AS candidate_receipt_sha256,
                approve_baseline.payload->'max_seconds' AS max_seconds,
                approve_baseline.payload->'max_memory_mib' AS max_memory_mib,
                approve_baseline.payload->'max_disk_mib' AS max_disk_mib,
                approve_baseline.payload->'max_cpus' AS max_cpus,
                approve_baseline.payload->'max_output_bytes' AS max_output_bytes
            INTO selected
            FROM ar.restricted_execution_phases ph
            JOIN ar.research_runs r ON (r.workspace_id,r.project_id,r.plan_id)=(ph.workspace_id,ph.project_id,ph.plan_id)
            JOIN ar.restricted_execution_bindings b
                ON (b.workspace_id,b.project_id,b.plan_id,b.id)=(ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
            JOIN ar.object_research_bindings n
                ON (n.workspace_id,n.project_id,n.plan_id,n.comparison_id)
                    =(ph.workspace_id,ph.project_id,ph.plan_id,ph.comparison_id)
            CROSS JOIN LATERAL (SELECT ar.approved_runner_profile(w,p,n.baseline_profile,n.baseline_revision) AS payload)
                approve_baseline
            CROSS JOIN LATERAL (SELECT ar.approved_runner_profile(w,p,n.candidate_profile,n.candidate_revision) AS payload)
                approve_candidate
            LEFT JOIN ar.restricted_execution_receipts receipt
                ON (receipt.workspace_id,receipt.project_id,receipt.execution_job_id)
                    =(ph.workspace_id,ph.project_id,ph.execution_job_id)
            JOIN ar.jobs j ON (j.workspace_id,j.project_id,j.id)
                =(ph.workspace_id,ph.project_id,CASE WHEN evaluating THEN receipt.evaluation_job_id ELSE ph.execution_job_id END)
            WHERE (ph.workspace_id,ph.project_id)=(w,p) AND b.execution_profile='research-python-v2'
                AND n.environment->>'image_ref'=expected_image_ref
                AND b.image_digest=split_part(expected_image_ref,'@',2)
                AND j.status='queued' AND j.attempt_count<j.max_attempts AND j.run_after<=clock_timestamp()
                AND j.job_type=CASE WHEN evaluating THEN 'restricted_candidate_evaluate' ELSE 'restricted_candidate_execute' END
                AND ar.restricted_transport_active(w,p,ph.plan_id,ph.comparison_id)
                AND approve_baseline.payload->>'contract_sha256'=n.baseline_contract_sha256
                AND approve_candidate.payload->>'contract_sha256'=n.candidate_contract_sha256
            ORDER BY j.created_at,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED;
            IF NOT FOUND THEN RETURN NULL; END IF;
            UPDATE ar.jobs SET status='running',lease_owner=claimant,
                lease_until=least(selected.deadline,clock_timestamp()+make_interval(secs=>seconds)),
                fencing_token=selected.fence,attempt_count=attempt_count+1,updated_at=clock_timestamp()
            WHERE (workspace_id,project_id,id)=(w,p,selected.id);
            claimed:=to_jsonb(selected);
            IF claimed->'candidate' = 'null'::jsonb THEN
                SELECT o.manifest INTO child FROM ar.restricted_successor_bindings s
                JOIN ar.object_model_revision_outcomes o USING(workspace_id,project_id,plan_id)
                JOIN ar.restricted_execution_bindings b ON (b.workspace_id,b.project_id,b.plan_id,b.id)
                    =(s.workspace_id,s.project_id,s.plan_id,s.next_comparison_id)
                WHERE (s.workspace_id,s.project_id,s.plan_id,s.next_comparison_id) =
                      (w,p,(claimed->>'plan_id')::uuid,(claimed->>'comparison_id')::uuid)
                    AND b.execution_profile='research-python-v2' AND o.manifest->>'version_sha256'=b.candidate_version
                    AND o.manifest->>'parent_sha256' IS NOT NULL;
                IF child IS NULL THEN RAISE EXCEPTION 'exact object successor manifest missing'; END IF;
                claimed:=jsonb_set(claimed,'{candidate}',child);
            END IF;
            IF evaluating THEN RETURN claimed; END IF;
            RETURN claimed-ARRAY['metric','k','case_object','development_split_id','samples',
                'protected_cohort_sha256','pair','baseline_receipt_sha256','candidate_receipt_sha256'];
        END;
        $$;
        REVOKE ALL ON FUNCTION ar.claim_object_research_for_image(uuid,uuid,text,integer,boolean,text) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION ar.claim_object_research_for_image(uuid,uuid,text,integer,boolean,text)
            TO ar_execution,ar_evaluator;
    """)


def downgrade():
    op.execute("DROP FUNCTION ar.claim_object_research_for_image(uuid,uuid,text,integer,boolean,text)")
