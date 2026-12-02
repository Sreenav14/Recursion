"""Findings: experiment results as cited, classified, searchable records.

Vocabulary is contract C-7 (data architecture / migration 0006), enforced
here exactly as the SQL CHECKs enforce it in Postgres:

- ``kind`` is one of ``observation``, ``hypothesis``, ``verified_result``,
  ``negative_result``. There is no ``outcome`` field: the pre-C-7 outcomes
  (``failed``/``succeeded``/``inconclusive``) are gone, and an unverifiable
  "succeeded" claim is unrepresentable — that is the point of the rule.
- ``verified_result`` and ``negative_result`` REQUIRE ``evaluation_id``
  referencing an official evaluation (0006:
  ``CHECK (kind NOT IN ('verified_result','negative_result')
  OR evaluation_id IS NOT NULL)``). Failed experiments therefore become
  searchable as first-class ``negative_result`` findings, but only with
  the evaluation that proves them.
- Every finding carries citations (``FindingSource``, the
  ``ar.finding_sources`` shape): source id plus version/chunk refs.
- Lifecycle ``status`` is one of ``active``, ``superseded``, ``retracted``.

Recording a finding appends a deterministic outbox event; processing the
outbox indexes it into the scoped knowledge index. The outbox idempotency
key is the 0006 key — (workspace, project, event_type, aggregate_id,
aggregate_version) — fingerprinted into ``event_id``; the content hash is
demoted to a payload field. Replaying the same event is idempotent;
reusing the key with different content raises, mirroring the SQL UNIQUE
conflict. A replayed older revision never overwrites a newer indexed
finding (see KnowledgeIndex.index_finding).
"""

import hashlib
from dataclasses import dataclass, field

from ..kernel.fingerprint import fingerprint
from .ingestion import KnowledgeIndex, Scope

KINDS = ("observation", "hypothesis", "verified_result", "negative_result")
EVALUATION_REQUIRED_KINDS = ("verified_result", "negative_result")
STATUSES = ("active", "superseded", "retracted")
LEGACY_OUTCOMES = ("failed", "succeeded", "inconclusive")
FINDING_EVENT_TYPE = "finding.recorded"


@dataclass(frozen=True)
class FindingSource:
    """One citation on a finding (ar.finding_sources shape)."""

    source_id: str
    source_version_id: str | None = None
    chunk_id: str | None = None
    locator: str | None = None
    excerpt_sha256: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("citation source_id must be a non-empty string")
        for name in ("source_version_id", "chunk_id", "locator"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"citation {name} must be a non-empty string when given")
        if self.excerpt_sha256 is not None:
            digest = self.excerpt_sha256
            if (not isinstance(digest, str) or len(digest) != 64
                    or any(char not in "0123456789abcdef" for char in digest.lower())):
                raise ValueError("excerpt_sha256 must be a 64-character hex digest")

    @classmethod
    def from_dict(cls, data: dict) -> "FindingSource":
        if not isinstance(data, dict):
            raise TypeError("citation payload must be an object")
        return cls(
            source_id=data["source_id"],
            source_version_id=data.get("source_version_id"),
            chunk_id=data.get("chunk_id"),
            locator=data.get("locator"),
            excerpt_sha256=data.get("excerpt_sha256"),
        )


