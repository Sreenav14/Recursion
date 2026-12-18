"""Fail-closed, offline execution boundary for the disposable UI fixture.

This fixture may exercise the UI and scoped database, not workers, provider
billing, sandbox execution, durable checkpoints or external acquisition.
Verifying a disposable container identity alone is not native authorization.
"""
from .disposable_ui_identity import bind_ready_fixture


def bind_ui_only_fixture(*, item, image_details, facts, expected_system_identifier,
                         container_id, nonce, port, execution_config):
    """Validate an explicit UI-only config map and then verify its database identity.

    This does not accept an inherited environment or establish runtime readiness.
    Returns the shared verified scratch binding from trusted observations.
    external_network=False disables application actions, not Docker bridge egress.
    """
    if (type(execution_config) is not dict
            or set(execution_config) != {
                "model_mode", "native_runtime_home", "worker_roles", "checkpoint_mode", "external_network",
            }
            or execution_config["model_mode"] != "offline"
            or execution_config["native_runtime_home"] is not None
            or type(execution_config["worker_roles"]) is not tuple or execution_config["worker_roles"]
            or execution_config["checkpoint_mode"] != "disabled"
            or execution_config["external_network"] is not False):
        raise PermissionError("The disposable UI fixture cannot enable execution or external services.")
    return bind_ready_fixture(item=item, image_details=image_details, facts=facts,
                              expected_system_identifier=expected_system_identifier,
                              container_id=container_id, nonce=nonce, port=port)
