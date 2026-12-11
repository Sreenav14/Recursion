"""Single-use local consent receipt for the six objective interpretation checks."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from ..kernel import Scope, fingerprint
from .pilot_replay_store import OwnerPilotReplayStore


def claim_preview_batch(path: Path, *, scope: Scope, owner: UUID, runtime_sha256: str, now: datetime):
    """Consume the entire batch before any model dispatch, even across restarts."""
    OwnerPilotReplayStore._safe_directory(path.parent.parent)
    OwnerPilotReplayStore._safe_directory(path.parent)
    if OwnerPilotReplayStore._file(path).st_size > 8192:
        raise ValueError("Local interpretation approval is too large.")
    with path.open("rb") as stream:
        grant = json.loads(stream.read(8193))
    if set(grant) != {"id", "workspace_id", "project_id", "owner_id", "runtime_sha256",
                      "approved_at", "expires_at", "objectives"}:
        raise ValueError("Invalid local interpretation approval format.")
    grant_id = UUID(grant["id"])
    approved = datetime.fromisoformat(grant["approved_at"])
    expires = datetime.fromisoformat(grant["expires_at"])
    if (grant_id.version != 4 or approved.utcoffset() is None or expires.utcoffset() is None
            or not approved <= now < expires <= approved + timedelta(minutes=15)
            or (grant["workspace_id"], grant["project_id"], grant["owner_id"], grant["runtime_sha256"])
            != (str(scope.workspace_id), str(scope.project_id), str(owner), runtime_sha256)):
        raise PermissionError("Local interpretation approval expired or does not cover this owner, scope or runtime.")
    objectives = grant["objectives"]
    if (type(objectives) is not list or len(objectives) != 6
            or any(type(item) is not str or not 1 <= len(item) <= 1000 or item != item.strip() for item in objectives)
            or len(set(objectives)) != 6):
        raise ValueError("A local interpretation approval must contain six distinct objective strings.")

    consumed = path.parent / f"objective-preview-consumed-{grant_id}.json"
    # Exclusive creation is the one-use fence. Never remove a consumed marker,
    # including on an exception or an uncertain provider response.
    with consumed.open("x", encoding="utf-8") as stream:
        json.dump({"grant_sha256": fingerprint(grant), "consumed_at": now.astimezone(timezone.utc).isoformat()}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    return grant_id, tuple(objectives), expires
