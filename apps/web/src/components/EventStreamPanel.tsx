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
  const latestTransition = [...events].reverse().find(event => event.status !== null);
  const confirmedTime = latestTransition && latestTransition.status === lastConfirmedStatus ? eventTime(latestTransition.created_at) : "";
  const connectionMessage = state === "connecting" ? "Connecting to campaign activity." :
    state === "disconnected" ? "Activity connection interrupted. Reconnecting automatically." :
    "Connected. Checking for updates before showing the current status.";
  return (
    <section aria-label="Campaign events" className="grid gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-[15px] font-semibold">Activity</h3>
        <Chip tone={chip.tone}>stream {chip.label}</Chip>
      </div>
      {stale ? (
        <Notice tone={state === "disconnected" ? "warning" : "info"}>
          <p>{connectionMessage}</p>
          {lastConfirmedStatus && <p>
            Last recorded status: <strong>{lastConfirmedStatus.replaceAll("_", " ")}</strong>
            {confirmedTime && latestTransition && <> at <time dateTime={latestTransition.created_at}>{confirmedTime}</time></>}.
          </p>}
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
                className="flex flex-wrap items-baseline gap-3 border-b border-line py-2 text-sm last:border-0"
              >
                <span className="tnum w-8 flex-none font-mono text-[11px] text-subtle">
                  #{event.sequence}
                </span>
                <div className="min-w-0 flex-1">
                  <span className="break-words font-medium">{event.event_type.replaceAll("_", " ")}</span>
                  {event.status && <span className="text-muted"> · {event.status.replaceAll("_", " ")}</span>}
                  {summary && <details className="mt-1 break-words text-muted">
                    <summary className="cursor-pointer">Event details</summary>
                    <p>{summary}</p>
                  </details>}
                </div>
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
