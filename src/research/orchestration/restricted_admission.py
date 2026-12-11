"""Read-only eligibility for the restricted objective execution profile."""

from collections import Counter

from ..experiments.restricted_decision import compile_guest_decision, restricted_workspace_source


def restricted_workspace_versions(study, feature_names):
    """Find unique, version-pinned workspaces that the restricted runner can parse.

    Eligibility is not admission. The worker/evaluator registration, approval and
    capacity checks still have to succeed before work can be queued.
    """
    manifests = study.get("experimental_workspaces")
    if not isinstance(manifests, list) or not feature_names:
        return ()
    candidates = [
        (manifest["version_sha256"], manifest)
        for manifest in manifests
        if isinstance(manifest, dict) and isinstance(manifest.get("version_sha256"), str)
    ]
    counts = Counter(version for version, _ in candidates)
    eligible = []
    for version, manifest in candidates:
        if counts[version] != 1:
            continue
        try:
            source = restricted_workspace_source(manifest, expected_version=version)
            compile_guest_decision(source, feature_names)
        except (TypeError, ValueError):
            continue
        eligible.append(version)
    return tuple(eligible)
