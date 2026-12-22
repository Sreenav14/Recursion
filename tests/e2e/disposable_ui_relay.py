"""Bounded fixed-target stdio bridge for network-none disposable PostgreSQL."""
from contextlib import contextmanager
import re
import socket
import subprocess
from threading import BoundedSemaphore, Event, Lock, Thread, current_thread
from time import monotonic

from .disposable_object_boundary import DOCKER


def relay_command(container_id):
    if not isinstance(container_id, str) or not re.fullmatch(r"[0-9a-f]{64}", container_id):
        raise PermissionError("Expected the exact disposable container ID.")
    return (*DOCKER, "exec", "-i", "--user", "postgres", container_id,
            "/bin/busybox", "nc", "-w", "5", "127.0.0.1", "5432")


@contextmanager
def serve_disposable_database(listener, *, container_id, attest):
    """Only the supplied held IPv4 loopback socket can receive connections."""
    if listener.family != socket.AF_INET or listener.getsockname()[0] != "127.0.0.1":
        raise PermissionError("Expected a held IPv4 loopback listener.")
    command = relay_command(container_id)
    stopped = Event()
    slots = BoundedSemaphore(4)
    lock = Lock()
    clients = set()
    listener.settimeout(0.25)

    def handle(client):
        proc = None
        pumps = []
        finished = Event()

        def inbound():
            try:
                while not stopped.is_set():
                    chunk = client.recv(65536)
                    if not chunk:
                        return
                    view = memoryview(chunk)
                    while view:
                        count = proc.stdin.write(view)
                        if not count:
                            return
                        view = view[count:]
                    proc.stdin.flush()
            except (OSError, ValueError):
                pass
            finally:
                finished.set()

        def outbound():
            try:
                while not stopped.is_set():
                    chunk = proc.stdout.read(65536)
                    if not chunk:
                        return
                    client.sendall(chunk)
            except (OSError, ValueError):
                pass
            finally:
                finished.set()

        try:
            attest()
            if stopped.is_set():
                return
            proc = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                bufsize=0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            client.settimeout(4)
            for fn in (inbound, outbound):
                pump = Thread(target=fn, daemon=True)
                pumps.append(pump)
                pump.start()
            deadline = monotonic() + 12
            while not stopped.is_set() and monotonic() < deadline and proc.poll() is None:
                if finished.wait(0.15):
                    break
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            client.close()
            try:
                if proc is not None:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=3)
                    for pump in pumps:
                        pump.join(timeout=1)
                    proc.stdin.close()
                    proc.stdout.close()
            finally:
                slots.release()
                with lock:
                    clients.discard((client, current_thread()))

    def accept():
        while not stopped.is_set():
            try:
                client, address = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            if address[0] != "127.0.0.1" or stopped.is_set() or not slots.acquire(blocking=False):
                client.close()
                continue
            worker = Thread(target=handle, args=(client,), daemon=True)
            with lock:
                clients.add((client, worker))
            worker.start()

    queue = Thread(target=accept, daemon=True)
    queue.start()
    try:
        yield
    finally:
        stopped.set()
        queue.join(timeout=1)
        with lock:
            active = tuple(clients)
        for client, worker in active:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            worker.join(timeout=6)
        if queue.is_alive() or any(worker.is_alive() for _, worker in active):
            raise RuntimeError("Disposable PostgreSQL relay shutdown was not confirmed.")
