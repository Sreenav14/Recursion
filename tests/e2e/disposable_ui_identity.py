"""Pure admission guards for a disposable UI QA PostgreSQL host binding.

Provisioning and read-only identity gathering are caller responsibilities.
The IPv4 loopback publication limits host-side ingress only. Docker bridge
can still permit outbound traffic; this is not an egress policy. No-paid and
no-external-operation guarantees come from the separate test app route and
worker restrictions. A future runtime must independently enforce its network
scope. The existing no-network SQL rehearsal keeps its stricter guard.
"""
from dataclasses import dataclass
import json
import re

from .disposable_object_boundary import APPROVED_REPO, DATABASE, HEAD, _validate_container_identity
from .disposable_ui_private_network import validate_private_network


# Include the primary/rehearsal listeners and app defaults even when stopped.
_PROTECTED_PORTS = frozenset({5432, 15432, 25432, 54293, 18000, 5175, 19000, 19200})


def validate_requested_port(port, occupied_ports):
    """Check caller-measured occupancy before binding a dedicated high port."""
    if (type(port) is not int or not 49152 <= port <= 65535
            or port in _PROTECTED_PORTS or port in occupied_ports):
        raise PermissionError("Expected one unused disposable high loopback port.")
    return port


def validate_ui_ports(*, database, api, web, occupied_ports):
    """Pre-bind check only; callers still need exact post-bind listeners."""
    ports = tuple(validate_requested_port(port, occupied_ports) for port in (database, api, web))
    if len(set(ports)) != len(ports):
        raise PermissionError("Disposable database, API and web require distinct ports.")
    return ports


def cached_config_image_id(details):
    """Accept only direct image-inspect metadata for the approved cached alias."""
    try:
        image_id, aliases = details.split("|", 1)
        aliases = json.loads(aliases)
    except (AttributeError, TypeError, ValueError):
        raise PermissionError("Cannot verify cached disposable image metadata.") from None
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id) or type(aliases) is not list or APPROVED_REPO not in aliases:
        raise PermissionError("Cached image does not match the approved digest.")
    return image_id


def validate_ui_target(item, *, container_id, nonce, image_id, port, private_network=None, network_id=None):
    """Require one IPv4 host-side loopback mapping, not an egress guarantee."""
    validate_requested_port(port, ())
    if type(item) is not dict or not isinstance(image_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise PermissionError("Cannot verify disposable container.")
    host, network = item.get("HostConfig"), item.get("NetworkSettings")
    if type(host) is not dict or type(network) is not dict:
        raise PermissionError("Cannot verify disposable network binding.")
    config = item.get("Config")
    if type(config) is not dict:
        raise PermissionError("Cannot verify disposable PostgreSQL configuration.")
    env = config.get("Env", [])
    if type(env) is not list or any(type(entry) is not str for entry in env):
        raise PermissionError("Cannot verify disposable data directory.")
    pgdata = [entry for entry in env if entry.partition("=")[0] == "PGDATA"]
    if pgdata and pgdata != ["PGDATA=/var/lib/postgresql/data"]:
        raise PermissionError("Disposable PostgreSQL data must remain on tmpfs.")
    labels = config.get("Labels") or {}
    networks = network.get("Networks")
    if (type(labels) is not dict or any(key.startswith("com.docker.compose.") for key in labels)
            or type(networks) is not dict or host.get("Binds") or host.get("VolumesFrom")):
        raise PermissionError("Existing launch profiles or host mounts cannot be used for UI QA.")
    expected = {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(port)}]}
    isolated = private_network is not None or network_id is not None
    network_name = (validate_private_network(private_network, network_id=network_id, nonce=nonce,
                                             container_id=container_id) if isolated else "bridge")
    endpoint = networks.get(network_name)
    mismatches = tuple(code for code, mismatch in (
        ("host_network_mode", host.get("NetworkMode") not in
         ((network_name, network_id) if isolated else ("bridge",))),
        ("endpoint_network_identity", isolated and (type(endpoint) is not dict
                                                     or endpoint.get("NetworkID") != network_id)),
        ("configured_port_binding", host.get("PortBindings") != expected),
        ("effective_port_binding", network.get("Ports") != expected),
        ("attached_network_set", set(networks) != {network_name}),
        ("publish_all_ports", bool(host.get("PublishAllPorts"))),
    ) if mismatch)
    if mismatches:
        raise PermissionError("Expected only the exact disposable loopback binding: " + ", ".join(mismatches))

    try:
        _validate_container_identity(item, container_id=container_id, nonce=nonce, image_id=image_id)
    except (AttributeError, TypeError, ValueError):
        raise PermissionError("Cannot verify disposable container identity.") from None


def validate_fixture_schema(facts, *, expected_system_identifier):
    """Match a separately captured scratch cluster ID before considering schema."""
    def sane_cluster_id(value):
        return (isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value)
                and int(value) < 2**64)

    if (type(facts) is not dict or not sane_cluster_id(expected_system_identifier)
            or facts.get("system_identifier") != expected_system_identifier
            or facts.get("database") != DATABASE or type(facts.get("server_version_num")) is not int
            or not 170000 <= facts["server_version_num"] < 180000):
        raise PermissionError("Connected database does not match the exact PostgreSQL 17 fixture.")
    if (facts.get("has_app_schema") is False and facts.get("has_migration_schema") is False
            and facts.get("head") is None and facts.get("runtime_owner") is None):
        return "empty"
    if (facts.get("has_app_schema") is True and facts.get("has_migration_schema") is True
            and facts.get("head") == HEAD and facts.get("runtime_owner") == "recursion_migrator"
            and facts.get("owner_superuser") is False and facts.get("owner_bypass_rls") is False):
        return "ready"
    raise PermissionError("Expected empty fixture or exact restricted 0113 ownership.")

@dataclass(frozen=True, slots=True)
class VerifiedScratchBinding:
    """Non-secret snapshot of trusted, caller-gathered QA observations."""

    container_id: str
    nonce: str
    image_id: str
    port: int
    database: str
    system_identifier: str
    schema: str
    runtime_owner: str


def bind_ready_fixture(*, item, image_details, facts, expected_system_identifier, container_id, nonce, port,
                       private_network=None, network_id=None):
    """Join trusted observations, never request bodies, CLI JSON, or DSNs."""
    image_id = cached_config_image_id(image_details)
    validate_ui_target(item, container_id=container_id, nonce=nonce, image_id=image_id, port=port,
                       private_network=private_network, network_id=network_id)
    if validate_fixture_schema(facts, expected_system_identifier=expected_system_identifier) != "ready":
        raise PermissionError("UI binding requires a migrated and verified disposable database.")
    return VerifiedScratchBinding(
        container_id, nonce, image_id, port, DATABASE, expected_system_identifier, HEAD, "recursion_migrator",
    )
