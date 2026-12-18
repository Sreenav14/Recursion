"""Optional, bounded public URL discovery through the Brave Search API."""

import json
import os
from http.client import HTTPException
from urllib.parse import urlencode, urlsplit

from .public_references import _ReferenceDenied, _approved_connection, public_query_allowed

_HOST = "api.search.brave.com"
_MAX_RESPONSE_BYTES = 262_144


class SearchUnavailable(Exception):
    """Only a stable reason code may cross the evidence boundary."""


def search_public_urls(query: str, *, report_failure=False) -> list[str]:
    """Return HTTPS result URLs, or an empty list when search is unavailable.

    The API key is read at call time and sent only in the subscription header.
    Requests are made once, with a bounded response read and no redirects.
    """
    api_key = os.environ.get("RECURSION_BRAVE_SEARCH_API_KEY", "").strip()
    def failure(reason):
        if report_failure:
            raise SearchUnavailable(reason) from None
        return []

    if not api_key:
        return failure("search_credentials_unavailable")
    if not public_query_allowed(query):
        return failure("search_blocked_before_dispatch")

    connection = None
    try:
        parsed, connection = _approved_connection(
            f"https://{_HOST}/res/v1/web/search", {_HOST}
        )
        with connection:
            target = f"{parsed.path}?{urlencode({'q': query.strip()})}"
            connection.request(
                "GET",
                target,
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "X-Subscription-Token": api_key,
                },
            )
            response = connection.getresponse()
            if response.status in (401, 403):
                return failure("search_credentials_rejected")
            if response.status == 429:
                return failure("search_rate_limited")
            if (response.status != 200
                    or response.headers.get_content_type() != "application/json"
                    or response.getheader("Content-Encoding", "identity").lower() != "identity"):
                return failure("search_unavailable")
            body = response.read(_MAX_RESPONSE_BYTES + 1)
        if len(body) > _MAX_RESPONSE_BYTES:
            return failure("search_unreadable")
        payload = json.loads(body.decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("web", {}), dict):
            return failure("search_unreadable")
        results = payload.get("web", {}).get("results", [])
        if not isinstance(results, list):
            return failure("search_unreadable")
        urls = []
        seen = set()
        for result in results:
            if not isinstance(result, dict) or not isinstance(result.get("url"), str):
                continue
            url = result["url"]
            try:
                parts = urlsplit(url)
                if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                        or parts.password is not None or any(ord(char) < 32 for char in url)):
                    continue
            except ValueError:
                continue
            if url not in seen:
                seen.add(url)
                urls.append(url)
        return urls
    except _ReferenceDenied:
        return failure("search_blocked_before_dispatch")
    except TimeoutError:
        return failure("search_timeout")
    except (HTTPException, OSError):
        return failure("search_unavailable")
    except (ValueError, TypeError, RecursionError):
        return failure("search_unreadable")
