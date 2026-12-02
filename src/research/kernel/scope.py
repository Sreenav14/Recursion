"""One scope type for the whole codebase: a UUID workspace + project.

Replaces knowledge's string-id Scope and the ad-hoc (workspace, project)
pairs elsewhere. Frozen and hashable, so a Scope can key dictionaries —
scope stays part of every storage key and query, never a post-filter.
"""

from uuid import UUID

from .contracts import Contract


class Scope(Contract):
    workspace_id: UUID
    project_id: UUID

    @classmethod
    def parse(cls, workspace_id: str | UUID, project_id: str | UUID) -> "Scope":
        """Build a Scope from raw ids (e.g. URL path parameters),
        validating that each is a well-formed UUID."""
        return cls(
            workspace_id=workspace_id if isinstance(workspace_id, UUID) else UUID(str(workspace_id)),
            project_id=project_id if isinstance(project_id, UUID) else UUID(str(project_id)),
        )
