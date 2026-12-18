"""Offline ASGI proof for the static shell. No service or browser is launched."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from research.kernel import Scope
from tests.e2e.disposable_ui_app import DisposableReadOnlyUi
from tests.e2e.disposable_ui_identity import VerifiedScratchBinding
from tests.e2e.disposable_ui_shell import assemble_disposable_browser_shell


class DisposableBrowserShellTest(TestCase):
    def setUp(self):
        self.scope = Scope(workspace_id=UUID(int=1), project_id=UUID(int=2))
        self.plan_id = UUID(int=3)
        self.binding = VerifiedScratchBinding("b" * 64, "c" * 32, "sha256:" + "1" * 64, 57941,
                                              "recursion_a6_fixture", "12345",
                                              "0113_registered_cancel", "recursion_migrator")
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        dist = Path(tmp.name)
        (dist / "assets").mkdir()
        self.index = dist / "index.html"
        self.index.write_text('<div id="root"></div><script src="/assets/main-ab12.js"></script>', encoding="utf-8")
        (dist / "assets" / "main-ab12.js").write_text('console.log("fixture")', encoding="utf-8")
        patcher = patch("tests.e2e.disposable_ui_shell._WEB_DIST", dist)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _assemble(self, port=57942):
        api = FastAPI()
        self.reads = 0

        @api.get("/api/v1/users/me")
        def me():
            self.reads += 1
            return {"subject": "synthetic-viewer"}

        fixture = DisposableReadOnlyUi(api, "test-issuer", "synthetic-viewer", "test-bearer")
        with patch("tests.e2e.disposable_ui_shell.assemble_disposable_read_only_ui", return_value=fixture):
            return assemble_disposable_browser_shell(self.binding, scope=self.scope, plan_id=self.plan_id,
                                                     password="f" * 64, port=port)

    def test_same_origin_serves_exact_plan_assets_and_preserves_api_path(self):
        fixture = self._assemble()
        path = f"/w/{self.scope.workspace_id}/p/{self.scope.project_id}/research/{self.plan_id}"
        with TestClient(fixture.app, base_url="http://127.0.0.1:57942", client=("127.0.0.1", 50001)) as client:
            page = client.get(path)
            self.assertEqual((page.status_code, client.get("/assets/main-ab12.js").status_code), (200, 200))
            self.assertNotIn("test-bearer", page.text)
            self.assertIn("connect-src 'self'", page.headers["Content-Security-Policy"])
            self.assertEqual(page.headers["Cache-Control"], "no-store")
            self.assertEqual(client.get("/api/v1/users/me").json(), {"subject": "synthetic-viewer"})
            self.assertEqual(client.get(path.replace(str(self.plan_id), str(UUID(int=4)))).status_code, 404)
            self.assertEqual(client.post("/api/v1/users/me").status_code, 403)
            self.assertEqual(client.get("/_local/session").status_code, 404)
            self.assertEqual(client.get("/api/v1/users/me", headers={"host": "127.0.0.1:5175"}).status_code, 403)
            self.assertEqual(self.reads, 1)

    def test_refuses_dev_login_build_and_non_disposable_port(self):
        with self.assertRaises(PermissionError):
            self._assemble(port=self.binding.port)
        self.index.write_text('<meta name="recursion-local-session"><div id="root"></div>'
                              '<script src="/assets/main-ab12.js"></script>', encoding="utf-8")
        with self.assertRaisesRegex(PermissionError, "without automatic"):
            self._assemble()
