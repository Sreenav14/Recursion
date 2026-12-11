"""Evaluator-only enrollment for the registered integer decision contract."""

from hashlib import sha256
from uuid import uuid5

from psycopg.types.json import Jsonb

from ..experiments.microsandbox_local import _IMAGE_DIGEST, _VERSION
from ..experiments.restricted_decision import compile_guest_decision, decision_packet, restricted_workspace_source
from ..orchestration.objective_completeness import execution_pair_has_complete_structure
from ..orchestration.restricted_admission import restricted_workspace_versions
from ..persistence.restricted_transport import cohort_digest
from .registered_decision_contract import LAB_WORKSPACE_ID, baseline_manifest, development_cohort, public_descriptor

CONTRACT_ID = "synthetic-queue-priority-v1"
PROFILE = "integer-decision-v1"


def _comparison(evidence, *, baseline, feature_names):
    if not isinstance(evidence, dict) or evidence.get("execution_status") != "blocked":
        return None
    manifests = evidence.get("experimental_workspaces")
    if not isinstance(manifests, list) or not all(isinstance(manifest, dict) for manifest in manifests):
        return None
    baseline_version = baseline["version_sha256"]
    eligible = restricted_workspace_versions(evidence, feature_names)
    if baseline_version not in eligible:
        return None
    by_version = {manifest.get("version_sha256"): manifest for manifest in manifests
                  if isinstance(manifest.get("version_sha256"), str)}
    approved_source = restricted_workspace_source(baseline, expected_version=baseline_version)
    approved_program = compile_guest_decision(approved_source, feature_names)
    for version in eligible:
        if version == baseline_version or not execution_pair_has_complete_structure(evidence, (baseline_version, version)):
            continue
        source = restricted_workspace_source(by_version[version], expected_version=version)
        if compile_guest_decision(source, feature_names) != approved_program:
            return version
    return None


def bind_initial_registered_comparison(transport, *, image_digest=_IMAGE_DIGEST) -> bool:
    """Bind one approved run; the evaluator transaction keeps cohort publication atomic."""
    if image_digest != _IMAGE_DIGEST or str(transport.scope.workspace_id) != LAB_WORKSPACE_ID:
        return False
    descriptor, baseline = public_descriptor(), baseline_manifest()
    names, rows, labels = development_cohort()
    if (descriptor.get("id") != CONTRACT_ID or descriptor.get("profile") != PROFILE
            or descriptor.get("feature_names") != list(names)
            or descriptor.get("baseline_version_sha256") != baseline.get("version_sha256")
            or type(labels) is not list or not rows or len(labels) != len(rows)
            or any(type(label) is not bool for label in labels)):
        return False
    input_hash = sha256(decision_packet(tuple(names), rows)).hexdigest()
    if input_hash != descriptor.get("dataset_sha256"):
        return False
    evaluation_hash = cohort_digest(names, input_hash, labels)
    scope = (transport.scope.workspace_id, transport.scope.project_id)
    with transport._transaction(evaluating=True) as cursor:
        cursor.execute("SELECT to_regprocedure('ar.next_registered_restricted_comparisons(uuid,uuid,jsonb)') IS NOT NULL")
        present = cursor.fetchone()
        if not present or not present[0]:
            return False
        cursor.execute("SELECT * FROM ar.next_registered_restricted_comparisons(%s,%s,%s)", (*scope, Jsonb(descriptor)))
        for plan_id, plan_hash, evidence, max_seconds in cursor.fetchall():
            candidate_version = _comparison(evidence, baseline=baseline, feature_names=tuple(names))
            if candidate_version is None or type(max_seconds) is not int or not 10 <= max_seconds <= 600:
                continue
            comparison_id = uuid5(plan_id, CONTRACT_ID)
            cursor.execute("""
                INSERT INTO ar.restricted_execution_bindings (
                    workspace_id,project_id,plan_id,id,plan_sha256,baseline_version,candidate_version,feature_names,
                    input_sha256,evaluation_sha256,runtime_version,image_digest,max_seconds,execution_profile
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """, (*scope, plan_id, comparison_id, plan_hash, baseline["version_sha256"], candidate_version,
                      list(names), input_hash, evaluation_hash, _VERSION, image_digest, max_seconds, PROFILE))
            cursor.execute("""
                INSERT INTO ar.restricted_cohorts (workspace_id,project_id,plan_id,comparison_id,rows,labels)
                VALUES (%s,%s,%s,%s,%s,%s)
                """, (*scope, plan_id, comparison_id, Jsonb(rows), Jsonb(labels)))
            return True
    return False
