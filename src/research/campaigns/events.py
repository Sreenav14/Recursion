"""The C-4 campaign event log.

Event shape mirrors the ``ar.campaign_events`` columns of migration
0007: workspace_id, project_id, campaign_id, sequence, event_type,
schema_version, payload, created_at. Sequences are allocated by
CampaignService — the only writer — in the same step as the state
change they record. Payloads are sanitized: identifiers, state names,
micros, token counts, development-split metrics and config fingerprints
only; never holdout labels or scores before publication, never raw
text, never secrets.
"""

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID


@dataclass(frozen=True)
class CampaignEvent:
    workspace_id: UUID
    project_id: UUID
    campaign_id: UUID
    sequence: int
    event_type: str
    payload: dict = field(default_factory=dict)
    schema_version: int = 1
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        """The wire shape (API views and SSE replay render this)."""
        return {
            "workspace_id": str(self.workspace_id),
            "project_id": str(self.project_id),
            "campaign_id": str(self.campaign_id),
            "sequence": self.sequence,
            "event_type": self.event_type,
            "schema_version": self.schema_version,
            "payload": self.payload,
            "created_at": datetime.fromtimestamp(
                self.created_at, tz=timezone.utc).isoformat(),
        }


class EventLog:
    """Append-only per-campaign logs; sequences start at 1 per campaign."""

    def __init__(self) -> None:
        self._logs: dict[UUID, list[CampaignEvent]] = {}

    def append(self, *, workspace_id: UUID, project_id: UUID, campaign_id: UUID,
               event_type: str, payload: dict | None = None) -> CampaignEvent:
        log = self._logs.setdefault(campaign_id, [])
        event = CampaignEvent(
            workspace_id=workspace_id, project_id=project_id,
            campaign_id=campaign_id, sequence=len(log) + 1,
            event_type=event_type, payload=payload or {})
        log.append(event)
        return event

    def events(self, campaign_id: UUID) -> tuple[CampaignEvent, ...]:
        return tuple(self._logs.get(campaign_id, ()))

    def events_after(self, campaign_id: UUID, sequence: int) -> tuple[CampaignEvent, ...]:
        return tuple(e for e in self._logs.get(campaign_id, ()) if e.sequence > sequence)

    def last_sequence(self, campaign_id: UUID) -> int:
        return len(self._logs.get(campaign_id, ()))
