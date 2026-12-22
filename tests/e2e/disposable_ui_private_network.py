"""Read-only checks for the one privately networked disposable UI rehearsal."""
import re

from .disposable_object_boundary import LABEL


def validate_private_network(item, *, network_id, nonce, container_id=None):
    """Match a trusted Docker inspect record and exact expected endpoint set."""
    if (type(item) is not dict or not isinstance(network_id, str)
            or not re.fullmatch(r"[0-9a-f]{64}", network_id)
            or not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{32}", nonce)
            or (container_id is not None and (not isinstance(container_id, str)
                or not re.fullmatch(r"[0-9a-f]{64}", container_id)))):
        raise PermissionError("Invalid disposable network identity.")
    peers, labels = item.get("Containers"), item.get("Labels")
    expected = set() if container_id is None else {container_id}
    if (item.get("Id") != network_id or item.get("Name") != f"recursion-a6-net-{nonce}"
            or item.get("Driver") != "bridge" or item.get("Scope") != "local"
            or item.get("Internal") is not True or item.get("Ingress") is not False
            or item.get("EnableIPv6") is not False or type(labels) is not dict or labels != {LABEL: nonce}
            or type(peers) is not dict or set(peers) != expected):
        raise PermissionError("Disposable network does not match the isolated rehearsal.")
    return item["Name"]
