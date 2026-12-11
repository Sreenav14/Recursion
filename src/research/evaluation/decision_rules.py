"""Independent, deterministic comparison of decision candidates with a pinned baseline."""

from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from ..kernel import fingerprint
from ..kernel.contracts import Contract
from .decision_expression import compile_decision_expression

FeatureName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
Measurement = Annotated[int, Field(ge=-1_000_000, le=1_000_000)]


class DecisionRule(Contract):
    feature: FeatureName
    minimum: Measurement
    at_or_above: bool


class DecisionCase(Contract):
    features: Annotated[dict[FeatureName, Measurement], Field(min_length=1, max_length=8)]
    expected: bool


class DecisionBenchmark(Contract):
    baseline: DecisionRule
    cases: Annotated[list[DecisionCase], Field(min_length=4, max_length=200)]
    validation_cases: Annotated[list[DecisionCase], Field(min_length=4, max_length=200)] | None = None
    holdout_cases: Annotated[list[DecisionCase], Field(min_length=4, max_length=200)] | None = None

    @model_validator(mode="after")
    def checked_cohort(self):
        feature_set = set(self.cases[0].features)
        if bool(self.validation_cases) != bool(self.holdout_cases):
            raise ValueError("Confirmation requires both a validation and a holdout cohort.")
        seen = set()
        for cohort in (self.cases, self.validation_cases, self.holdout_cases):
            if cohort is None:
                continue
            if any(set(case.features) != feature_set for case in cohort) or self.baseline.feature not in feature_set:
                raise ValueError("All cohorts and the baseline must use the same feature set.")
            if len({case.expected for case in cohort}) != 2:
                raise ValueError("Each cohort must contain examples of both outcomes.")
            for case in cohort:
                key = tuple(sorted(case.features.items()))
                if key in seen:
                    raise ValueError("Inputs must be distinct across the cohorts.")
                seen.add(key)
        return self

    def proposal_context(self):
        return {"operator": "boolean_threshold_v1", "feature_names": sorted(self.cases[0].features),
                "baseline": self.baseline.model_dump()}


def evaluate_decision_rule(benchmark: DecisionBenchmark, candidate: DecisionRule | str, *, cases=None):
    cases = benchmark.cases if cases is None else cases
    cohort = fingerprint({"baseline": benchmark.baseline.model_dump(), "cases": [case.model_dump() for case in cases]})
    recipe = fingerprint(candidate if isinstance(candidate, str) else candidate.model_dump(mode="json"))
    receipt = {"cohort_sha256": cohort, "candidate_sha256": recipe}
    features = cases[0].features.keys()
    if isinstance(candidate, DecisionRule) and candidate.feature not in features:
        return {"status": "invalid_feature", **receipt}

    def decide(rule, values):
        return (values[rule.feature] >= rule.minimum) == rule.at_or_above

    try:
        program = compile_decision_expression(candidate, features) if isinstance(candidate, str) else None
        observed = sum((program(case.features) if program else decide(candidate, case.features)) == case.expected
                       for case in cases)
    except (ArithmeticError, ValueError):
        return {"status": "invalid_expression", **receipt}
    baseline = sum(decide(benchmark.baseline, case.features) == case.expected for case in cases)
    return {"status": "development_gain" if observed > baseline else "no_development_gain",
            "operator": "decision_expression_v1" if program else "boolean_threshold_v1", **receipt, "case_count": len(cases),
            "baseline_correct": baseline, "candidate_correct": observed}
