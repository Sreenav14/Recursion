"""Trusted-launcher enrollment for project-local MinIO storage roles.

This module contains no MinIO admin connector, and is never a project or API
endpoint. An existing trusted launcher must supply the enrollment operation.
That operation owns IAM reconciliation and atomic protected delivery to the
existing worker identities; control is told only whether enrollment is ready.
"""
from dataclasses import dataclass
from itertools import islice
from typing import Literal

from ..kernel import Scope
from .python_commissioning import plan_regular_python_enrollment
from .python_project_storage import python_project_storage_policies


Role = Literal["runner", "prediction", "cases", "manifest-reader", "manifest-writer", "feature-import", "case-import",
               "baseline-writer", "review-feature", "reference-stage-writer", "reference-stage-reader"]
Recipient = Literal["execution", "independent_evaluator", "research", "owner", "api"]
MAX_PROJECTS_PER_PASS = 4


@dataclass(frozen=True, slots=True)
class MinioProjectGrant:
    role: Role
    recipient: Recipient
    statements: tuple[tuple[tuple[str, ...], str], ...]

    def policy(self):
        return {"Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Action": list(actions), "Resource": [resource]}
            for actions, resource in self.statements
        ]}


def python_project_grants(scope: Scope, *, manifest_exchange=False, development_import=False,
                          explicit=False, reference_staging=False) -> tuple[MinioProjectGrant, ...]:
    """Three disjoint identities, with no list/delete/admin or holdout access."""
    policies = python_project_storage_policies(scope, manifest_exchange=manifest_exchange,
                                              development_import=development_import, explicit=explicit, reference_staging=reference_staging)
    recipients = (("runner", "execution"), ("prediction", "independent_evaluator"),
                  ("cases", "independent_evaluator"))
    if manifest_exchange:
        recipients += (("manifest-writer", "independent_evaluator"), ("manifest-reader", "research"))
    if development_import:
        recipients += (("feature-import", "independent_evaluator"), ("case-import", "independent_evaluator"))
    if explicit:
        recipients += (("baseline-writer", "owner"), ("review-feature", "api"))
    if reference_staging:
        recipients += (("reference-stage-writer", "api"), ("reference-stage-reader", "api"))
    return tuple(MinioProjectGrant(role, recipient, tuple(
        (tuple(statement["Action"]), resource)
        for statement in policies[role]["Statement"] for resource in statement["Resource"]
    )) for role, recipient in recipients if role in policies)


def enroll_regular_python_projects(connect, environ, *, dsn, enroll=None) -> tuple[Scope, ...]:
    """Commission at most four active, new primary projects on one launcher tick.

    enroll(scope, grants) is the TRUSTED launcher adapter, not a user or model
    callback. It must serialize enrollment, recheck the scope against the
    currently active project and the total 32-project cap, and reconcile
    exactly three separate IAM identities. It must atomically deliver
    runner-only keys to execution and the two separate reader keys to the
    evaluator, and only return True when both can observe the same protected
    enrollment generation. The callback cannot return keys, dataset approvals,
    case references or credential handles. If absent, no discovery is attempted.
    """
    if (environ.get("RECURSION_ENABLE_AUTOMATIC_PYTHON_ENROLLMENT") != "1" or
            environ.get("RECURSION_ENABLE_PHASE1_PYTHON") != "1" or
            environ.get("RECURSION_ENABLE_PROMOTED_REGULAR_PYTHON") != "1" or enroll is None):
        return ()
    if not callable(connect) or not callable(enroll):
        raise TypeError("Expected the primary discovery connector and trusted launcher enrollment adapter")

    ready = []
    scopes = plan_regular_python_enrollment(connect, environ, dsn=dsn)
    for scope in islice(scopes, MAX_PROJECTS_PER_PASS):
        grants = python_project_grants(scope)
        try:
            confirmed = enroll(scope, grants)
        except Exception:
            # Never relay backend exceptions: they may contain credential-bearing
            # vendor command metadata. Unknown delivery requires reconciliation.
            continue
        if confirmed is True:
            ready.append(scope)
    return tuple(ready)
