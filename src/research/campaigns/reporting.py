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


class ReproducibilityManifest(Contract):
    frozen_fingerprint: str
    protocol_id: UUID | None = None
    dataset_version_id: UUID | None = None
    source_versions: dict[str, UUID]
    baseline_config: CandidateConfig
    evaluator_build: str
    rate_card_version: str | None = None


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
    fingerprint: str

    def verify_fingerprint(self) -> bool:
        excluded = {"fingerprint"}
        excluded.update({"baseline_validation_recall_at_10", "verification_status", "reproducibility", "retrieval_backend"}
                        - self.model_fields_set)
        body = self.model_dump(exclude=excluded)
        return fingerprint(body, default=str) == self.fingerprint


def make_report(**fields: object) -> CampaignReport:
    fields.setdefault("baseline_validation_recall_at_10", None)
    fields.setdefault("verification_status", "development_only")
    fields.setdefault("reproducibility", None)
    fields.setdefault("retrieval_backend", None)
    report = CampaignReport(**fields, fingerprint="")
    body = report.model_dump(exclude={"fingerprint"})
    return report.model_copy(update={"fingerprint": fingerprint(body, default=str)})
