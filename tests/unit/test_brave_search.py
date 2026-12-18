import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from research.knowledge.brave_search import search_public_urls


class BraveSearchTests(TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {"RECURSION_BRAVE_SEARCH_API_KEY": "secret-token"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def mock_connection(self, body, *, status=200, media="application/json", encoding="identity"):
        connection = Mock()
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        response = connection.getresponse.return_value
        response.status = status
        response.headers.get_content_type.return_value = media
        response.getheader.return_value = encoding
        response.read.return_value = body
        return connection

    def test_uses_approved_https_host_and_returns_unique_https_urls(self):
        body = json.dumps({"web": {"results": [
            {"url": "https://example.org/a"},
            {"url": "https://example.org/a"},
            {"url": "http://example.org/insecure"},
            {"url": "https://user:pass@example.org/private"},
            {"url": "javascript:alert(1)"},
        ]}}).encode()
        connection = self.mock_connection(body)
        with patch("research.knowledge.brave_search._approved_connection",
                   return_value=(SimpleNamespace(path="/res/v1/web/search"), connection)) as approved:
            urls = search_public_urls("orbital dynamics & stability")
        approved.assert_called_once_with("https://api.search.brave.com/res/v1/web/search",
                                         {"api.search.brave.com"})
        self.assertEqual(urls, ["https://example.org/a"])
        method, target = connection.request.call_args.args
        self.assertEqual(method, "GET")
        self.assertEqual(parse_qs(urlsplit(target).query)["q"], ["orbital dynamics & stability"])
        headers = connection.request.call_args.kwargs["headers"]
        self.assertEqual(headers["X-Subscription-Token"], "secret-token")

    def test_missing_key_or_query_does_not_connect(self):
        with patch.dict(os.environ, {}, clear=True), patch(
                "research.knowledge.brave_search._approved_connection") as approved:
            self.assertEqual(search_public_urls("term"), [])
            approved.assert_not_called()
        with patch("research.knowledge.brave_search._approved_connection") as approved:
            self.assertEqual(search_public_urls("  "), [])
            approved.assert_not_called()

    def test_rejects_non_success_unapproved_and_oversized_responses(self):
        for connection in (
            self.mock_connection(b"{}", status=503),
            self.mock_connection(b"{}", media="text/html"),
            self.mock_connection(b"x" * (262_144 + 1)),
            self.mock_connection(b"not-json"),
        ):
            with patch("research.knowledge.brave_search._approved_connection",
                       return_value=(SimpleNamespace(path="/res/v1/web/search"), connection)):
                self.assertEqual(search_public_urls("term"), [])

    def test_connection_errors_are_quiet_and_do_not_retry(self):
        with patch("research.knowledge.brave_search._approved_connection",
                   side_effect=OSError("secret-token connection failed")) as approved:
            self.assertEqual(search_public_urls("term"), [])
        approved.assert_called_once()

    def test_bounds_response_read(self):
        connection = self.mock_connection(b"{}")
        with patch("research.knowledge.brave_search._approved_connection",
                   return_value=(SimpleNamespace(path="/res/v1/web/search"), connection)):
            search_public_urls("term")
        connection.getresponse.return_value.read.assert_called_once_with(262_145)

    def test_configured_search_reports_redacted_failure_codes(self):
        from research.knowledge.web_search import configured_search
        from research.knowledge.brave_search import SearchUnavailable
        with patch.dict(os.environ, {"RECURSION_WEB_SEARCH_PROVIDER": "brave"}):
            search = configured_search()
            with patch.dict(os.environ, {"RECURSION_BRAVE_SEARCH_API_KEY": ""}):
                with self.assertRaisesRegex(SearchUnavailable, "^search_credentials_unavailable$"):
                    search("orbital dynamics")
            for status, reason in ((429, "search_rate_limited"), (401, "search_credentials_rejected")):
                connection = self.mock_connection(b"secret-token", status=status)
                with patch("research.knowledge.brave_search._approved_connection",
                           return_value=(SimpleNamespace(path="/res/v1/web/search"), connection)):
                    with self.assertRaisesRegex(SearchUnavailable, f"^{reason}$"):
                        search("orbital dynamics")
                    connection.request.assert_called_once()
