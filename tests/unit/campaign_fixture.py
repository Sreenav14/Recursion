"""Public development data with a query that distinguishes BM25 settings."""

from research.evaluation.smoke import load_synthetic_fixture


def load_campaign_fixture():
    fixture = load_synthetic_fixture()
    fixture["questions"]["q1"] = "backup"
    for key in fixture["documents"]:
        if key.startswith("a"):
            fixture["documents"][key] += " storage capacity planning" * 3
    return fixture
