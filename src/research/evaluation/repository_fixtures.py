"""Allowlist of first-party repository experiments supported by fixture workers."""

from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from inspect import getsource

from ..kernel.research_contracts import COMPUTATION_OBJECTIVE, FIXTURE_OBJECTIVE, FLAGS_OBJECTIVE, ResearchFixture, ResearchFixtureOption
from . import controlled_computation as computation
from . import repository_equivalence as inventory
from . import repository_flags as flags

DEFAULT_FIXTURE: ResearchFixture = "inventory_export_v1"


@dataclass(frozen=True)
class Fixture:
    option: ResearchFixtureOption
    path: str
    hypothesis: str
    finding: str
    fingerprint: Callable[[], str]
    investigation: Callable[[], dict]
    experiment: Callable[[], dict]
    confirm: Callable[[str], dict] | None = None
    followup: Callable[[dict], dict] | None = None

    def source(self) -> str:
        namespace = "research.experiments" if self.option.domain == "controlled_computation" else "recursion_benchmarks"
        return getsource(import_module(f"{namespace}.{self.path.removesuffix('.py')}"))


FIXTURES = {
    DEFAULT_FIXTURE: Fixture(
        ResearchFixtureOption(id=DEFAULT_FIXTURE, title="Bundled inventory", objective=FIXTURE_OBJECTIVE),
        "repository_inventory.py", "A bulk catalog lookup can preserve export rows with fewer calls.",
        "The evaluator checks duplicate rows, ordering, missing values and catalog call count.",
        inventory.fixture_fingerprint, inventory.repository_fixture_investigation, inventory.repository_fixture_development,
        inventory.repository_fixture_confirmation, inventory.repository_fixture_followup,
    ),
    "feature_flags_v1": Fixture(
        ResearchFixtureOption(id="feature_flags_v1", title="Bundled feature flags", objective=FLAGS_OBJECTIVE),
        flags.PATH, "Caching exact rule text can reduce parser calls while preserving case-sensitive decisions.",
        "The evaluator checks key case, malformed rules, strict boolean output and parser call count.",
        flags.fixture_fingerprint, flags.investigation, flags.development, flags.confirmation, flags.followup,
    ),
    "controlled_dedup_v1": Fixture(
        ResearchFixtureOption(id="controlled_dedup_v1", title="Integer deduplication", objective=COMPUTATION_OBJECTIVE,
                              domain="controlled_computation"),
        computation.PATH, "An insertion-ordered dictionary can avoid repeated membership scans.",
        "Candidates must preserve first-occurrence order and reduce median batch time by at least 10%.",
        computation.policy_fingerprint, computation.investigation, computation.development,
        computation.confirmation, computation.followup,
    ),
}
