from io import BytesIO
import unittest
from urllib.error import HTTPError

from tests.e2e.disposable_ui_launcher import _readiness_probe


class TestReadinessDiagnostics(unittest.TestCase):
    def test_only_fixed_problem_codes_escape_the_probe(self):
        class Opener:
            def open(self, request, timeout):
                raise HTTPError(request.full_url, 503, "password-sentinel", {}, BytesIO(self.body))

        opener = Opener()
        for body, code in ((b'{"code":"CATALOG_UNAVAILABLE","detail":"private"}', "CATALOG_UNAVAILABLE"),
                           (b'{"code":{"private":"token"}}', "unclassified")):
            opener.body = body
            result, issue = _readiness_probe(opener, "http://127.0.0.1:61244/health/ready", stage="db_ready")
            self.assertIsNone(result)
            self.assertEqual(issue, f"db_ready:http_503:{code}")

    def test_connect_refused_and_http_read_timeout_remain_distinct(self):
        from urllib.error import URLError

        class FailingOpener:
            def open(self, request, timeout):
                raise self.error

        opener = FailingOpener()
        for failure, expected in (
            (URLError(ConnectionRefusedError("private")), "tcp_refused"),
            (URLError(TimeoutError("private")), "tcp_connect_timeout"),
            (TimeoutError("private"), "http_read_timeout"),
        ):
            opener.error = failure
            self.assertEqual(_readiness_probe(opener, "http://127.0.0.1:61244/health/ready", stage="db_ready"),
                             (None, f"db_ready:{expected}"))
