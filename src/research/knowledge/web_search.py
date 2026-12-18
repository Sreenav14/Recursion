"""Optional search connectors. Public page access is enforced by the reader."""
from functools import partial
import os

from .brave_search import search_public_urls

PROVIDERS = {"brave": partial(search_public_urls, report_failure=True)}


def configured_search_provider():
    provider = os.getenv("RECURSION_WEB_SEARCH_PROVIDER", "").strip().lower()
    return provider if provider in PROVIDERS else None


def configured_search():
    return PROVIDERS.get(configured_search_provider())


def public_reference_policy(hosts, provider=None):
    from ..kernel import fingerprint

    if provider is None:
        provider = os.getenv("RECURSION_WEB_SEARCH_PROVIDER", "")
    provider = provider.strip().lower()
    if provider and provider not in PROVIDERS:
        return None
    canonical = sorted({part.strip().lower() for part in hosts if part.strip()})
    return fingerprint({"hosts": canonical, "provider": provider}) if canonical else None
