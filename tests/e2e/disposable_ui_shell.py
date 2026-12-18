"""Same-origin static shell for the temporary read-only UI fixture.

This only assembles an in-process ASGI object. It does not launch anything.
The trusted caller supplies a verified scratch binding and an unused local port.
"""
from dataclasses import replace
from pathlib import Path
import re

from fastapi import FastAPI, Request
from starlette.responses import FileResponse, HTMLResponse, Response

from .disposable_ui_app import assemble_disposable_read_only_ui
from .disposable_ui_identity import validate_requested_port


_WEB_DIST = Path(__file__).resolve().parents[2] / "apps" / "web" / "dist"
_ASSET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.(?:js|css|svg|png|webp|woff2)")
_CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; img-src 'self' data:; font-src 'self'; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")


def assemble_disposable_browser_shell(binding, *, scope, plan_id, password, port):
    """Serve only the built React shell, its assets and the guarded scratch API."""
    validate_requested_port(port, (binding.port,))
    fixture = assemble_disposable_read_only_ui(binding, scope=scope, plan_id=plan_id, password=password)
    try:
        dist = _WEB_DIST.resolve(strict=True)
        index_path, assets = (dist / "index.html").resolve(strict=True), (dist / "assets").resolve(strict=True)
        if (dist != _WEB_DIST.absolute() or index_path != dist / "index.html"
                or assets != dist / "assets" or not assets.is_dir()):
            raise PermissionError
    except OSError:
        raise PermissionError("Expected the exact local UI build.") from None
    index = index_path.read_text(encoding="utf-8")
    if 'id="root"' not in index or "recursion-local-session" in index.casefold() or not re.search(
            r'src="/assets/[A-Za-z0-9_.-]+\.js"', index):
        raise PermissionError("Expected a static UI build without automatic local sign-in.")

    shell = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    workspace = f"/w/{scope.workspace_id}"
    project = f"{workspace}/p/{scope.project_id}"
    pages = frozenset({"/", "/login", workspace, project, f"{project}/research/{plan_id}"})

    @shell.middleware("http")
    async def require_local_read(request: Request, call_next):
        if (request.client is None or request.client.host != "127.0.0.1"
                or request.headers.get("host") != f"127.0.0.1:{port}" or request.method != "GET"):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = _CSP
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    async def page():
        return HTMLResponse(index)

    for route in sorted(pages):
        shell.add_api_route(route, page, methods=["GET"], include_in_schema=False)

    @shell.get("/assets/{name}", include_in_schema=False)
    async def asset(name: str):
        if not _ASSET_NAME.fullmatch(name):
            return Response(status_code=404)
        candidate = (assets / name).resolve()
        if candidate.parent != assets or not candidate.is_file():
            return Response(status_code=404)
        return FileResponse(candidate)

    shell.mount("/", fixture.app)
    return replace(fixture, app=shell)
