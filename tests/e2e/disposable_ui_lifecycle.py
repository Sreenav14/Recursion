"""Identity check for cleaning up an already-exited disposable UI QA container.

The caller must own the exact full ID returned at creation in the current
authorized lifecycle. This module only validates one trusted inspect record;
it does not discover, stop, or remove resources.
"""
import re

from .disposable_object_boundary import LABEL


def require_exited_fixture(item, *, created_id, nonce, image_id):
    if (type(item) is not dict
            or not isinstance(created_id, str) or not re.fullmatch(r"[0-9a-f]{64}", created_id)
            or not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{32}", nonce)
            or not isinstance(image_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id)):
        raise PermissionError("Cannot identify exited disposable fixture.")
    config, state = item.get("Config"), item.get("State")
    labels = config.get("Labels") if isinstance(config, dict) else None
    if (type(state) is not dict or state.get("Running") is not False
            or state.get("Status") not in ("created", "exited", "dead")
            or type(labels) is not dict or labels.get(LABEL) != nonce
            or any(isinstance(key, str) and key.startswith("com.docker.compose.") for key in labels)
            or item.get("Id") != created_id or item.get("Name") != f"/recursion-a6-{nonce}"
            or item.get("Image") != image_id):
        raise PermissionError("Cannot identify exited disposable fixture.")
    return created_id
