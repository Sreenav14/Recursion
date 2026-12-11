"""Run only the fixed, trusted fixture for the native Windows feasibility trial."""

import asyncio
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from microsandbox import Image, Network, Sandbox


ALPINE = "docker.io/library/alpine@sha256:85f2b723e106c34644cd5851d7e81ee87da98ac54672b29947c052a45d31dc2f"
SERVICE_PORTS = (5175, 18000, 15432, 19200, 19000)


async def create_guest(name, *, max_duration=50):
    return await asyncio.wait_for(Sandbox.create(
        name, image=Image.oci(ALPINE, upper_size_mib=128),
        cpus=1, max_cpus=1, memory=256, max_memory=256, nested_virt=False,
        network=Network.none(), ephemeral=True, max_duration=max_duration,
    ), timeout=35)


async def fixture():
    trial_home = Path(os.environ["MSB_HOME"])
    nonce = uuid4().hex
    with TemporaryDirectory(dir=trial_home, prefix="fixture-") as directory:
        host_canary = Path(directory) / f"host-{nonce}.txt"
        host_canary.write_text(nonce, encoding="ascii")
        previous = os.environ.get("RECURSION_TRIAL_HOST_CANARY")
        os.environ["RECURSION_TRIAL_HOST_CANARY"] = nonce
        try:
            return await run_guest_checks(host_canary, nonce)
        finally:
            if previous is None:
                os.environ.pop("RECURSION_TRIAL_HOST_CANARY", None)
            else:
                os.environ["RECURSION_TRIAL_HOST_CANARY"] = previous


async def run_guest_checks(host_canary, nonce):
    results = {}
    started = perf_counter()
    guest = await create_guest(f"recursion-trial-{nonce}")
    results["boot_seconds"] = round(perf_counter() - started, 3)
    async with guest:
        receipt = await guest.exec("/bin/sh", ["-c", (
            'uname -srm; printf "online_cpu="; getconf _NPROCESSORS_ONLN 2>/dev/null || grep -c "^processor" /proc/cpuinfo; '
            'head -n 1 /proc/meminfo; df -k /; printf "interfaces="; ls /sys/class/net; test -z "${RECURSION_TRIAL_HOST_CANARY+x}"'
        )], timeout=4)
        assert receipt.exit_code == 0 and receipt.stdout_text.startswith("Linux")
        results["guest_probe"] = receipt.stdout_text
        result = await guest.exec("/bin/sh", ["-c", (
            'test ! -e /mnt/c && test ! -e /var/run/docker.sock && '
            'test ! -e /run/host && test ! -e /mnt/host && test ! -e /mnt/wsl && '
            'test ! -e "/tmp/$1"'
        ), "trusted-fixture", host_canary.name], timeout=4)
        assert result.exit_code == 0, (receipt.stdout_text, result.stderr_text)
        host_clients = []
        def accept(_reader, writer):
            host_clients.append(writer)
            writer.close()
        server = await asyncio.start_server(accept, "127.0.0.1", 0)
        async with server:
            canary_port = server.sockets[0].getsockname()[1]
            _, writer = await asyncio.open_connection("127.0.0.1", canary_port)
            writer.close()
            await writer.wait_closed()
            gateway_result = await guest.shell("ip route | awk '/^default/ {print $3; exit}'", timeout=4)
            gateway = str(ipaddress.IPv4Address(gateway_result.stdout_text.strip()))
            targets = [(gateway, port) for port in (*SERVICE_PORTS, canary_port)] + [
                ("host.microsandbox.internal", canary_port), ("192.0.2.1", 443),
            ]
            help_result = await guest.exec("/bin/busybox", ["nc", "--help"], timeout=4)
            assert "HOST PORT" in help_result.stderr_text, help_result.stderr_text
            async def denied(host, port):
                attempt = await guest.exec("/bin/busybox", ["nc", "-w", "1", host, str(port)], stdin=b"", timeout=4)
                assert attempt.exit_code != 0, (host, port)
            await asyncio.gather(*(denied(host, port) for host, port in targets))
            assert len(host_clients) == 1
        results["isolation"] = "Deny-all policy with a guest interface present; all tested connections denied and only the host control reached the canary."
        await guest.fs.write("/tmp/input.txt", b"trusted fixture\n")
        command = await guest.exec("/bin/sh", ["-c", (
            'cat /tmp/input.txt > /tmp/output.txt; printf "fixture stdout\\n"; printf "fixture stderr\\n" >&2'
        )], timeout=4)
        assert command.exit_code == 0
        assert command.stdout_bytes == b"fixture stdout\n" and command.stderr_bytes == b"fixture stderr\n"
        artifact = await guest.fs.read("/tmp/output.txt")
        assert artifact == b"trusted fixture\n"
        results["artifact_sha256"] = sha256(artifact).hexdigest()
        results["stdout"] = command.stdout_text.strip()
        results["stderr"] = command.stderr_text.strip()
        started = perf_counter()
        try:
            timed = await guest.exec("/bin/sleep", ["15"], timeout=1)
            assert timed.exit_code != 0
            timeout_result = f"exit {timed.exit_code}"
        except Exception as error:
            if "timeout" not in type(error).__name__.casefold():
                raise
            timeout_result = type(error).__name__
        elapsed = perf_counter() - started
        assert elapsed < 8
        results["command_timeout"] = {"seconds": round(elapsed, 3), "result": timeout_result}
        handle = await guest.exec_stream("/bin/sleep", ["15"], timeout=20)
        await asyncio.wait_for(handle.kill(), timeout=4)
        code, _ = await asyncio.wait_for(handle.wait(), timeout=4)
        assert code != 0
        results["cancel_exit_code"] = code
        metrics = await guest.metrics()
        results["metrics"] = {field: getattr(metrics, field) for field in (
            "vcpu_time_ns", "memory_bytes", "memory_host_resident_bytes", "memory_limit_bytes",
            "disk_read_bytes", "disk_write_bytes", "upper_used_bytes", "upper_host_allocated_bytes",
            "net_rx_bytes", "net_tx_bytes",
        )}
        usage = await guest.storage_usage()
        results["disk"] = {"logical_bytes": usage.logical_bytes, "allocated_bytes": usage.allocated_bytes}
        results["first_id"] = str(guest.id)
    assert not (await Sandbox.list()).sandboxes
    second = await create_guest(f"recursion-trial-second-{nonce}")
    async with second:
        assert second.id != guest.id and not await second.fs.exists("/tmp/output.txt")
        results["second_id"] = str(second.id)
    assert not (await Sandbox.list()).sandboxes
    assert host_canary.read_text(encoding="ascii") == nonce
    return results


if __name__ == "__main__":
    # Force the caller to provide a dedicated state directory before running a fixture.
    home = Path(os.environ["MSB_HOME"]).resolve()
    if home.name != "home" or home.parent.name != "microsandbox-0.8.4-trial":
        raise SystemExit("Use the dedicated Microsandbox trial home.")
    print(json.dumps(asyncio.run(fixture()), indent=2))