@dataclass(frozen=True)
class Finding:
    finding_id: str
    run_ref: str
    summary: str
    kind: str
    sources: tuple[FindingSource, ...] = ()
    evaluation_id: str | None = None
    status: str = "active"
    revision: int = 1

    def __post_init__(self) -> None:
        if not self.finding_id.strip() or not self.run_ref.strip() or not self.summary.strip():
            raise ValueError("finding_id, run_ref and summary must be non-empty")
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        sources = tuple(self.sources)
        if not sources:
            raise ValueError("a finding requires at least one citation (sources)")
        if any(not isinstance(source, FindingSource) for source in sources):
            raise TypeError("sources must be FindingSource citations")
        object.__setattr__(self, "sources", sources)
        if self.kind in EVALUATION_REQUIRED_KINDS:
            if not isinstance(self.evaluation_id, str) or not self.evaluation_id.strip():
                raise ValueError(
                    f"{self.kind} findings require evaluation_id "
                    "(an official evaluation reference)")
        elif self.evaluation_id is not None and (
                not isinstance(self.evaluation_id, str) or not self.evaluation_id.strip()):
            raise ValueError("evaluation_id must be a non-empty string when given")
        if self.status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("revision must be a positive integer")

    @property
    def text(self) -> str:
        cited = ", ".join(source.source_id for source in self.sources)
        return f"{self.summary} [run: {self.run_ref}; kind: {self.kind}; sources: {cited}]"

    @classmethod
    def from_dict(cls, data: dict) -> "Finding":
        """Build from a plain (JSON-shaped) payload, e.g. a queued job's.
        Malformed payloads raise — never silently reinterpreted."""
        if not isinstance(data, dict):
            raise TypeError("finding payload must be an object")
        return cls(
            finding_id=data["finding_id"],
            run_ref=data["run_ref"],
            summary=data["summary"],
            kind=data["kind"],
            sources=tuple(FindingSource.from_dict(source)
                          for source in data.get("sources", ())),
            evaluation_id=data.get("evaluation_id"),
            status=data.get("status", "active"),
            revision=data.get("revision", 1),
        )

    @classmethod
    def from_legacy(cls, *, finding_id: str, run_ref: str, summary: str,
                    outcome: str, sources: tuple[FindingSource, ...],
                    evaluation_id: str | None = None,
                    revision: int = 1) -> "Finding":
        """Explicit migration path for pre-C-7 outcome-shaped records.

        The mapping is downgrade-only — a legacy claim is never promoted
        past what its evidence supports:

        - ``failed`` + evaluation_id    -> ``negative_result``
        - ``succeeded`` + evaluation_id -> ``verified_result``
        - anything without an evaluation_id, and every ``inconclusive``,
          -> ``observation`` (recorded, searchable, unverified)

        Unknown outcomes raise. There is no other conversion: passing
        ``outcome=`` to the constructor itself is a TypeError.
        """
        if outcome not in LEGACY_OUTCOMES:
            raise ValueError(f"unknown legacy outcome {outcome!r}; "
                             f"expected one of {LEGACY_OUTCOMES}")
        if evaluation_id is not None and outcome == "failed":
            kind = "negative_result"
        elif evaluation_id is not None and outcome == "succeeded":
            kind = "verified_result"
        else:
            kind = "observation"
        return cls(finding_id=finding_id, run_ref=run_ref, summary=summary,
                   kind=kind, sources=sources, evaluation_id=evaluation_id,
                   revision=revision)


@dataclass(frozen=True)
class OutboxEvent:
    event_id: str
    scope: Scope
    finding: Finding
    event_type: str = FINDING_EVENT_TYPE
    payload: dict = field(default_factory=dict)


def _event_id(scope: Scope, finding: Finding) -> str:
    """The 0006 idempotency key, fingerprinted: (workspace, project,
    event_type, aggregate_id = finding, aggregate_version = revision)."""
    return fingerprint({
        "workspace_id": str(scope.workspace_id), "project_id": str(scope.project_id),
        "event_type": FINDING_EVENT_TYPE, "aggregate_id": finding.finding_id,
        "aggregate_version": finding.revision,
    })


def _payload(finding: Finding) -> dict:
    """Event payload; the content hash lives here now, not in the key."""
    return {
        "finding_id": finding.finding_id, "revision": finding.revision,
        "kind": finding.kind, "status": finding.status,
        "run_ref": finding.run_ref, "evaluation_id": finding.evaluation_id,
        "summary_sha256": hashlib.sha256(finding.summary.encode()).hexdigest(),
        "source_ids": [source.source_id for source in finding.sources],
    }


class FindingOutbox:
    """Pending/committed outbox over one KnowledgeIndex (in-memory slice of
    the durable ar.outbox_events pattern; PostgreSQL remains the M5 store)."""

    def __init__(self, index: KnowledgeIndex):
        self._index = index
        self._pending: dict[str, OutboxEvent] = {}
        self._processed: set[str] = set()
        self._seen_payloads: dict[str, dict] = {}

    def record(self, scope: Scope, finding: Finding) -> OutboxEvent:
        if not isinstance(finding, Finding):
            raise TypeError("record() takes a Finding; legacy outcome-shaped "
                            "records must go through Finding.from_legacy first")
        event = OutboxEvent(_event_id(scope, finding), scope, finding,
                            payload=_payload(finding))
        seen = self._seen_payloads.setdefault(event.event_id, event.payload)
        if seen != event.payload:
            raise ValueError(
                "outbox key (event_type, aggregate_id, aggregate_version) "
                "was already used with different content; bump the revision")
        if event.event_id not in self._processed:
            self._pending.setdefault(event.event_id, event)
        return event

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def process(self) -> int:
        """Index every pending event once; returns how many were applied."""
        applied = 0
        for event_id in sorted(self._pending):
            event = self._pending[event_id]
            if self._index.index_finding(event.scope, event.finding.finding_id,
                                         event.finding.revision, event.finding.text,
                                         event.finding.run_ref):
                applied += 1
            self._processed.add(event_id)
        self._pending.clear()
        return applied
