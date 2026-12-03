"""The campaign report: issued once at completion, immutable after.

The report is a strict kernel contract carrying its own content
fingerprint; ``verify_fingerprint`` recomputes it. Metrics are the
official evaluation numbers: when the holdout was consumed they are
the confirmation-split numbers, otherwise the validation numbers, and
the per-split fields say which is which.
"""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictInt

from ..kernel import Contract, fingerprint
from ..experiments.config import CandidateConfig

Outcome = Literal["verified_improvement", "no_verified_improvement", "inconclusive"]

OUTCOMES: tuple[str, ...] = ("verified_improvement", "no_verified_improvement", "inconclusive")


class RankingProvenance(Contract):
    experiment_id: UUID
    attempt_id: UUID
    stage: Literal["validation", "confirmation"]
    backend: str
    engine_version: str | None = None
    ranking_artifact_sha256: list[str]
    runtime_build_sha256: str | None = None


class ProviderUsageProvenance(Contract):
    route_id: str
    rate_card_id: UUID
    pricing_version: str
    attempts: int
    known_tokens: int
    unresolved_attempts: int
    recorded_cost_micros: int


class ValidationAggregate(Contract):
    experiment_id: UUID
    attempt_id: UUID
    kind: Literal["baseline", "candidate"]
    recall_at_10: float = Field(ge=0, le=1)
    sample_count: int | None = None
    eligible: bool


class FrozenProvenance(Contract):
    corpus_version_id: UUID
    corpus_sha256: str
    dataset_sha256: str
    protocol_sha256: str
    operator_version: str
    evaluator_version: str
    split_digests: dict[str, str]
    source_digests: dict[str, str]
    configuration_digests: dict[str, str]
    ranking_attempts: list[RankingProvenance]
    validation_evaluator_builds: list[str] | None = None
    confirmation_runtime_builds: list[str] | None = None
    report_runtime_build_sha256: str | None = None
    provider_usage: list[ProviderUsageProvenance] | None = None
    validation_aggregates: list[ValidationAggregate] | None = None
    confirmation_failed_constraints: dict[str, list[str]] | None = None


class ReproducibilityManifest(Contract):
    frozen_fingerprint: str
    protocol_id: UUID | None = None
    dataset_version_id: UUID | None = None
    source_versions: dict[str, UUID]
    baseline_config: CandidateConfig
    evaluator_build: str
    rate_card_version: str | None = None
    provenance: FrozenProvenance | None = None


class CampaignReport(Contract):
    """Immutable once issued: frozen model + content fingerprint."""

    campaign_id: UUID
    outcome: Outcome
    # Headline metrics: confirmation split when the holdout was
    # consumed, validation split otherwise.
    baseline_recall_at_10: float | None = None
    baseline_validation_recall_at_10: float | None = None
    winner_config: dict | None = None
    winner_validation_recall_at_10: float | None = None
    winner_holdout_recall_at_10: float | None = None
    baseline_holdout_recall_at_10: float | None = None
    minimum_gain: float
    spent_micros: StrictInt = Field(ge=0)
    # Campaign revision at issuance; ar.reports.revision in migration 0007.
    revision: StrictInt = Field(default=1, ge=1)
    verification_status: Literal["development_only", "independently_evaluated"] = "development_only"
    reproducibility: ReproducibilityManifest | None = None
    retrieval_backend: str | None = None
    recommended_config: CandidateConfig | None = None
    evaluation_stage: Literal["confirmation", "validation", "inconclusive"] | None = None
    outcome_reason: Literal["confirmed_gain", "confirmation_gain_below_threshold",
                            "confirmation_constraints_failed", "validation_did_not_select_candidate",
                            "evaluation_inconclusive"] | None = None
    confirmation_eligible: dict[Literal["baseline", "candidate"], bool] | None = None
    confirmation_sample_counts: dict[Literal["baseline", "candidate"], int] | None = None
    fingerprint: str

    def _fingerprint(self) -> str:
        excluded = {"fingerprint"}
        excluded.update({"baseline_validation_recall_at_10", "verification_status", "reproducibility", "retrieval_backend"}
                        - self.model_fields_set)
        excluded.update(field for field in ("recommended_config", "evaluation_stage", "outcome_reason",
                                            "confirmation_eligible", "confirmation_sample_counts")
                        if getattr(self, field) is None)
        body = self.model_dump(exclude=excluded)
        if self.reproducibility is not None and self.reproducibility.provenance is None:
            body["reproducibility"].pop("provenance", None)
        elif self.reproducibility is not None:
            provenance = body["reproducibility"]["provenance"]
            for field in ("validation_evaluator_builds", "confirmation_runtime_builds", "report_runtime_build_sha256",
                          "provider_usage", "validation_aggregates", "confirmation_failed_constraints"):
                if provenance[field] is None:
                    provenance.pop(field)
            for attempt in provenance["ranking_attempts"]:
                if attempt["runtime_build_sha256"] is None:
                    attempt.pop("runtime_build_sha256")
        return fingerprint(body, default=str)

    def verify_fingerprint(self) -> bool:
        return self._fingerprint() == self.fingerprint


def make_report(**fields: object) -> CampaignReport:
    fields.setdefault("baseline_validation_recall_at_10", None)
    fields.setdefault("verification_status", "development_only")
    fields.setdefault("reproducibility", None)
    fields.setdefault("retrieval_backend", None)
    report = CampaignReport(**fields, fingerprint="")
    return report.model_copy(update={"fingerprint": report._fingerprint()})
