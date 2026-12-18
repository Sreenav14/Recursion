"""Pure least-privilege MinIO policy plans for the existing storage bootstrap."""

from ..kernel import Scope
from .primary_profile import REGULAR_WORKSPACE


def python_project_storage_policies(scope, *, manifest_exchange=False, development_import=False, explicit=False, reference_staging=False):
    """Per-project grants only; building a policy does not provision or enroll anything."""
    if type(scope) is not Scope or not scope.workspace_id.int or not scope.project_id.int:
        raise PermissionError("Storage policy planning requires an exact authorized regular project")
    prefix = f"{scope.workspace_id}/{scope.project_id}"
    features = f"arn:aws:s3:::ar-sources/research-features/{prefix}/*"
    predictions = f"arn:aws:s3:::ar-artifacts/research-results/{prefix}/*/predictions/*"
    models = f"arn:aws:s3:::ar-artifacts/research-results/{prefix}/*/models/*"
    cases = f"arn:aws:s3:::ar-benchmarks/research-development-cases/{prefix}/*"

    def allow(actions, *resources):
        return {"Effect": "Allow", "Action": list(actions), "Resource": list(resources)}

    def policy(*statements):
        return {"Version": "2012-10-17", "Statement": list(statements)}

    policies = {
        "runner": policy(allow(("s3:GetObjectVersion",), features),
                         allow(("s3:PutObject", "s3:GetObject", "s3:GetObjectVersion"), predictions, models)),
        "prediction": policy(allow(("s3:GetObjectVersion",), predictions)),
        "cases": policy(allow(("s3:GetObjectVersion",), cases)),
    }

    if development_import:
        writes = ("s3:PutObject", "s3:GetObject", "s3:GetObjectVersion")
        policies.update({"feature-import": policy(allow(writes, features)),
                         "case-import": policy(allow(writes, cases))})

    if str(scope.workspace_id) != REGULAR_WORKSPACE and not explicit:
        if not development_import or manifest_exchange:
            raise PermissionError("Only numeric import policies are available for this workspace")
        return {role: policies[role] for role in ("feature-import", "case-import")}

    if manifest_exchange:
        manifests = f"arn:aws:s3:::ar-artifacts/{prefix}/execution-manifests/*"
        policies.update({
            "manifest-writer": policy(allow(("s3:PutObject", "s3:GetObject", "s3:GetObjectVersion"), manifests)),
            "manifest-reader": policy(allow(("s3:GetObjectVersion",), manifests)),
        })
    if explicit:
        baselines = f"arn:aws:s3:::ar-artifacts/{prefix}/execution-manifests/*/baseline-v1/*"
        policies.update({
            "review-feature": policy(allow(("s3:GetObjectVersion",), features)),
            "baseline-writer": policy(allow(("s3:PutObject", "s3:GetObject", "s3:GetObjectVersion"), baselines)),
        })
    if reference_staging:
        if not explicit:
            raise PermissionError("Reference staging needs an explicit project")
        staged = f"arn:aws:s3:::ar-artifacts/{prefix}/reference-workspaces/" + "?" * 64
        policies.update({
            "reference-stage-writer": policy(allow(("s3:PutObject",), staged)),
            "reference-stage-reader": policy(allow(("s3:GetObjectVersion",), staged)),
        })
    return policies
