"""Operation-wide authentication checks against the local FastAPI entry point."""

import re
from unittest import TestCase

from fastapi.testclient import TestClient

from research.api import Hs256Verifier, create_app


class OperationAuthenticationCoverage(TestCase):
    def test_each_documented_application_operation_denies_anonymous_requests(self):
        app = create_app(Hs256Verifier("test-secret", "test-issuer", "test-audience"))
        paths = app.openapi()["paths"]
        methods = {"get", "post", "put", "patch", "delete"}
        checks = [(method, route) for route, operations in paths.items() for method in operations if method in methods]
        health = {("get", "/health/live"), ("get", "/health/ready")}
        self.assertTrue(health <= set(checks))
        with TestClient(app) as client:
            for method, route in checks:
                with self.subTest(method=method, route=route):
                    path = re.sub(r"\{[^}]+\}", "00000000-0000-4000-8000-000000000001", route)
                    response = client.request(method.upper(), path, follow_redirects=False)
                    expected = 200 if (method, route) in health else 401
                    self.assertEqual(response.status_code, expected)

