"""Evaluator-owned official evaluation records (in-memory boundary).

Mirrors the semantics of migration 0003: official evaluations are inserted
only by the evaluator role, only for a succeeded attempt, with the stage
matching the attempt purpose, on the split the protocol assigns to that
stage, and at most once per (attempt, stage). Records are append-only.
The PostgreSQL implementation is a live integration gate, not faked here.
"""

from dataclasses import dataclass
from uuid import UUID

from ..kernel.fingerprint import fingerprint
from .metrics import Metrics

EVALUATOR_ROLE = "ar_evaluator"
STAGES = ("development", "validation", "confirmation")
ATTEMPT_PURPOSES = ("development", "validation", "confirmation", "final")
# Migration 0003: a confirmation-stage evaluation reads the validation split.
SPLIT_FOR_STAGE = {"development": "development", "validation": "validation", "confirmation": "validation"}


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str) and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


@dataclass(frozen=True)
class AttemptRecord:
    """The attempt facts the official-evaluation checks depend on."""

    workspace_id: UUID
    project_id: UUID
    campaign_id: UUID
    experiment_id: UUID
    id: UUID
    purpose: str
    status: str

    def __post_init__(self) -> None:
        if self.purpose not in ATTEMPT_PURPOSES:
            raise ValueError(f"unknown attempt purpose: {self.purpose}")


@dataclass(frozen=True)
class MetricRecord:
    name: str
    value: float
    unit: str
    sample_count: int | None


@dataclass(frozen=True)
class OfficialEvaluation:
    workspace_id: UUID
    project_id: UUID
    campaign_id: UUID
    experiment_id: UUID
    attempt_id: UUID
    split_id: UUID
    stage: str
    evaluation_key: str
    evaluator_build: str
    input_sha256: str
    passed: bool
    metrics: tuple[MetricRecord, ...]
    fingerprint: str


class InMemoryEvaluationWriter:
    """Append-only official-evaluation store enforcing migration 0003 rules."""

    def __init__(self) -> None:
        self._attempts: dict[tuple, AttemptRecord] = {}
        self._splits: dict[tuple, str] = {}
        self._evaluations: list[OfficialEvaluation] = []
        self._by_attempt_stage: dict[tuple, OfficialEvaluation] = {}
        self._keys: set[tuple] = set()

    def register_attempt(self, attempt: AttemptRecord) -> None:
        key = (attempt.workspace_id, attempt.project_id, attempt.campaign_id, attempt.id)
        if key in self._attempts:
            raise ValueError("attempt is already registered")
        self._attempts[key] = attempt

    def register_split(self, workspace_id: UUID, project_id: UUID, split_id: UUID, split: str) -> None:
        if split not in ("development", "validation", "holdout"):
            raise ValueError(f"unknown benchmark split: {split}")
        key = (workspace_id, project_id, split_id)
        if key in self._splits:
            raise ValueError("split is already registered")
        self._splits[key] = split

    def record_evaluation(
        self,
        *,
        role: str,
        workspace_id: UUID,
        project_id: UUID,
        campaign_id: UUID,
        experiment_id: UUID,
        attempt_id: UUID,
        split_id: UUID,
        stage: str,
        evaluation_key: str,
        evaluator_build: str,
        input_sha256: str,
        passed: bool,
        metrics: Metrics,
    ) -> OfficialEvaluation:
        if role != EVALUATOR_ROLE:
            raise PermissionError("official evaluations may only be written by the evaluator role")
        if stage not in STAGES:
            raise ValueError(f"unknown evaluation stage: {stage}")
        if not evaluation_key.strip() or not evaluator_build.strip():
            raise ValueError("evaluation_key and evaluator_build must be non-empty")
        if not _is_sha256(input_sha256):
            raise ValueError("input_sha256 must be a lowercase SHA-256 hex digest")

        scope = (workspace_id, project_id, campaign_id)
        attempt = self._attempts.get((*scope, attempt_id))
        if attempt is None or attempt.experiment_id != experiment_id:
            raise ValueError("official evaluation references an unknown attempt for this experiment")
        if attempt.status != "succeeded":
            raise ValueError("official evaluation requires a succeeded attempt")
        if attempt.purpose != stage:
            raise ValueError("evaluation stage must match the attempt purpose")

        split = self._splits.get((workspace_id, project_id, split_id))
        if split is None:
            raise ValueError("official evaluation references an unknown split")
        if split != SPLIT_FOR_STAGE[stage]:
            raise ValueError("evaluation split must match the protocol split for the stage")

        if (*scope, attempt_id, stage) in self._by_attempt_stage:
            raise ValueError("duplicate official evaluation for this attempt and stage")
        if (*scope, evaluation_key) in self._keys:
            raise ValueError("duplicate evaluation_key for this campaign")

        metric_records = (
            MetricRecord("recall_at_10", metrics.recall_at_10, "ratio", metrics.question_count),
            MetricRecord("mrr_at_10", metrics.mrr_at_10, "ratio", metrics.question_count),
        )
        content = {
            "workspace_id": str(workspace_id), "project_id": str(project_id),
            "campaign_id": str(campaign_id), "experiment_id": str(experiment_id),
            "attempt_id": str(attempt_id), "split_id": str(split_id), "stage": stage,
            "evaluation_key": evaluation_key, "evaluator_build": evaluator_build,
            "input_sha256": input_sha256, "passed": passed,
            "metrics": [
                {"name": m.name, "value": m.value, "unit": m.unit, "sample_count": m.sample_count}
                for m in metric_records
            ],
        }
        evaluation = OfficialEvaluation(
            workspace_id=workspace_id, project_id=project_id, campaign_id=campaign_id,
            experiment_id=experiment_id, attempt_id=attempt_id, split_id=split_id,
            stage=stage, evaluation_key=evaluation_key, evaluator_build=evaluator_build,
            input_sha256=input_sha256, passed=passed, metrics=metric_records,
            fingerprint=fingerprint(content),
        )
        self._evaluations.append(evaluation)
        self._by_attempt_stage[(*scope, attempt_id, stage)] = evaluation
        self._keys.add((*scope, evaluation_key))
        return evaluation

    def evaluations_for(
        self, workspace_id: UUID, project_id: UUID, campaign_id: UUID, experiment_id: UUID,
    ) -> tuple[OfficialEvaluation, ...]:
        scope = (workspace_id, project_id, campaign_id, experiment_id)
        return tuple(
            item for item in self._evaluations
            if (item.workspace_id, item.project_id, item.campaign_id, item.experiment_id) == scope
        )

    def attempts_for(
        self, workspace_id: UUID, project_id: UUID, campaign_id: UUID, experiment_id: UUID,
    ) -> tuple[AttemptRecord, ...]:
        scope = (workspace_id, project_id, campaign_id, experiment_id)
        return tuple(
            item for item in self._attempts.copy().values()
            if (item.workspace_id, item.project_id, item.campaign_id, item.experiment_id) == scope
        )
