"""Frozen constraints supported by the independent retrieval evaluator."""

from math import ceil, isfinite
from re import fullmatch

from pydantic import Field, StrictInt

from ..kernel import Contract


class QueryCountResult(Contract):
    required: int
    observed: int
    passed: bool


class QueryLatencyResult(Contract):
    maximum_ms: float
    observed_ms: float
    passed: bool


class QueryErrorResult(Contract):
    maximum_rate: float
    observed_rate: float
    failed_queries: int
    passed: bool


class QueryProviderCostResult(Contract):
    maximum_micros: int
    observed_micros: int
    basis: str
    passed: bool


class RetrievalConstraints(Contract):
    minimum_queries: StrictInt | None = Field(default=None, ge=1, le=10000)
    maximum_p95_query_ms: float | None = Field(default=None, gt=0, le=120000, allow_inf_nan=False)
    maximum_query_error_rate: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    maximum_query_provider_cost_micros: StrictInt | None = Field(default=None, ge=0, le=10**12)

    def evaluate(self, questions: int, elapsed_ms=None, *, failed_queries=None, backend=None) -> dict:
        results = {}
        if self.minimum_queries is not None:
            results["minimum_queries"] = {
                "required": self.minimum_queries, "observed": questions, "passed": questions >= self.minimum_queries,
            }
        if self.maximum_p95_query_ms is not None:
            if (not elapsed_ms or len(elapsed_ms) != questions
                    or any(type(value) not in (float, int) or not isfinite(value) or value < 0 for value in elapsed_ms)):
                raise ValueError("The frozen latency constraint requires complete query measurements.")
            observed = sorted(elapsed_ms)[ceil(0.95 * questions) - 1]
            results["maximum_p95_query_ms"] = {"maximum_ms": self.maximum_p95_query_ms, "observed_ms": observed,
                                                "passed": observed <= self.maximum_p95_query_ms}
        if self.maximum_query_error_rate is not None:
            if type(failed_queries) is not int or not 0 <= failed_queries <= questions or questions <= 0:
                raise ValueError("The frozen error-rate constraint requires complete query outcomes.")
            rate = failed_queries / questions
            results["maximum_query_error_rate"] = {"maximum_rate": self.maximum_query_error_rate,
                                                   "observed_rate": rate, "failed_queries": failed_queries,
                                                   "passed": rate <= self.maximum_query_error_rate}
        if self.maximum_query_provider_cost_micros is not None:
            # These versioned operators never call a hosted model during ranking.
            # Provider fees are distinct from infrastructure and draft research spend.
            if backend != "opensearch-bm25" and not (
                isinstance(backend, str) and fullmatch(r"opensearch-exact-cosine-v1:[0-9a-f]{64}", backend)
            ):
                raise ValueError("The registered backend has no verified query provider-cost basis.")
            results["maximum_query_provider_cost_micros"] = {
                "maximum_micros": self.maximum_query_provider_cost_micros, "observed_micros": 0,
                "basis": "registered_local_execution", "passed": True,
            }
        return results


def read_rankings(body, policy: RetrievalConstraints, *, backend=None):
    if not isinstance(body, dict):
        raise ValueError("Rankings must be a JSON object.")
    evidence = {"backend": backend}
    if policy.maximum_p95_query_ms is None and policy.maximum_query_error_rate is None:
        return body, evidence
    rankings = body.get("rankings")
    if (body.get("measurement_policy") != "single_pass_query_wall_ms_v1"
            or not isinstance(rankings, dict)):
        raise ValueError("The ranking artifact lacks the required query measurements.")
    if policy.maximum_p95_query_ms is not None:
        timing = body.get("elapsed_ms")
        if not isinstance(timing, dict) or rankings.keys() != timing.keys():
            raise ValueError("The ranking artifact lacks the required query measurements.")
        evidence["elapsed_ms"] = list(timing.values())
    if policy.maximum_query_error_rate is not None:
        errors = body.get("query_errors")
        if (not isinstance(errors, dict) or not errors.keys() <= rankings.keys()
                or any(reason not in ("query_unavailable", "no_vector_signal") or rankings[key] != []
                       for key, reason in errors.items())):
            raise ValueError("The ranking artifact lacks valid query error evidence.")
        evidence["failed_queries"] = len(errors)
    return rankings, evidence
