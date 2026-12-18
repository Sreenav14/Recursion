"""Offline statements for a single synthetic draft in a verified disposable UI fixture.

No connection or execution helper: the QA integration lead owns fresh-target
attestation, authorization, and an atomic transaction. Never use on a live DB.
"""
from dataclasses import dataclass
import json
from uuid import NAMESPACE_URL, UUID, uuid5

from research.kernel import Scope
from research.kernel.fingerprint import fingerprint
from research.kernel.research_contracts import ResearchIntake, ResearchPlan

from .disposable_ui_app import _SUBJECT, _validate_binding


@dataclass(frozen=True, slots=True)
class DisposableUiSeed:
    issuer: str
    subject: str
    scope: Scope
    plan_id: UUID
    statements: tuple[tuple[str, tuple], ...]


def build_disposable_ui_seed(binding) -> DisposableUiSeed:
    """Prepare fixed, parameterized inserts only; collisions should fail."""
    _validate_binding(binding)
    issuer = f"recursion-disposable-ui:{binding.nonce}"

    def identifier(kind: str) -> UUID:
        return uuid5(NAMESPACE_URL, f"{issuer}/{kind}")

    actor, workspace, project, plan_id = map(identifier, ("viewer", "workspace", "project", "draft"))
    scope = Scope.parse(workspace, project)
    body = ResearchIntake(objective="Compare two ways to organize a synthetic research notebook.")
    request = body.model_dump(mode="json", exclude_defaults=True) | {
        "objective": body.objective,
        "domain": body.domain,
        "snapshot_id": None,
    }
    # Match the ordinary unresolved starter draft and persistence envelope.
    plan_data = request | {
        "id": str(plan_id),
        "revision": 1,
        "requested_domain": "auto",
        "title": "Objective review",
        "scope": [],
        "findings": [],
        "hypothesis": None,
        "objective_review_pending": True,
        "state": "needs_input",
        "next_action": "Complete objective interpretation before preparing research.",
    }
    plan_sha = fingerprint({"scope": scope.model_dump(mode="json"), "plan": plan_data, "manifest": None})
    plan_data = plan_data | {"plan_sha256": plan_sha}
    ResearchPlan.model_validate_json(json.dumps(plan_data))
    return DisposableUiSeed(issuer, _SUBJECT, scope, plan_id, (
        ("INSERT INTO ar.users (id, issuer, subject, display_name) VALUES (%s, %s, %s, %s)",
         (actor, issuer, _SUBJECT, "Synthetic QA Viewer")),
        ("INSERT INTO ar.workspaces (id, name, status) VALUES (%s, %s, %s)",
         (workspace, "Synthetic UI QA", "active")),
        ("INSERT INTO ar.memberships (workspace_id, user_id, role) VALUES (%s, %s, %s)",
         (workspace, actor, "viewer")),
        ("INSERT INTO ar.projects (workspace_id, id, name, status) VALUES (%s, %s, %s, %s)",
         (workspace, project, "Synthetic Research Notebook", "active")),
        ("INSERT INTO ar.research_intakes "
         "(workspace_id, project_id, id, created_by, request_sha256, plan_sha256, plan) "
         "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)",
         (workspace, project, plan_id, actor, fingerprint(request), plan_sha, json.dumps(plan_data))),
    ))
