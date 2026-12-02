import type { CampaignEvent } from "../lib/events";
import { Chip } from "./ui/Status";
import { Notice } from "./ui/Notice";
import type { StreamState } from "./useCampaignEvents";

interface EventStreamPanelProps {
  events: CampaignEvent[];
  state: StreamState;
  stale: boolean;
  lastConfirmedStatus: string | null;
}

const STATE_CHIP: Record<StreamState, { tone: "info" | "warning" | "failure"; label: string }> = {
  connecting: { tone: "warning", label: "connecting" },
  live: { tone: "info", label: "live" },
  disconnected: { tone: "failure", label: "disconnected" },
};

/** Compact, safe rendering of a sanitized C-4 payload (status shown separately). */
function payloadSummary(event: CampaignEvent): string {
  const parts: string[] = [];
  for (const [key, value] of Object.entries(event.payload)) {
    if (key === "status") continue;
    if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
      parts.push(`${key} ${String(value)}`);
    }
  }
  return parts.join(" · ");
}

function eventTime(iso: string): string {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString("en-US", { hour12: false });
}

/**
 * Sanitized campaign event log (C-4). Shows safe status updates only —
 * never private model reasoning (handoff §3). While disconnected it
 * names the last-confirmed status instead of pretending to be current.
 */
export function EventStreamPanel({ events, state, stale, lastConfirmedStatus }: EventStreamPanelProps) {
  const chip = STATE_CHIP[state];
  return (
    <section aria-label="Campaign events" className="grid gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-[15px] font-semibold">Activity</h3>
        <Chip tone={chip.tone}>stream {chip.label}</Chip>
      </div>
      {stale ? (
        <Notice tone="warning">
          Connection lost. Showing the last-confirmed status
          {lastConfirmedStatus ? (
            <>
              : <strong>{lastConfirmedStatus}</strong>
            </>
          ) : null}
          . The stream reconnects automatically and replays anything missed.
        </Notice>
      ) : null}
      {events.length === 0 ? (
        <p className="text-sm text-muted">
          No events yet. Events appear here as the campaign is created and
          commanded.
        </p>
      ) : (
        <ol aria-label="Campaign event history" tabIndex={0} className="grid max-h-80 gap-0 overflow-y-auto pr-1">
          {events.map((event) => {
            const summary = payloadSummary(event);
            return (
              <li
                key={event.sequence}
                className="flex items-baseline gap-3 border-b border-line py-2 text-sm last:border-0"
              >
                <span className="tnum w-8 flex-none font-mono text-[11px] text-subtle">
                  #{event.sequence}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="font-medium">{event.event_type}</span>{" "}
                  <span className="text-muted">
                    {event.status ? `status ${event.status}` : ""}
                    {summary ? `${event.status ? " · " : ""}${summary}` : ""}
                  </span>
                </span>
                <span className="tnum flex-none font-mono text-[11px] text-subtle">
                  {eventTime(event.created_at)}
                </span>
              </li>
            );
          })}
        </ol>
      )}
      <p className="text-xs text-subtle">
        {events.length} event{events.length === 1 ? "" : "s"} · replay is
        deduplicated by sequence
      </p>
    </section>
  );
}
