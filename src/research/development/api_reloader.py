"""Console-safe Uvicorn StatReload runner for `research dev up` on Windows."""

from __future__ import annotations

import argparse
import multiprocessing
import sys
import threading
from pathlib import Path
from socket import socket
from typing import Any

from uvicorn.config import Config
from uvicorn.server import Server
from uvicorn.supervisors.statreload import StatReload


def _run_child_server(
    config: Config,
    sockets: list[socket] | None,
    stop_event: Any,
) -> None:
    """Run Uvicorn Server and set `should_exit` when `stop_event` is signaled."""
    config.configure_logging()
    server = Server(config=config)

    def _watch_stop() -> None:
        stop_event.wait()
        server.should_exit = True

    watcher = threading.Thread(target=_watch_stop, daemon=True)
    watcher.start()
    server.run(sockets=sockets)


class ConsoleSafeStatReload(StatReload):
    """StatReload variant that avoids Windows `CTRL_C_EVENT` console broadcasts."""

    def __init__(self, config: Config, sockets: list[socket]) -> None:
        self._mp_ctx = multiprocessing.get_context("spawn")
        self._stop_event: Any = None
        super().__init__(config, self._noop_target, sockets)

    @staticmethod
    def _noop_target(_sockets: list[socket] | None = None) -> None:
        return None

    def _spawn_server_process(self) -> Any:
        self._stop_event = self._mp_ctx.Event()
        proc = self._mp_ctx.Process(
            target=_run_child_server,
            args=(self.config, self.sockets, self._stop_event),
        )
        proc.start()
        return proc

    def _stop_server_process(self, *, join_timeout: float = 3.0) -> None:
        proc = getattr(self, "process", None)
        if proc is None:
            return
        if self._stop_event is not None:
            self._stop_event.set()
        proc.join(timeout=join_timeout)
        if proc.is_alive():
            proc.terminate()
            proc.join(timeout=2.0)

    def startup(self) -> None:
        import logging
        import signal

        from uvicorn._ansi import style
        from uvicorn.supervisors.basereload import HANDLED_SIGNALS

        logger = logging.getLogger("uvicorn.error")
        message = f"Started reloader process [{self.pid}] using {self.reloader_name}"
        color_message = "Started reloader process [{}] using {}".format(
            style(str(self.pid), fg="cyan", bold=True),
            style(str(self.reloader_name), fg="cyan", bold=True),
        )
        logger.info(message, extra={"color_message": color_message})

        for sig in HANDLED_SIGNALS:
            signal.signal(sig, self.signal_handler)

        self.process = self._spawn_server_process()

    def restart(self) -> None:
        self.mtimes = {}
        self._stop_server_process()
        self.process = self._spawn_server_process()

    def shutdown(self) -> None:
        import logging

        from uvicorn._ansi import style

        self._stop_server_process()
        for sock in self.sockets:
            sock.close()
        logger = logging.getLogger("uvicorn.error")
        message = f"Stopping reloader process [{self.pid}]"
        color_message = "Stopping reloader process [{}]".format(style(str(self.pid), fg="cyan", bold=True))
        logger.info(message, extra={"color_message": color_message})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", default="research.api.bootstrap:create_app_from_env")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18000)
    parser.add_argument("--reload-dir", action="append", dest="reload_dirs", default=[])
    args = parser.parse_args(argv)

    reload_dirs = [str(Path(d)) for d in args.reload_dirs] or None
    config = Config(
        args.app,
        host=args.host,
        port=args.port,
        factory=True,
        reload=True,
        reload_dirs=reload_dirs,
    )
    sock = config.bind_socket()
    reloader = ConsoleSafeStatReload(config, [sock])
    try:
        reloader.run()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
